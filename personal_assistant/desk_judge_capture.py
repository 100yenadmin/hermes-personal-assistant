"""Private, opt-in capture of finished desk turns for offline judgment."""
from bisect import bisect_left
from contextlib import contextmanager, suppress
from datetime import date, timedelta, timezone
import json
import os
import re
import stat
import unicodedata

from .desk_hooks import _assistant_calls, _desk_recorded, _json_object, _last_turn, _text, _tool_results

DAY_FILE = re.compile(r"turns-([0-9]{4}-[0-9]{2}-[0-9]{2})\.jsonl")
TURN_FORMAT = "pa-desk-turn/1"
ROW_FIELDS = ("id", "title", "deliverable", "counterparty", "loop_kind", "next_at", "source_ref")
DELIVERY_FIELDS = ("id", "tool", "target", "text", "receipt_id")
MASK = "[redacted]"
PLAIN_ID = re.compile(r"[\w.:-]{1,128}", re.A)
IDENTIFIER = re.compile(
    r"(?<![\w:-])((?:desk:)?pa:desk:[0-9a-f]{16}|hermes:[\w.:-]{1,128}:[0-9a-f]{12}:[0-9]{13}:a)(?![\w:-])"
)
# Shapes that are secret wherever they appear.
SENSITIVE = re.compile(
    r"""-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)"""
    r"""|\b(?:bearer[ \t]+|authorization[ \t]*:[ \t]*basic[ \t]+)[\w.+/=-]+"""
    r"""|(?<![\w+.-])[a-z][a-z0-9+.-]*://[^\s/:@]*:[^\s/@]+@"""
    r"""|(?<![\w-])(?:sk-|gh[pousr]_|github_pat_|xox[a-z]-|glpat-|akia|asia[0-9]|aiza|eyj)[a-z0-9_.-]{6,}"""
    r"""|(?<![0-9])[0-9]{8,10}:[a-z0-9_-]{20,}"""
    r"""|(?<![\w/+.=-])(?=[a-z0-9/+]*[0-9])(?=[a-z0-9/+]*[/+])[a-z0-9/+]{40}(?![\w/+=-])"""
    r"""|\b(?:set-)?cookie[ \t]*:[ \t]*[^\s=]{1,64}=[^\r\n]*|\bpassphrase[ \t]*[:=][ \t]*[^\r\n]+"""
    r"""|(?<![a-z0-9])(?:api|access|secret|private|license)[ _-]?(?:key|token)["'*_`]{0,3}[ \t]*(?:[:=]|\bis\b)[ \t*_`]*"""
    r"""(?!(?:i|we|it|you|they)\b)(?:"[^"\n]*"|'[^'\n]*'(?![a-z])|["']?[^\s,;"'<>]+)"""
    # A bare word such as "key:" may start a sentence, so an unquoted value needs a digit or real length.
    r"""|(?<![\w-])(?:[\w-]{0,40}[_-])?(?:key|token|password|passwd|secret|cookie|session|pwd|pw)\b["'*_`]{0,3}[ \t]*[:=][ \t*_`]*"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'(?![a-z])|(?=[^\s,;"'’<>]{0,200}[0-9]|[^\s,;"'’<>]{16})[^\s,;"'<>]+)"""
    r"""|(?<![\w-])[\w-]{0,60}(?:key|token|password|passwd|secret|session|pwd|pw)=[^\s,;"'<>]+"""
    r"""|\bcvv\b[ \t:=]{0,64}[0-9]{3,4}(?![0-9])""", re.I
)
# A password can be any words, so no pattern can tell which ones it is. Any mention counts as giving one.
PASSWORD_WORD = (
    r"(?<![a-z0-9])(?:passwords?|passwd|passphrases?|passcodes?|pwd?|(?:wi-?fi|router|network|guest|admin|door|gate|login)[ \t]pass)(?![a-z0-9])"
    r"|รหัส|พาสเวิร์ด|パスワード|暗証番号|(?<![ァ-ヶー])パス(?=[ \t]*[はを:=])|비밀번호|비번|패스워드|암호(?!화)"
)
# These words are common in ordinary replies, so they count only when a value seems to follow.
VALUE_WORD = r"(?<![a-z0-9])(?:secrets?|credentials?)\b(?:[^\n]{0,32}?(?:\bis\b|\bare\b|[:=])|[^\r\n.!?]{0,32}(?=\r?\n))"
VALUE_WORD += r"|(?:^|(?<=[\n,;(/|]))[ \t*_`-]{0,8}pass(?=[ \t]*[:=])"  # Not a boarding pass or a day pass.
PASSWORD_GIVEN = re.compile(rf"(?:{PASSWORD_WORD}|{VALUE_WORD})", re.I)
SECRET_WORD = re.compile(
    rf"{PASSWORD_WORD}|(?<![a-z0-9])(?:secrets?|credentials?|lockbox|keypad|codes?|otp|pin|cvv|verif(?:y|ication)|activation|2fa|mfa|tokens?|api[ _-]?keys?"
    r"|pass|sign(?:ing)?[ -]?in|log(?:ging)?[ -]?in)(?![a-z0-9])"
    r"|รหัส|พิน|핀|ยืนยัน|เข้าสู่ระบบ|認証|確認|コード|ログイン|サインイン|인증|확인|코드|로그인|도어락|オートロック", re.I)
