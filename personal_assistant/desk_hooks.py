"""Desk capture hooks (shadow-first).

The desk (PR A) keeps every promise, ask and wait as a PA row with gates. These hooks are the
capture side: they notice the moments where work used to fall through and, in ``shadow`` mode,
only log what they would have done to ``plugin-data/personal-assistant/desk-shadow.jsonl``.

Modes (config ``desk_hooks``): ``off`` (default, nothing registered), ``shadow`` (log only),
``enforce`` (dispatch gate blocks, promise, awaited-send and file checks inject warnings). Enforce never writes desk rows
itself; PR A's ``desk`` tool owns writes.

Hooks:
- inbox capture (pre_llm_call): Birdie messages and helper/background completions in the turn.
- promise check (pre_llm_call): the previous reply promised something and nothing was recorded.
- dispatch gate (pre_tool_call): helpers/background agents launched without a desk id.
- delivery check (post_tool_call): failed Birdie sends, TTS or configured delivery commands.
- plan guard (pre/post_tool_call): plan rewrites that lose sections or owed "tell <owner>" lines
  (owner names from config desk.owner_names, plus generic "owner"/"user").
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import cache, wraps
from pathlib import Path
from string import Formatter
from typing import Any, Callable

from .desk_reports import INBOX_TOOLS, DeskReports, reports_mode

MODES = ("off", "shadow", "enforce")

BIRDIE_RE = re.compile(r"<birdie-message\b([^>]*)>", re.I)
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
DELEG_RE = re.compile(r"ASYNC DELEGATION BATCH COMPLETE\W+(deleg_[0-9a-f]+)", re.I)
PROC_RE = re.compile(
    r"Background process (proc_[0-9a-f]+) (completed|exited)\b"
    r"(?:[^\n]*?\bexit code (-?\d+)\b|(?![^\n]*\bexit code -?\d+\b))", re.I)
DESK_ID_RE = re.compile(r"(?<![\w:-])(?:desk:)?pa:desk:[0-9a-f]{16}(?![\w:-])")
NO_ANSWER = {f"no {noun} {verb}needed" for noun in ("reply", "answer") for verb in ("", "is ")}
PROMISE_RE = re.compile(
    r"\b(I'll|I will|I'm going to|tomorrow|later tonight|after (?:the|that|this)|"
    r"next (?:time|step)|I owe you|I'll (?:tell|check|send|ask|bring))\b", re.I)
MEDIA_RE = re.compile(r"MEDIA:\s*(\S+)", re.I)
MEDIA_SUFFIX_RE = re.compile(r"[?#]")
# Consume URLs as a unit so slashes in their paths and query strings are skipped.
LOCAL_PATH_RE = re.compile(
    r"(?<![\w.+/~%*-])[*_]*(?:[a-z][a-z0-9+.-]*://\S*|//\S*|(?P<path>~?/[^\s`]+))", re.I,
)
PATH_TRAILING = "`\"'.,;:!?)]}>*_"
INLINE_MARKER_RE = re.compile(r"`+|[\r\n]")
FILE_ATTACH_EXTENSIONS = ("md", "html", "png", "pdf", "txt", "json", "csv", "ogg")
TRUNCATED_RE = re.compile(r"TRUNCATED: hit max_iterations", re.I)
PARTIAL_RE = re.compile(
    r"\b(?:partial (?:results?|answer|output|work|scope|progress)|"
    r"(?:is|was|are|were|only) partial(?:ly)?|partially (?:done|completed?|finished)|"
    r"incomplete|unfinished|truncated|did(?:n't| not) finish|"
    r"ran out of (?:steps|iterations|turns)|max(?:imum)?[ _]iterations)\b", re.I)
RECORD_OPS = ("owe", "ask", "wait", "task", "update")
SHELL_QUOTED = r"""(?:'[^']*'|"(?:\\[\s\S]|[^"\\])*"|\\[\s\S])"""
SHELL_COMMENT = r"(?<![^\s;&|()])#[^\n]*"
SHELL_HEREDOC_RE = re.compile(
    rf"""{SHELL_QUOTED}|{SHELL_COMMENT}|\$\(\(|[()\n]|(?<!<)<<(?!<)(?P<tabs>-)?~?[ \t]*"""
    r"""(?:(?P<plain>[\w.+:-]+)|'(?P<single>[^'\n]*)'|"(?P<double>[^"\n]*)")(?=$|[\s;|&()<>])"""
)
SHELL_WORD = rf"""(?!#)(?:{SHELL_QUOTED}|[^\s;|&()<>'"\\])+"""


def _shell_options(values: str) -> str:
    # Value-taking options and standalone flags have disjoint alternatives.
    valued = rf"(?:{values})(?=[ \t])"
    return rf"(?:[ \t]+(?:{valued}[ \t]+{SHELL_WORD}|(?!{valued})-{SHELL_WORD}))*"


CODEX_OPTIONS = _shell_options(
    r"-[pcmsCa]|--(?:profile|config|model|sandbox|cd|ask-for-approval|add-dir|enable|disable|local-provider)")
XARGS_OPTIONS = _shell_options(r"-[aEdILnPs]|--(?:arg-file|delimiter|eof|replace|max-lines|max-args|max-procs|max-chars)")
TMUX_OPTIONS = _shell_options(r"-[ceFnstxy]")
SHELL_PREFIX = (
    rf"[ \t]*(?:(?:then|do|else|nohup|exec|env|time(?:[ \t]+-p)?|"
    rf"xargs{XARGS_OPTIONS}|timeout[ \t]+\d+(?:\.\d+)?|"
    r"nice(?:[ \t]+-n[ \t]+[+-]?\d+)?)[ \t]+|"
    rf"""[A-Za-z_]\w*=(?:{SHELL_QUOTED}|[^\s;|&()'"\\<>])*[ \t]+)*"""
)
SHELL_PATH = r"(?:[^\s;|&()<>'\"\\]*/)?"
DISPATCH_CMD_RE = re.compile(
    r"(?:\A|(?<=(?<!\\)[;&|\n(])(?<!>\|)(?<![<>]&))" + SHELL_PREFIX + "(?!#)" + SHELL_PATH
    + rf"(?P<launch>codex{CODEX_OPTIONS}[ \t]+exec|(?:agy|claude)[ \t]+-p|"
    rf"""(?:(?:bash|sh)[ \t]+-l?c|tmux[ \t]+new(?:-session)?{TMUX_OPTIONS})[ \t]+"""
    rf"""(?P<script>{SHELL_QUOTED}))(?=$|[\s;|&()<>])"""
    rf"|{SHELL_QUOTED}|{SHELL_COMMENT}|(?P<compound>[(){{}}\x60])|(?P<pipe>(?<![|>])\|(?!\|))")
