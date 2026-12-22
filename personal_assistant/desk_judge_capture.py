"""Private, opt-in capture of finished desk turns for offline judgment."""
from contextlib import contextmanager, suppress
from datetime import date, timedelta, timezone
import json
import os
import re
import stat

from .desk_hooks import _assistant_calls, _desk_recorded, _json_object, _last_turn, _text, _tool_results

DAY_FILE = re.compile(r"turns-([0-9]{4}-[0-9]{2}-[0-9]{2})\.jsonl")
MASK = "[redacted]"
IDENTIFIER = re.compile(
    r"(?<![\w:-])((?:desk:)?pa:desk:[0-9a-f]{16}|hermes:[\w.:-]+:[0-9a-f]{12}:[0-9]{13}:a)(?![\w:-])"
)
SENSITIVE = re.compile(
    r"""-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)"""
    r"""|\bbearer[ \t]+[\w.+/=-]+|\b[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@"""
    r"""|\b[\w-]*(?:key|token|password|passwd|secret)\b["']?[ \t]*[:=][ \t]*"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;"'<>]+)""", re.I
)
CODE_WORD = (
    r"(?<!\w)(?:codes?|otp|pin|verification|2fa|sign[ -]?in|login)(?!\w)"
    r"|รหัส(?:ยืนยัน|ผ่าน|เข้าใช้|เข้าสู่ระบบ)?|ยืนยัน|เข้าสู่ระบบ"
    r"|認証(?:コード)?|確認(?:コード)?|コード|暗証番号|ログイン|サインイン"
    r"|인증(?:\s*코드)?|확인(?:\s*코드)?|코드|비밀번호|로그인"
)
CODE = re.compile(rf"({CODE_WORD})[^\w\r\n]{{0,16}}(?:(?:is\b|คือ|は|입니다)[^\w\r\n]{{0,8}})?"
                  rf"(?<!\d)\d{{4,8}}(?![\d-])|(?<![\d-])\d{{4,8}}(?!\d)"
                  rf"[^\w\d\r\n]{{0,16}}(?:is\s+(?:the\s+)?)?({CODE_WORD})", re.I)
LONG_TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_+-]{24,}={0,2}(?![\w-])")


def mask_text(text, host=None):
    text = SENSITIVE.sub(MASK, text)
    text = CODE.sub(lambda m: re.sub(r"(?<!\d)\d{4,8}(?!\d)", MASK, m[0]), text)

    def mask_token(match):
        word = match[0]
        if re.fullmatch(r"[a-fA-F0-9]{24,}", word) or (
            re.search(r"[A-Za-z]", word) and re.search(r"\d", word)
        ) or (re.search(r"[A-Z]", word[1:]) and re.search(r"[a-z]", word)) or (
            len(word) >= 32 and len(set(word.casefold())) >= 12
        ):
            return MASK
        return word

    # Only these exact structured IDs bypass the generic long-token and host masks.
    parts = IDENTIFIER.split(text)
    for index in range(0, len(parts), 2):
        part = host(parts[index], force=True) if host else parts[index]
        parts[index] = LONG_TOKEN.sub(mask_token, part)
    return "".join(parts)


def mask_record(value, host):
    if isinstance(value, str):
        return mask_text(value, host)
    if isinstance(value, list):
        return [mask_record(item, host) for item in value]
    if isinstance(value, dict):  # Record keys are fixed by the capture schema.
        return {key: mask_record(item, host) for key, item in value.items()}
    return value


@contextmanager
def _directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def prune_days(path, today):
    """Prune strictly older UTC days. Return the count and oldest remaining day."""
    count, retained = 0, []
    with _directory(path) as directory:
        for name in os.listdir(directory):
            if not (match := DAY_FILE.fullmatch(name)):
                continue
            with suppress(FileNotFoundError, ValueError):
                day = date.fromisoformat(match[1])
                if not stat.S_ISREG(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
                    continue
                if day < today - timedelta(days=7):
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
        fd = os.open(f"turns-{day}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND |
                     os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        try:
            file = os.fstat(fd)
            if (not stat.S_ISREG(file.st_mode) or file.st_nlink != 1
                    or file.st_uid != os.getuid() or file.st_mode & 0o177):
                raise PermissionError("judge file must be private and owned")
            if os.write(fd, data) != len(data):
                raise OSError("short judge capture write")
        finally:
            os.close(fd)


class JudgeCapture:
    def __init__(self, hooks, ctx):
        self.hooks, self.ctx = hooks, ctx
        self.path = hooks.data_dir / "desk-judge"
        self.children = set()

    def remember_child(self, session_id):
        with self.hooks._lock:
            self.children.add(session_id)

    def prune(self, today=None):
        today = today or self.hooks._clock().astimezone(timezone.utc).date()
        try:
            count, oldest = prune_days(self.path, today)
        except FileNotFoundError:
            count, oldest = 0, None
        except Exception as exc:
            self.hooks.log("judge_prune", count=None, oldest=None, error=type(exc).__name__)
            return
        self.hooks.log("judge_prune", count=count, oldest=oldest)

    def capture(self, session_id="", turn_id="", assistant_response=None, conversation_history=None, **_):
        try:
            at = self.hooks._clock().astimezone(timezone.utc)
            self.prune(at.date())
            with self.hooks._lock:
                if session_id in self.children:
                    self.children.discard(session_id)
                    return
            _, turn = _last_turn(conversation_history)
            message = next((m for m in reversed(turn) if m.get("role") == "assistant"), {})
            reply = _text(assistant_response if assistant_response is not None else message.get("content"))
            if not session_id or not turn_id or not reply.strip() or "[SILENT]" in reply:
                return
            calls, results = list(_assistant_calls(turn)), _tool_results(turn)
            rows = self.hooks._desk_rows(extra_fields=("deliverable", "counterparty", "chase_at", "next_at"))
            record = {
                "at": at.isoformat(), "session_id": str(session_id), "turn_id": str(turn_id),
                "source": self.hooks._source_key(session_id, message or {"role": "assistant", "content": reply}, "a"),
                "reply": reply, "desk_recorded": _desk_recorded(calls, results),
                "open_rows": [dict(((key, row.get(key)) for key in
                              ("id", "title", "deliverable", "counterparty", "loop_kind", "source_ref")),
                              next_at=row.get("chase_at") or row.get("next_at"))
                              for row in rows if row["state"] == "open"],
                "deliveries": self.deliveries(calls, results),
            }
            record = mask_record(record, getattr(self.ctx, "redact_text", None))
            record["reply_truncated"] = max(len(reply), len(record["reply"])) > 8000
            record["reply"] = record["reply"][:8000]
            for delivery in record["deliveries"]:
                delivery["text"] = delivery["text"][:300]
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
            for_delivery.append({"tool": name, "target": _text(target), "text": _text(content),
                                 "receipt_id": _text(receipt)})
        return for_delivery