# Anything that could be a code or password is masked this close to such a word, before or after it.
NEAR = 48
CANDIDATE = re.compile(r"(?<![A-Za-z0-9])(?:[0-9]{2,4}[ -]{1,3}[0-9]{2,4}|[0-9](?:[ -]{1,3}[0-9]){3,7})(?![A-Za-z0-9-])|[A-Za-z0-9+=.@#$%^&!~_-]+")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2})?")
CARD_DIGITS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])|[0-9]+(?:[ -]+[0-9]+)*")  # Dates are matched first and kept.
LONG_TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_+-]{24,}={0,2}(?![\w-])")


def _mask_card(match):
    if DATE.fullmatch(match[0]):
        return match[0]
    groups = re.findall("[0-9]+", match[0])
    if len(groups) > 8 or len(match[0]) > 64:  # Longer than a card number with its neighbours.
        return MASK
    for start in range(len(groups)):  # An expiry date or another number may touch the card number.
        for end in range(start + 1, len(groups) + 1):
            digits = "".join(groups[start:end])
            if 13 <= len(digits) <= 19 and sum(
                    sum(divmod(int(digit) * (2 if index % 2 else 1), 10))
                    for index, digit in enumerate(reversed(digits))) % 10 == 0:
                return MASK
    return match[0]


def _plain(text):
    """Full-width letters and signs, and the digits of every script, in their ASCII form."""
    return "".join(str(unicodedata.decimal(char)) if char.isdecimal() else char
                   for char in unicodedata.normalize("NFKC", text).replace("\u2010", "-").replace("\u2212", "-"))


def gives_password(text):
    return PASSWORD_GIVEN.search(_plain(text)) is not None


def _hide_passwords(text):
    """Hide the rest of a line after a password word, or the next line or fenced block when the value stands there."""
    lines, waiting, fenced = [], False, False
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        end = line[len(body):]
        if waiting and body.strip():
            if body.lstrip().startswith("```") and body.count("```") == 1:
                waiting, fenced = not fenced, not fenced
                lines.append(line)
                continue
            waiting = fenced
            lines.append(MASK + end)
            continue
        if match := None if waiting else PASSWORD_GIVEN.search(line):
            rest = body[match.end():].strip(" \t*_")
            waiting = rest.endswith((":", "=")) or bool(re.fullmatch("is|are|คือ|は|는|은|", rest, re.I))
            line = body[:match.end()] + (MASK if rest else "") + end
        lines.append(line)
    return "".join(lines)


def _mask_near(text):
    words = [match.span() for match in SECRET_WORD.finditer(text)]
    starts = [start for start, _ in words]

    def mask(match):
        value = match[0].rstrip(".!")
        plain = re.sub(r"[^A-Za-z0-9]", "", value)
        digits = sum(char.isdigit() for char in plain)
        if not digits or DATE.fullmatch(value) or not (
            4 <= digits <= 12 if digits == len(plain) else len(plain) >= 4
        ):
            return match[0]
        if digits == len(plain) == 6:  # Most sign-in codes, even when sent on their own.
            return MASK + match[0][len(value):]
        index = bisect_left(starts, match.start())
        close = (index and match.start() - words[index - 1][1] <= NEAR) or (
            index < len(words) and starts[index] - match.end() <= NEAR)
        return MASK + match[0][len(value):] if close else match[0]

    return CANDIDATE.sub(mask, text)