PROBE_MODEL = r"(?:-m|--model)(?:[ \t]+|=)[a-zA-Z0-9][a-zA-Z0-9._:/-]*"
PROBE_HEAD_RE = re.compile(
    rf"[ \t]*(?:(?:nice(?:[ \t]+-n[ \t]+[+-]?\d+)?|time(?:[ \t]+-p)?|timeout[ \t]+\d+(?:\.\d+)?)[ \t]+)*"
    rf"(?:[\w./-]+/)?(?:codex(?:[ \t]+{PROBE_MODEL})*[ \t]+exec|(?:agy|claude)[ \t]+-p)")
PROBE_PROMPT_RE = re.compile(
    r"""(?P<quote>['"])(?ai:(?:reply|respond|answer|say)(?: back)?(?: with)?"""
    r"""(?: exactly| only| just): (?=[a-z0-9.! -]{1,24}(?P=quote))"""
    r"""[a-z0-9.!-]+(?: +[a-z0-9.!-]+){0,2})(?P=quote)""")
PROBE_STDIN = r"<[ \t]*/dev/null"
PROBE_OPTIONS = rf"(?:[ \t]+(?:{PROBE_MODEL}|--skip-git-repo-check|--ephemeral|--json))*"
# The prompt and input redirect are both required. Output may be piped onward; a launch fed by that pipe is no probe.
PROBE_TAIL_RE = re.compile(
    rf"{PROBE_OPTIONS}(?P<before>[ \t]*{PROBE_STDIN})?(?(before){PROBE_OPTIONS})[ \t]+"
    rf"(?P<prompt>{SHELL_QUOTED}){PROBE_OPTIONS}(?P<after>[ \t]*{PROBE_STDIN})?"
    r"(?:[ \t]+2>&1)?(?:[ \t]+#[^\n]*)?[ \t]*(?=$|\n|;|&&|\|)")
# Each comment must end its line, so a run of "#" has only one way to match.
PIPE_CONTINUATION_RE = re.compile(r"&?(?:\s|#[^\n]*(?:\n|\Z))*")
AGENT_WORD_RE = re.compile(r"(?<![\w-])(?:codex|claude|agy)(?![\w-])")
BACKTICK = r"\x60(?:\\[\s\S]|[^\x60\\])*\x60"
BODY_SUB_RE = re.compile(r"\\[\s\S]|\$\(\(|\$\(|" + BACKTICK)
SUB_PAREN_RE = re.compile(rf"{SHELL_QUOTED}|{SHELL_COMMENT}|{BACKTICK}|[()]")
SHELL_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+\Z")
PATCH_PATH_RE = re.compile(r"^(?:\*\*\* (?:Update|Add|Delete) File: |--- a/|\+\+\+ b/)([^\t\r\n]+)", re.M)
OWED_ID_RE = re.compile(r"\b(pa:[\w-]+|d_[a-z0-9]{4,}|ask-owner-[\w-]+|ask-[a-z]+-[\w-]+)\b")
DEFAULT_OWNER_NAMES = ("the owner", "owner", "the user", "user")
DEFAULT_DELIVERY_TOOLS = ("speak-tool",)


def _fail_open(hook: Callable) -> Callable:
    @wraps(hook)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        try:
            return hook(*args, **kwargs)
        except Exception:
            return None

    return wrapped


TURN_SOURCE = ContextVar("desk_turn_source", default=None)
# truncated_helper already uses `source` for the helper kind, so it keeps that field and gets no turn key.
SOURCE_EVENTS = {"promise_unrecorded", "promise_covered", "ask_unrecorded", "awaited_unwatched",
                 "file_unattached", "stale_voice"}


def _turn_source(hook):
    @wraps(hook)
    def wrapped(self, session_id="", user_message="", conversation_history=None, *args, **kwargs):
        @cache
        def source():
            with suppress(Exception):
                _, turn = _last_turn(conversation_history)
                reply = next(m for m in reversed(turn) if m.get("role") == "assistant")
                return self._source_key(session_id, reply, "a")

        token = TURN_SOURCE.set(source if session_id else None)
        try:
            return hook(self, session_id, user_message, conversation_history, *args, **kwargs)
        finally:
            TURN_SOURCE.reset(token)
    return wrapped


def owed_line_re(names) -> re.Pattern:
    alts = "|".join(re.escape(str(n)) for n in names if str(n).strip()) or "owner"
    return re.compile(rf"(tell|ask|show|owe|remind)\s+(?:{alts})\b|\b(?:{alts})\s+(owes|is waiting)", re.I)
SOFT_PLAN_BYTES = 60 * 1024


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):  # content parts
        return "\n".join(_text(part.get("text") if isinstance(part, dict) else part) for part in value)
    if isinstance(value, dict):
        return _text(value.get("content") or value.get("text"))
    return str(value)


def _sections(text: str) -> set[str]:
    return {line.strip().lower() for line in text.splitlines() if line.startswith("## ")}


def _json_object(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _delegate_truncated(result: Any) -> bool:
    data = _json_object(result)

    def hit_limit(entry: dict) -> bool:
        return entry.get("truncated") is True or entry.get("exit_reason") == "max_iterations"

    entries = data.get("results")
    return hit_limit(data) or (isinstance(entries, list) and any(
        hit_limit(entry) for entry in entries if isinstance(entry, dict)
    ))


def _underlying_calls(call: dict) -> list[dict]:
    if call.get("name") != "tool_call":
        return [call]
    args = _json_object(call.get("arguments"))
    calls = args.get("calls")
    if isinstance(calls, str):
        try:
            calls = json.loads(calls)
        except ValueError:
            return [args]
    if isinstance(calls, dict):
        return [calls]
    return [_json_object(item) for item in calls] if isinstance(calls, list) else [args]


def _says_no_answer(text: str) -> bool:
    for line in _without_fences(text).splitlines():
        line = " ".join(re.sub(r"[*_`]", "", line).lower().split()).lstrip("-\u2022 ")
        if line.startswith(">"):
            continue  # Someone else's words.
        line = line.rstrip(" .!)")
        if line in ("wait: none", "wait: none from me"):
            return True
        if re.split(r"[.!?:;,(\u2013\u2014]", line)[-1].strip() in NO_ANSWER:
            return True
    return False


def _last_turn(history: Any) -> tuple[dict | None, list[dict]]:
    if not isinstance(history, list):
        return None, []
    messages = [m for m in history if isinstance(m, dict)]
    # The host may already have appended the incoming user message.
    while messages and messages[-1].get("role") == "user":
        messages.pop()
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return messages[index], messages[index + 1:]
    return None, messages


def _assistant_calls(turn: list[dict]):
    for index, message in enumerate(turn):
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            if isinstance(call, dict):
                for fn in _underlying_calls(_json_object(call.get("function", call))):
                    yield index, call.get("id"), fn.get("name"), _json_object(fn.get("arguments"))


def _tool_results(turn):
    return {m["tool_call_id"]: (index, m.get("content")) for index, m in enumerate(turn)
            if m.get("role") == "tool" and m.get("tool_call_id")}


def _desk_recorded(turn):
    recorded = {m["tool_call_id"] for m in turn if m.get("role") == "tool" and m.get("tool_call_id")
                and _json_object(m.get("content")).get("ok") is True}
    return any(name == "pa_desk" and args.get("operation") in RECORD_OPS and call_id in recorded
               for _, call_id, name, args in _assistant_calls(turn))


def _without_fences(reply: str) -> str:
    lines = []
    fence = ""
    for line in reply.splitlines(keepends=True):
        marker = line.lstrip(" ")
        if len(line) - len(marker) > 3:
            marker = line
        if fence:
            if marker.startswith(fence) and not marker[len(fence):].lstrip(fence[0]).strip():
                fence = ""
            continue
        if marker.startswith(("```", "~~~")):
            length = len(marker) - len(marker.lstrip(marker[0]))
            if marker[0] == "~" or marker.find("`", length) == -1:
                fence = marker[:length]
                continue
        lines.append(line)
    return "".join(lines)


def _media_paths(reply: str) -> dict[str, None]:
    paths = {}
    for match in MEDIA_RE.finditer(reply):
        token = match[1].lstrip("`\"'*_").rstrip(PATH_TRAILING)
        path = MEDIA_SUFFIX_RE.split(token, maxsplit=1)[0]
        if path:
            paths[path] = None
    return paths


def _inline_code_spans(reply: str):
    start = None
    line_start = skip_before = 0
    for match in INLINE_MARKER_RE.finditer(reply):
        if match.start() < skip_before:
            continue
        marker = match[0]
        if marker in ("\r", "\n"):
            start = None
            line_start = match.end()
        elif marker == "`":
            if start is None:
                start = match.end()
            else:
                yield start, match.start()
                start = None
        elif (marker.startswith("```") and match.start() - line_start <= 3
              and not reply[line_start:match.start()].strip(" ")):
            # A line that looks like a fence can be a same-line code span.
            for closing in INLINE_MARKER_RE.finditer(reply, match.end()):
                if closing[0] in ("\r", "\n"):
                    break
                if closing[0] == marker:
                    skip_before = closing.end()
                    yield match.end(), closing.start()
                    break


def _body_substitutions(command: str, pos: int, end: int):
    while match := BODY_SUB_RE.search(command, pos, end):
        pos = match.end()
        if match[0].startswith("\x60"):
            yield command[match.start() + 1:pos - 1]
        elif match[0] == "$(":
            depth = 1
            for token in SUB_PAREN_RE.finditer(command, pos, end):
                depth += (token[0] == "(") - (token[0] == ")")
                if not depth:
                    yield command[pos:token.start()]
                    pos = token.end()
                    break
            else:
                return


def _heredoc_commands(command: str):
    if "<<" not in command:
        yield command, True
        return
    markers, parts = [], []
    start = pos = arithmetic = 0
    while match := SHELL_HEREDOC_RE.search(command, pos):
        pos = match.end()
        token = match[0]
        if token == "$((":
            arithmetic += 2
        elif arithmetic:
            arithmetic += (token == "(") - (token == ")")
        elif token.startswith("<<"):
            word = next(match[k] for k in ("plain", "single", "double") if match[k] is not None)
            markers.append((match["tabs"], word, match["plain"] is None))
        elif token == "\n" and markers:
            parts.append(command[start:pos])
            for tabs, word, quoted in markers:
                for line in SHELL_LINE_RE.finditer(command, pos):
                    closer = line[0].removesuffix("\n").removesuffix("\r")
                    if (closer.lstrip("\t") if tabs else closer) == word:
                        if not quoted:
                            yield from ((body, False) for body in _body_substitutions(command, pos, line.start()))
                        pos = line.end()
                        break
                else:
                    if not quoted:
                        yield from ((body, False) for body in _body_substitutions(command, pos, len(command)))
                    yield "".join(parts), True
                    return
            start = pos
            markers.clear()
    parts.append(command[start:])
    yield "".join(parts), True


def _literal_probe(source, match):
    if not PROBE_HEAD_RE.fullmatch(match[0]):
        return False
    tail = PROBE_TAIL_RE.match(source, match.end())
    return bool(tail and bool(tail["before"]) != bool(tail["after"])
                and PROBE_PROMPT_RE.fullmatch(tail["prompt"]))


def _shell_launches(command: str, *, check_probes=False):
    command = command.replace("\\\n", "")
    for source, top_level in _heredoc_commands(command):
        simple = check_probes and top_level
        pipe_end = None
        for match in DISPATCH_CMD_RE.finditer(source):
            if match["compound"]:
                simple = False  # The scanner does not resolve compound command input.
            if match["pipe"]:
                pipe_end = match.end()
            if match["launch"] is None:
                continue
            script = match["script"]
            if script is None:
                yield bool(simple and _literal_probe(source, match)
                           and (pipe_end is None or
                                not PIPE_CONTINUATION_RE.fullmatch(source, pipe_end, match.start())))
                pipe_end = None
                continue
            quote, script = script[0], script[1:-1]
            if quote == '"':
                script = re.sub(r'\\([\\\x60"$\n])', lambda m: m[1].rstrip("\n"), script)
            if quote in "'\"":
                yield from _shell_launches(script)


def _shell_dispatch(command: str) -> bool:
    return next(_shell_launches(command), None) is not None


def _only_probes(command: str) -> bool:
    launches = list(_shell_launches(command, check_probes=True))
    # An agent name outside a recognized probe may be a launch the scanner cannot see.
    # Count again without quotes and escapes, since the shell reads c'odex' as codex.
    bare = re.sub(r"""\\\n|['"\\]""", "", command)
    # An expansion can hide a launch, such as $RUNNER exec, so a command with $ or a backtick is never only a probe.
    return not set("$`") & set(command) and bool(launches) and all(launches) and all(
        len(AGENT_WORD_RE.findall(text)) == len(launches) for text in (command, bare))


class DeskHooks:
    def __init__(self, root: Path, get_config: Callable[[str, Any], Any], plans_dir: Path | None = None):
        self.root = Path(root)
        self.get_config = get_config
        self.data_dir = self.root / "plugin-data" / "personal-assistant"
        self.log_path = self.data_dir / "desk-shadow.jsonl"
        self.history_dir = self.data_dir / "plan-history"
        self.plans_dir = Path(plans_dir) if plans_dir else self.root / "workspace" / ".hermes" / "plans"
        self._pending: dict[tuple[str, str] | tuple[str, str, frozenset[Path]], dict[Path, str | None]] = {}
        self._warned_files: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._dispatches: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._used_rows: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()
        self._clock = lambda: datetime.now(timezone.utc)
        self.judge_capture = None
        self.reports = None

    def _desk_rows(self, *, extra_fields=(), strict=False) -> list[dict]:
        try:
            from . import desk
            from .state import Ledger

            return [dict(id=row["action_id"], **{key: row[key] for key in ("state", "created_at", "updated_at")},
                         **{key: row["fields"].get(key) for key in
                            ("title", "project", "source_ref", "wake", "loop_kind", *extra_fields)},
                         # Only pa_desk may say that it released a wake.
                         last_wake=row["fields"].get("last_wake") if row["fields"].get("desk") is True else None)
                    for row in desk._rows(Ledger(self.root, read_only=True))]
        except Exception:
            if strict:
                raise
            return []

    def _desk_setting(self, key, default):
        desk = self.get_config("desk", {})
        return desk.get(key, default) if isinstance(desk, dict) else default

    def _covering_row(self, text, rows, *, kinds, recent_filter=None):
        rows = [row for row in rows if row["state"] == "open" and row.get("loop_kind") in kinds]
        folded = text.casefold()
        ids = {match[0].removeprefix("desk:") for match in DESK_ID_RE.finditer(text)}
        for row in rows:
            if row["id"].removeprefix("desk:") in ids:
                return row["id"], "id"
        def collapse(value):
            return " ".join(value.split())

        for field, minimum, haystack in (("title", 12, collapse(folded)), ("source_ref", 6, folded)):
            for row in rows:
                value = (row.get(field) or "").casefold()
                if field == "title":
                    value = collapse(value)
                elif len(value) < 12 and not re.search(r"[:/#\d]", value):
                    continue
                if len(value) >= minimum and value in haystack:
                    return row["id"], field
        if recent_filter is None:
            return None
        minutes = self._desk_setting("cover_recent_minutes", 10)
        if type(minutes) not in (int, float) or not minutes > 0:
            return None
        for row in rows:
            try:
                created = datetime.fromisoformat(row.get("created_at") or "")
            except (TypeError, ValueError):
                continue
            if 0 <= (self._clock() - created.replace(tzinfo=created.tzinfo or timezone.utc)).total_seconds() <= minutes * 60:
                if recent_filter(row["id"]):
                    return row["id"], "recent"
        return None

    def _source_key(self, session_id, message, direction) -> str:
        content = message.get("content")
        if isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(f"{message['role']}\n{'' if content is None else content}".encode("utf-8"))
        return f"hermes:{session_id}:{digest.hexdigest()[:12]}:{int(self._clock().timestamp() * 1000)}:{direction}"

    def _with_suffix(self, warning, event, session_id):
        with suppress(Exception):
            templates = self._desk_setting("warning_suffix", {})
            template = templates.get(event) if isinstance(templates, dict) else None
            if isinstance(template, str) and template:
                at = self._clock().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                source = TURN_SOURCE.get()
                fields = dict(source=(source() or "") if source else "", session_id=session_id, at=at, event=event)
                formatter = Formatter()
                parts = []
                for literal, name, spec, conv in formatter.parse(template):
                    parts.append(literal)
                    if name is None:
                        continue
                    field = "{" + name + ("!" + conv if conv else "") + (":" + spec if spec else "") + "}"
                    base = re.split(r"[.\[]", name, maxsplit=1)[0]
                    parts.append(formatter.vformat(field, (), fields) if base in fields else field)
                suffix = " ".join("".join(parts).split())[:240]
                if suffix:
                    return warning + " " + suffix
        return warning

    # ---- config / logging -------------------------------------------------
    @property
    def owner_names(self) -> tuple:
        """Names the plan guard treats as the owner (config desk.owner_names, plus generic words)."""
        desk = self.get_config("desk", {}) or {}
        names = desk.get("owner_names") if isinstance(desk, dict) else None
        extra = tuple(str(n) for n in names) if isinstance(names, (list, tuple)) else ()
        return extra + DEFAULT_OWNER_NAMES

    @property
    def mode(self) -> str:
        mode = str(self.get_config("desk_hooks", "off") or "off").lower()
        return mode if mode in MODES else "off"

    def log(self, event: str, **fields: Any) -> None:
        try:
            if event in SOURCE_EVENTS and (source := TURN_SOURCE.get()):
                if key := source():
                    fields["source"] = key
            record = {"at": _now(), "mode": self.mode, "event": event, **fields}
            for name, value in record.items():
                if isinstance(value, str):
                    record[name] = value[:4000]
                elif isinstance(value, list):
                    record[name] = [item[:4000] if isinstance(item, str) else item for item in value]
            with self._lock:
                self.data_dir.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, allow_nan=False) + "\n")
        except Exception:
            pass

    # ---- pre_llm_call: inbox capture + promise check ----------------------
    @_fail_open
    @_turn_source
    def on_pre_llm_call(self, session_id: str = "", user_message: Any = "",
                        conversation_history: Any = None, platform: str = "", sender_id: str = "",
                        parent_session_id: str = "", **_: Any) -> dict[str, str] | None:
        mode = self.mode
        if mode == "off":
            return None
        if self.judge_capture is not None and parent_session_id:
            self.judge_capture.remember_child(session_id, _.get("turn_id"))
        text = _text(user_message)
        for attrs in BIRDIE_RE.findall(text):
            meta = dict(ATTR_RE.findall(attrs))
            self.log("inbox_capture", source="birdie", sender=meta.get("from"),
                     message_id=meta.get("message_id"), thread_id=meta.get("thread_id"),
                     kind=meta.get("kind"), would="upsert row keyed by thread_id")
        for deleg in DELEG_RE.findall(text):
            self.log("inbox_capture", source="delegation", key=deleg, would="upsert linked task row")
        for proc, state, code in PROC_RE.findall(text):
            self.log("inbox_capture", source="background", key=proc, state=state.lower(),
                     exit_code=code or None, would="upsert linked task row")
        warnings = [self._promise_check(conversation_history)]
        try:
            opening, turn = _last_turn(conversation_history)
            calls = list(_assistant_calls(turn))
            results = _tool_results(turn)
            resolved_calls = list(self._turn_calls(calls, results))
            if self.reports is not None:
                self._reports(self.reports.sent, resolved_calls, turn_ended=True)
            warnings.append(self._awaited_warning(resolved_calls))
            reply = next((m for m in reversed(turn) if m.get("role") == "assistant"), {})
            final = _text(reply.get("content"))
            visible_reply = _without_fences(final)
            attachments = _media_paths(visible_reply)
            self._stale_voice(attachments, resolved_calls)
            if final.strip():
                self._truncated_helper(opening, final, calls, results)
                if not parent_session_id and "[SILENT]" not in final:
                    warnings.append(self._file_warning(
                        visible_reply, attachments, platform, sender_id, session_id,
                        _text(opening.get("content")) if opening else "",
                    ))
        except Exception:
            pass
        if self.reports is not None:
            self._reports(self.reports.received, text)
        # warnings are appended in this order and only trailing ones can be missing, so zip pairs them correctly.
        names = ("promise_unrecorded", "awaited_unwatched", "file_unattached")
        if mode == "enforce" and (context := "\n".join(self._with_suffix(w, e, session_id)
                                                       for e, w in zip(names, warnings) if w)):
            return {"context": context}
        return None

    def _reports(self, step, *args, **kwargs) -> None:
        try:
            step(*args, **kwargs)
        except Exception as exc:  # a report must never cost the turn its other checks
            self.log("reports_failed", reason=type(exc).__name__)

    def _promise_check(self, history: Any) -> str | None:
        _, turn = _last_turn(history)
        reply = next((m for m in reversed(turn) if m.get("role") == "assistant"), {})
        return self._check_reply(_text(reply.get("content")),
                                 lambda: _desk_recorded(turn))

    def _check_reply(self, final, desk_recorded):
        promises = sorted({p.lower() for p in PROMISE_RE.findall(final)})
        asks = [line.strip()[:160] for line in final.splitlines()
                if line.strip().endswith("?") and len(line.strip()) > 12 and not line.strip().startswith(">")]
        if not promises and not asks:
            return None
        if desk_recorded():
            return None
        if asks and not promises:
            # The incoming turn may already answer the question.
            self.log("ask_unrecorded", questions=asks[:4], would="create ask row (owner reply pending)")
            return None
        with suppress(Exception):
            if match := self._covering_row(final, self._desk_rows(), kinds={"our_promise", "task", "waiting_on_them"}):
                self.log("promise_covered", row=match[0], by=match[1], phrases=promises[:6])
                return None
        self.log("promise_unrecorded", phrases=promises[:6], excerpt=final[:240])
        return ("Desk check: your last reply promised something (" + ", ".join(promises[:3]) +
                ") but no pa_desk create or update was recorded this turn. Record it or say it's dropped.")

    def _turn_calls(self, calls, results):
        for index, call_id, name, args in calls:
            _, result = results.get(call_id, (None, None))
            ok = (_json_object(result).get("ok") is True if name == "pa_desk"
                  else result is not None and not self._failed(result))
            yield index, name, args, _text(result), ok

    def _turn_tool_names(self, setting: str, default: str) -> set[str]:
        desk = self.get_config("desk", {})
        names = desk.get(setting) if isinstance(desk, dict) else None
        return {name for name in names if isinstance(name, str)} if isinstance(names, list) else {default}

    @staticmethod
    def _expects_answer(args) -> bool:
        kind = str(args.get("kind")).lower()
        if kind != "question" and (args.get("in_reply_to") or args.get("reply_to")):
            return False  # A decision sent as a reply is the answer, not a request for one.
        return ((kind in ("decision", "question") or str(args.get("priority")).lower() == "p1")
                and not _says_no_answer(_text(args.get("content") or args.get("message"))))

    def _reply_watched(self, calls) -> bool:
        wait_tools = self._turn_tool_names("reply_wait_tools", "birdie_wait_for_reply")
        rows = None
        for _, name, args, _, ok in calls:
            if not ok:
                continue
            if name in wait_tools or (name == "pa_desk" and args.get("operation") == "wait"):
                return True
            if name == "pulse" and str(args.get("action", "")).lower() == "create":
                ids = {match[0].removeprefix("desk:")
                       for match in DESK_ID_RE.finditer("\n".join(map(str, args.values())))}
                if ids and rows is None:
                    rows = {row["id"]: row["loop_kind"] for row in self._desk_rows()}
                # A wake for a task, promise or ask row watches that row, not this reply.
                if not ids or any(rows.get(row_id, "waiting_on_them") == "waiting_on_them" for row_id in ids):
                    return True
        return False

    def _awaited_warning(self, calls) -> str | None:
        send_tools = self._turn_tool_names("awaited_send_tools", "birdie_send_message")
        sends = [(name, args) for _, name, args, _, ok in calls
                 if ok and name in send_tools and self._expects_answer(args)]
        if not sends or self._reply_watched(calls):
            return None
        warning = None
        for name, args in sends[:4]:
            kind, priority = args.get("kind"), args.get("priority")
            target = {"to": args["to"]} if "to" in args else {}
            self.log("awaited_unwatched", tool=name, kind=kind, priority=priority, **target,
                     would="register a pa_desk wait or a pulse create for the reply")
            if warning is None:
                warning = (f"Desk check: you sent a message that expects an answer "
                           f"(to {args.get('to') or 'someone'}, {kind or priority}) but set no wait "
                           "(pa_desk wait or pulse create). Register one, or say why none is needed.")
                warning = " ".join(warning.splitlines())
        return warning

    def _file_warning(self, reply: str, attachments: dict[str, None],
                      platform: str, sender_id: str, session_id: str, opening_text: str) -> str | None:
        desk = self.get_config("desk", {})
        desk = desk if isinstance(desk, dict) else {}
        if desk.get("file_attach_check") is False:
            return None

        def list_setting(name, default):
            value = desk.get(name)
            return value if isinstance(value, list) else default

        platforms = list_setting("file_attach_platforms", ("telegram",))
        if platform.lower() not in {name.lower() for name in platforms if isinstance(name, str)}:
            return None
        senders = list_setting("file_attach_senders", ())
        if senders and str(sender_id) not in {str(sender) for sender in senders}:
            return None
        extensions = list_setting("file_attach_extensions", FILE_ATTACH_EXTENSIONS)
        extensions = {ext.lower().removeprefix(".") for ext in extensions if isinstance(ext, str)}

        attached_paths = {os.path.expanduser(path) for path in attachments}
        spans = _inline_code_spans(reply)
        span = None
        seen = set()
        paths = []
        reasons = []
        for match in LOCAL_PATH_RE.finditer(reply):
            if len(seen) == 32:
                break
            if not (token := match["path"]):
                continue
            path = token.rstrip(PATH_TRAILING)
            _, dot, extension = path.rpartition(".")
            if not dot or extension.lower() not in extensions or path in seen:
                continue
            seen.add(path)
            expanded = os.path.expanduser(path)
            if expanded in attached_paths or path in opening_text:
                continue
            start = match.start("path")
            if span is None:
                span = next(spans, None)
            while span is not None and span[1] <= start:
                span = next(spans, None)
            if span is not None and span[0] <= start:
                reason = "inline_code"
            else:
                try:
                    if os.path.isfile(expanded):
                        continue
                except Exception:
                    pass
                reason = "missing_on_disk"
            key = (session_id, path)
            with self._lock:
                if key in self._warned_files:
                    continue
                self._warned_files[key] = None
                if len(self._warned_files) > 512:
                    self._warned_files.popitem(last=False)
            paths.append(path)
            reasons.append(reason)
            if len(paths) == 4:
                break
        if paths:
            self.log("file_unattached", paths=paths, reasons=reasons, platform=platform,
                     would="attach each file with a MEDIA: line, or say why not")
            detail = "in code" if reasons[0] == "inline_code" else "no file on disk"
            return ("Desk check: your last reply named a file the owner did not receive "
                    f"({paths[0]}: {detail}). Attach it with a MEDIA: line, fix the path, or say why not.")
        return None

    def _stale_voice(self, attachments: dict[str, None], calls) -> None:
        speech_tools = self._turn_tool_names("speech_tools", "text_to_speech")
        produced = [result for _, name, _, result, ok in calls if ok and name in speech_tools]
        stale = []
        checked = 0
        for path in attachments:
            if not path.lower().endswith(".ogg"):
                continue
            checked += 1
            basename = re.compile(rf"(?<![\w.-]){re.escape(Path(path).name)}(?![\w.-])")
            if not any(path in result or basename.search(result) for result in produced):
                stale.append(path)
            if len(stale) == 4 or checked == 32:
                break
        if stale:
            self.log("stale_voice", paths=stale, would="generate a fresh voice note for this reply")

    def _truncated_helper(self, opening, final: str, calls, results) -> None:
        if PARTIAL_RE.search(final):
            return
        opening_text = _text(opening.get("content")) if opening else ""
        marker = (-1, opening_text, "async") if TRUNCATED_RE.search(opening_text) else None
        for _, call_id, name, _ in calls:
            if name != "delegate_task" or call_id not in results:
                continue
            index, result = results[call_id]
            result_text = _text(result)
            if (marker is None or index > marker[0]) and (
                TRUNCATED_RE.search(result_text) or _delegate_truncated(result)
            ):
                marker = (index, result_text, "delegate_task")
        if marker is None:
            return
        position, marker_text, source = marker
        if any(index > position and self._is_dispatch(name, args) for index, _, name, args in calls):
            return
        match = DELEG_RE.search(marker_text)
        self.log("truncated_helper", source=source, key=match[1] if match else None,
                 would="re-dispatch the remainder or tell the owner the result is partial")

    # ---- pre_tool_call: dispatch gate + plan guard (before) ----------------
    @_fail_open
    def on_pre_tool_call(self, tool_name: str = "", args: Any = None, **kwargs: Any) -> dict[str, str] | None:
        mode = self.mode
        if mode == "off":
            return None
        args = args if isinstance(args, dict) else {}
        verdict = None
        dispatch = self._is_dispatch(tool_name, args)
        if dispatch and tool_name == "terminal" and _only_probes(str(args.get("command", ""))):
            dispatch = False
            with suppress(Exception):
                self.log("dispatch_probe", tool=tool_name, summary=self._dispatch_summary(tool_name, args))
        row_id = self._first_desk_id(args) if dispatch else None
        unregistered = dispatch and row_id is None
        if unregistered and mode == "enforce":
            desk = self.get_config("desk", {})
            if isinstance(desk, dict) and desk.get("enabled") is True:
                verdict = {"action": "block", "message": "Desk: register this helper with pa_desk operation task, "
                           "then include desk:<action_id> (the returned pa:desk:… id) in the launch."}
        try:
            match = self._dispatch_match(tool_name, args, kwargs.get("session_id", ""), row_id) if dispatch else None
            if match or unregistered:
                event, fields = match or ("dispatch_unregistered", {})
                self.log(event, tool=tool_name, summary=self._dispatch_summary(tool_name, args), **fields)
                if match:
                    verdict = None
            if tool_name == "pulse" and str(args.get("action", "")) in ("cancel", "pause", "off") \
                    and "pa:" not in json.dumps(args, ensure_ascii=False):
                self._wake_change(args)
            self._save_before(tool_name, args, kwargs.get("session_id", ""), kwargs.get("tool_call_id"))
        except Exception:
            pass
        return verdict

    def _is_dispatch(self, tool_name: str, args: dict) -> bool:
        if tool_name == "delegate_task":
            return str(args.get("action") or "spawn") in ("spawn", "continue")
        if tool_name == "terminal":
            return _shell_dispatch(str(args.get("command", "")))
        return False

    def _first_desk_id(self, value: Any) -> str | None:
        if isinstance(value, str):
            match = DESK_ID_RE.search(value)
            return match[0].removeprefix("desk:") if match else None
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, list):
            return next((row for item in value if (row := self._first_desk_id(item))), None)
        return None

    def _dispatch_summary(self, tool_name: str, args: dict, limit=160) -> str:
        if tool_name == "terminal":
            return str(args.get("command", ""))[:limit]
        tasks = args.get("tasks") or []
        goal = (tasks[0].get("goal", "") if isinstance(tasks, (list, tuple)) and tasks
                and isinstance(tasks[0], dict) else args.get("message", ""))
        return str(goal)[:limit]

    @staticmethod
    def _strip_launch_ids(text):
        text = DESK_ID_RE.sub("", text)
        return re.sub(r"(?<![\w:-])desk:(?![\w:-])", "", text, flags=re.I)

    def _dispatch_key(self, tool_name, args) -> str | None:
        def walk(value):
            if isinstance(value, str):
                # Keep line breaks (a shell separator); collapse spaces within lines and drop empty lines,
                # so an id removed from its own line still matches the id-less retry.
                lines = (" ".join(line.split()) for line in self._strip_launch_ids(value).splitlines())
                return "\n".join(line for line in lines if line).casefold()
            if isinstance(value, dict):
                return {key: walk(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [walk(item) for item in value]
            return value

        walked = walk(args)
        desk_id = args.get("desk_id")
        if walked.get("desk_id") == "" and isinstance(desk_id, str) and DESK_ID_RE.search(desk_id):
            del walked["desk_id"]
        text = json.dumps(walked, ensure_ascii=False, sort_keys=True, default=str)
        if re.search(r"\w", text):
            return f"{tool_name}:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"

    def _prune_used_rows(self) -> float:
        # Caller holds self._lock.
        now = self._clock().timestamp()
        cutoff = now - 24 * 60 * 60
        for row_id in [row for row, first_used in self._used_rows.items() if first_used < cutoff]:
            del self._used_rows[row_id]
        return now

    def _claim_recent_dispatch_row(self, row_id):
        with self._lock:
            now = self._prune_used_rows()
            if row_id in self._used_rows or len(self._used_rows) >= 4096:
                return False
            self._used_rows[row_id] = now
            return True

    def _dispatch_match(self, tool_name, args, session_id, row_id):
        launch_key = None
        with suppress(Exception):
            launch_key = self._dispatch_key(tool_name, args)
        with suppress(Exception):
            key = (session_id, launch_key)
            with self._lock:
                if row_id is not None:
                    now = self._prune_used_rows()
                    self._used_rows.setdefault(row_id, now)
                    if launch_key is not None:
                        self._dispatches[key] = row_id
                        if len(self._dispatches) > 256:
                            self._dispatches.popitem(last=False)
                    return None
                if launch_key is not None and (row := self._dispatches.get(key)):
                    return "dispatch_retry", {"row": row}
            if match := self._covering_row(
                json.dumps(args, ensure_ascii=False), self._desk_rows(),
                kinds={"task"}, recent_filter=self._claim_recent_dispatch_row,
            ):
                return "dispatch_covered", {"row": match[0], "by": match[1]}

    def _wake_change(self, args):
        action, wake_id = args.get("action"), args.get("id")
        if wake_id in (None, ""):
            wake_id = args.get("wake_id")
        fields = {}
        try:
            if wake_id not in (None, ""):
                released = finished = None
                for row in self._desk_rows():
                    if released is None and row.get("last_wake") is not None and str(row["last_wake"]) == str(wake_id):
                        released = row
                    if row.get("wake") is None or str(row["wake"]) != str(wake_id):
                        continue
                    if row["state"] == "open":
                        fields = {"row": row["id"]}
                        break
                    if finished is None and row["state"] in ("closed", "parked"):
                        finished = row
                else:
                    if released is not None:
                        self.log("wake_change_ok", action=action, wake_id=wake_id,
                                 row=released["id"], state=released["state"], by="released")
                        return
                    if finished is not None:
                        self.log("wake_change_ok", action=action, wake_id=wake_id,
                                 row=finished["id"], state=finished["state"])
                        return
        except Exception:
            fields = {}
        self.log("wake_change_untracked", action=action, wake_id=wake_id, reason=str(args.get("reason", ""))[:160],
                 would="confirm no open desk row/promise depends on this wake before it stops", **fields)

    # ---- post_tool_call: delivery check + plan guard (after) ---------------
    @_fail_open
    def on_post_tool_call(self, tool_name: str = "", args: Any = None, result: Any = None, **kwargs: Any) -> None:
        if self.mode == "off":
            return None
        args = args if isinstance(args, dict) else {}
        if self.reports is not None and result is not None:
            # Answers read with these tools never arrive as a user message. Their text may well say "failed".
            if tool_name in {*INBOX_TOOLS, *self._turn_tool_names("reply_wait_tools", "birdie_wait_for_reply")}:
                self._reports(self.reports.received, _text(result))
            elif not self._failed(result):
                self._reports(self.reports.sent, [(0, tool_name, args, _text(result), True)])
        if self._is_delivery(tool_name, args) and self._failed(result):
            target = {key: args[key] for key in ("to", "recipient", "chat_id") if args.get(key) is not None}
            self.log("delivery_failed", tool=tool_name, detail=_text(result)[:240],
                     would="reopen linked row as delivery_failed", **target)
        if paths := list(self._plan_paths(tool_name, args)):
            session_id = kwargs.get("session_id", "")
            call_id = kwargs.get("tool_call_id")
            key = (session_id, call_id) if call_id else (session_id, tool_name, frozenset(paths))
            with self._lock:
                snapshots = self._pending.pop(key, {})
            for path in paths:
                if (before := snapshots.get(path)) is not None:
                    self._compare_after(path, before)
        return None

    def _is_delivery(self, tool_name: str, args: dict) -> bool:
        if tool_name in ("birdie_send_message", "text_to_speech"):
            return True
        if tool_name == "pulse" and "pa:" in json.dumps(args, ensure_ascii=False):
            return True  # the wake pa_desk asked for: a failed create/cancel leaves the row without its clock
        if tool_name != "terminal":
            return False
        desk = self.get_config("desk", {})
        names = desk.get("delivery_tools") if isinstance(desk, dict) else None
        names = names if isinstance(names, (list, tuple)) else DEFAULT_DELIVERY_TOOLS
        command = str(args.get("command", ""))
        return any(isinstance(name, str) and name and name in command for name in names)

    @staticmethod
    def _failed(result: Any) -> bool:
        text = _text(result)
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict):
            if data.get("success") is False or data.get("error"):
                return True
            code = data.get("exit_code")
            if isinstance(code, int) and code != 0:
                return True
            out = str(data.get("output", ""))
            if "Audio played" in out:
                return False
            return bool(re.search(r"\b(error|failed|refused|timed out|Expected text or audio)\b", out, re.I))
        return bool(re.search(r"\b(error|failed|refused)\b", text[:400], re.I))

    # ---- plan guard ---------------------------------------------------------
    def _plan_paths(self, tool_name: str, args: dict):
        if tool_name not in ("write_file", "patch"):
            return
        raw = args.get("path")
        patch = args.get("patch") if tool_name == "patch" and args.get("mode") == "patch" else None
        paths = ([raw] if raw else []) + PATCH_PATH_RE.findall(str(patch or ""))
        seen = set()
        for raw in dict.fromkeys(str(path).strip() for path in paths):
            try:
                path = Path(raw).expanduser()
                if not path.is_absolute():
                    path = Path(args.get("cwd") or args.get("workdir") or ".").expanduser() / path
                path = path.resolve()
                if path not in seen and path.suffix == ".md" and (
                    "/.hermes/plans/" in path.as_posix() or path.is_relative_to(self.plans_dir.resolve())
                ):
                    seen.add(path)
                    yield path
            except (OSError, RuntimeError, ValueError):
                continue

    @staticmethod
    def _read_plan(path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8") if path.exists() else ""
        except (OSError, UnicodeError):
            return None

    def _save_before(self, tool_name: str, args: dict, session_id: str, call_id: str | None) -> None:
        snapshots = {path: self._read_plan(path) for path in self._plan_paths(tool_name, args)}
        if not snapshots:
            return
        key = (session_id, call_id) if call_id else (session_id, tool_name, frozenset(snapshots))
        with self._lock:
            self._pending.pop(key, None)
            self._pending[key] = snapshots
            if len(self._pending) > 32:
                self._pending.pop(next(iter(self._pending)))

    def _archive_before(self, path: Path, before: str) -> Path:
        digest = hashlib.sha256(before.encode()).hexdigest()[:12]
        folder = self.history_dir / path.name
        with self._lock:
            folder.mkdir(parents=True, exist_ok=True)
            copy = folder / f"{time.strftime('%Y%m%dT%H%M%S')}-{digest}.md"
            if not copy.exists():
                copy.write_text(before, encoding="utf-8")
        return copy

    def _compare_after(self, path: Path, before: str) -> None:
        after = self._read_plan(path)
        if after is None:
            return
        lost = sorted(_sections(before) - _sections(after))
        before_bytes, after_bytes = len(before.encode()), len(after.encode())
        shrink = before_bytes - after_bytes
        shrunk = len(lost) >= 3 or (shrink >= 5000 and shrink >= 0.10 * max(before_bytes, 1))
        owed_re = owed_line_re(self.owner_names)
        dropped = [line.strip()[:200] for line in before.splitlines()
                   if owed_re.search(line) and line.strip() and line.strip() not in after]
        unlinked = [line for line in dropped if not OWED_ID_RE.search(line)]
        copy = self._archive_before(path, before) if shrunk or unlinked else None
        if shrunk:
            self.log("plan_shrunk", file=path.name, lost_sections=lost[:10], shrink_bytes=shrink,
                     before_copy=str(copy))
        if unlinked:
            self.log("owed_line_dropped", file=path.name, lines=unlinked[:8], before_copy=str(copy),
                     would="block: owed return removed without a desk id")
        if after_bytes > SOFT_PLAN_BYTES:
            self.log("plan_over_budget", file=path.name, bytes=after_bytes,
                     would="archive plan, start next file")

    # ---- post_compaction --------------------------------------------------------
    @_fail_open
    def on_post_compaction(self, session_id: str = "", kind: str = "", **_: Any) -> None:
        if self.mode == "off":
            return None
        desk_config = self.get_config("desk", {}) or {}
        if not (isinstance(desk_config, dict) and desk_config.get("enabled")):
            self.log("compaction", kind=kind, rendered=False, reason="desk.enabled is false")
            return None
        try:  # same renderer pa_desk uses; read-only ledger, writes only DESK.md under the profile
            from . import desk
            desk.render_locked(self.root, desk_config)
            self.log("compaction", kind=kind, rendered=True)
        except Exception as exc:  # never break compaction
            self.log("compaction", kind=kind, rendered=False, reason=type(exc).__name__)
        return None


def register_desk_hooks(ctx: Any, root: Path, get_config: Callable[[str, Any], Any]) -> DeskHooks | None:
    hooks = DeskHooks(root, get_config)
    if hooks.mode == "off":
        return None
    ctx.register_hook("pre_llm_call", hooks.on_pre_llm_call)
    ctx.register_hook("pre_tool_call", hooks.on_pre_tool_call)
    ctx.register_hook("post_tool_call", hooks.on_post_tool_call)
    ctx.register_hook("post_compaction", hooks.on_post_compaction)
    if reports_mode(get_config("desk", {})) != "off":
        hooks.reports = DeskReports(hooks)
    if hooks._desk_setting("judge_capture", False) is True:
        from .desk_judge_capture import JudgeCapture

        hooks.judge_capture = JudgeCapture(hooks, ctx)
        hooks.judge_capture.prune(registration=True)
        ctx.register_hook("post_llm_call", hooks.judge_capture.capture)
    return hooks