def _mask_token(match):
    word = match[0]
    if re.fullmatch(r"[a-fA-F0-9]{24,}", word) or (
        re.search(r"[A-Za-z]", word) and re.search(r"\d", word)
    ) or (re.search(r"[A-Z]", word[1:]) and re.search(r"[a-z]", word)) or (
        len(word) >= 32 and len(set(word.casefold())) >= 12
    ):
        return MASK
    return word


def mask_text(text, host=None):
    """Hide likely secrets. Over-masking is preferred, because a promise rarely depends on a number."""
    text = _hide_passwords(_plain(text))
    # Only these exact structured IDs bypass the masks.
    parts = IDENTIFIER.split(text)
    for index in range(0, len(parts), 2):
        part = SENSITIVE.sub(MASK, parts[index])
        part = _mask_near(CARD_DIGITS.sub(_mask_card, part))
        if host:
            part = host(part, force=True)
        parts[index] = LONG_TOKEN.sub(_mask_token, part)
    return "".join(parts)


def mask_record(value, host):
    if isinstance(value, str):
        return MASK if gives_password(value) else mask_text(value, host)
    if isinstance(value, list):
        return [mask_record(item, host) for item in value]
    if isinstance(value, dict):  # Record keys are fixed by the capture schema.
        return {key: mask_record(item, host) for key, item in value.items()}
    return value


def turn_record(*, reply, open_rows, deliveries, desk_recorded, host=None,
                at=None, session_id=None, turn_id=None, source=None):
    record = mask_record({
        "format": TURN_FORMAT, "at": at, "session_id": session_id, "turn_id": turn_id,
        "source": source, "reply": "", "reply_truncated": False, "desk_recorded": desk_recorded,
        "open_rows": [{key: row.get(key) for key in ROW_FIELDS} for row in open_rows],
        "deliveries": [dict({key: delivery.get(key) for key in DELIVERY_FIELDS}, id=f"delivery-{number}")
                       for number, delivery in enumerate(deliveries, 1)],
    }, host)
    record["reply"] = mask_text(reply, host)
    # Hermes assigns these. They join turns to verdicts, and masking would erase most of them.
    for key, value in (("session_id", session_id), ("turn_id", turn_id)):
        if isinstance(value, str) and PLAIN_ID.fullmatch(value):
            record[key] = value
    record["reply_truncated"] = max(len(reply), len(record["reply"])) > 8000
    record["reply"] = record["reply"][:8000]
    for delivery in record["deliveries"]:
        if delivery["text"] is not None:
            delivery["text"] = delivery["text"][:300]
    return record


@contextmanager
def _directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def day_of(name):
    """The day in a capture file name, or None when it is not one."""
    with suppress(ValueError):
        if match := DAY_FILE.fullmatch(name):
            return date.fromisoformat(match[1])
    return None


def prune_days(path, today, keep_days):
    """Delete files more than keep_days old, or none when it is None. Return the count and oldest remaining day."""
    count, retained = 0, []
    with _directory(path) as directory:
        for name in os.listdir(directory):
            if (day := day_of(name)) is None:
                continue
            with suppress(FileNotFoundError):
                if not stat.S_ISREG(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
                    continue
                if keep_days is not None and (today - day).days > keep_days:
                    os.unlink(name, dir_fd=directory)
                    count += 1
                else:
                    retained.append(day.isoformat())
    return count, min(retained, default=None)


def append_turn(path, day, record):
    data = (json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n").encode()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _directory(path) as directory:
        folder = os.fstat(directory)
        if folder.st_uid != os.getuid() or stat.S_IMODE(folder.st_mode) != 0o700:
            raise PermissionError("judge directory must be owned and mode 0700")
        for attempt in range(3):
            try:
                fd = os.open(f"turns-{day}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND |
                             os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
                break
            except FileNotFoundError:  # macOS can report this when two threads create the file together.
                if attempt == 2:
                    raise
        try:
            file = os.fstat(fd)
            if (not stat.S_ISREG(file.st_mode) or file.st_nlink != 1
                    or file.st_uid != os.getuid() or file.st_mode & 0o177):
                raise PermissionError("judge file must be private and owned")
            if os.write(fd, data) != len(data):
                os.write(fd, b"\n")  # Keep the fragment from joining the next turn.
                raise OSError("short judge capture write")
        finally:
            os.close(fd)


class JudgeCapture:
    def __init__(self, hooks, ctx):
        self.hooks, self.ctx = hooks, ctx
        self.path = hooks.data_dir / "desk-judge"
        self.children = set()
        self.last_capture_day = None
        # Read once: losing the setting while the gateway runs must not delete files it was keeping.
        self.keep_days = hooks._desk_setting("judge_keep_days", 7)

    def remember_child(self, *ids):
        # The session id can change while a turn is compacted; the turn id does not.
        with self.hooks._lock:
            self.children.update(filter(None, ids))

    def prune(self, today=None, *, registration=False):
        today = today or self.hooks._clock().astimezone(timezone.utc).date()
        with self.hooks._lock:
            first_capture = not registration and today != self.last_capture_day
            if not registration:
                self.last_capture_day = today
        setting = self.keep_days
        valid = setting == "keep" or (type(setting) is int and setting >= 1)
        details = {"keep_days": setting if valid else "keep"}
        if not valid:  # Deleting cannot be undone, so a setting that makes no sense deletes nothing.
            details["error"] = "invalid judge_keep_days"
        try:
            count, oldest = prune_days(self.path, today, setting if type(setting) is int and valid else None)
        except FileNotFoundError:
            count, oldest = 0, None
        except Exception as exc:
            self.hooks.log("judge_prune", **dict(details, count=None, oldest=None, error=type(exc).__name__))
            return
        if count or registration or first_capture:
            self.hooks.log("judge_prune", count=count, oldest=oldest, **details)

    def capture(self, session_id="", turn_id="", assistant_response=None, conversation_history=None, **_):
        try:
            at = self.hooks._clock().astimezone(timezone.utc)
            self.prune(at.date())
            with self.hooks._lock:
                if self.children & {session_id, turn_id}:
                    self.children -= {session_id, turn_id}
                    return
            _, turn = _last_turn(conversation_history)
            message = next((m for m in reversed(turn) if m.get("role") == "assistant"), {})
            reply = _text(assistant_response if assistant_response is not None else message.get("content"))
            if not session_id or not turn_id or not reply.strip() or "[SILENT]" in reply:
                return
            if gives_password(reply):
                self.hooks.log("judge_capture_skipped", reason="sensitive")
                return
            calls, results = list(_assistant_calls(turn)), _tool_results(turn)
            rows = self.hooks._desk_rows(extra_fields=("deliverable", "counterparty", "chase_at", "next_at"), strict=True)
            record = turn_record(
                at=at.isoformat(), session_id=str(session_id), turn_id=str(turn_id),
                source=self.hooks._source_key(session_id, message or {"role": "assistant", "content": reply}, "a"),
                reply=reply, desk_recorded=_desk_recorded(turn),
                open_rows=[dict(row, next_at=row.get("chase_at") or row.get("next_at"))
                           for row in rows if row["state"] == "open"],
                deliveries=self.deliveries(calls, results),
                host=getattr(self.ctx, "redact_text", None),
            )
            append_turn(self.path, at.date(), record)
        except Exception as exc:
            self.hooks.log("judge_capture_skipped", error=type(exc).__name__)

    def deliveries(self, calls, results):
        send_tools = self.hooks._turn_tool_names("awaited_send_tools", "birdie_send_message")
        send_tools |= self.hooks._turn_tool_names("speech_tools", "text_to_speech")
        for_delivery = []
        for _, call_id, name, args in calls:
            result = results.get(call_id, (None, None))[1]
            if result is None or not name or not (name in send_tools or self.hooks._is_delivery(name, args)):
                continue
            output = _json_object(result)
            if output.get("ok") is False or self.hooks._failed(result):
                continue
            target = args.get("to") or args.get("recipient") or args.get("chat_id") or args.get("target")
            receipt = output.get("receipt_id") or output.get("message_id") or output.get("id") or call_id
            content = args.get("text") or args.get("message") or args.get("body") or args.get("content")
            content = content or args.get("command") or args.get("note")
            if not target and not content:  # For example, a voice search.
                continue
            for_delivery.append({"tool": name, "target": _text(target) if target is not None else None,
                                 "text": _text(content) if content is not None else None,
                                 "receipt_id": _text(receipt) if receipt is not None else None})
        return for_delivery
