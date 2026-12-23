"""Reports other agent sessions send back about desk rows.

A desk row is tied to the message threads that handed out its work. Links and reports live
in their own file, so a report can never change, close or re-date a row.
"""
from collections import OrderedDict
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile


FULL_ID_RE = re.compile(r"(?<![\w:-])(?:desk:)?(pa:desk:[0-9a-f]{16})(?![\w:-])")
SHORT_ID_RE = re.compile(r"(?<![\w:-])desk:([0-9a-f]{8})(?![\w:-])")
REPORT_RE = re.compile(r"(desk:(?:pa:desk:[0-9a-f]{16}|[0-9a-f]{8}))\s+(progress|blocked|done)\s*:\s*(\S.*)", re.I)
PROOF_RE = re.compile(r"\s*\|\s*proof\s*:\s*", re.I)
MESSAGE_RE = re.compile(r"<birdie-message\b([^>]*)>(.*?)</birdie-message>", re.I | re.S)
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
THREAD_RE = re.compile(r"\bthread_id\W+(thr_\w+)")
MAX_TEXT, MAX_REPORTS, MAX_ENTRIES = 300, 20, 500


def reports_mode(desk_config) -> str:
    value = desk_config.get("reports") if isinstance(desk_config, dict) else None
    if value is True:
        return "on"  # YAML reads a bare `on` as true.
    return value if value in ("shadow", "on") else "off"


def _path(root) -> Path:
    return Path(root) / "plugin-data" / "personal-assistant" / "desk-reports.json"


def _load(path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        state = {}
    return {"threads": dict(state.get("threads", {})), "reports": dict(state.get("reports", {}))}


def load_reports(root) -> dict[str, list[dict]]:
    """Reports by row id, oldest first."""
    try:
        return _load(_path(root))["reports"]
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def named_rows(text: str, known_ids) -> list[str]:
    """Desk rows a message names, by full id or by a short id that only one row has."""
    found = [match[1] for match in FULL_ID_RE.finditer(text) if match[1] in known_ids]
    for match in SHORT_ID_RE.finditer(text):
        rows = [row_id for row_id in known_ids if row_id.startswith(f"pa:desk:{match[1]}")]
        if len(rows) == 1:
            found.append(rows[0])
    return list(dict.fromkeys(found))


def report_lines(body: str) -> list[dict]:
    """Reports on the first and last lines of a message. Everything between them is ignored."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    found = []
    for line in dict.fromkeys(lines[:1] + lines[-1:]):
        if match := REPORT_RE.fullmatch(line.strip("*`_ ")):
            text, *proof = PROOF_RE.split(match[3], maxsplit=1)
            found.append({"row": match[1].lower(), "kind": match[2].lower(), "text": text[:MAX_TEXT],
                          "proof": proof[0][:MAX_TEXT] if proof else None})
    return found


class DeskReports:
    def __init__(self, hooks):
        self.hooks = hooks
        self.path = _path(hooks.root)
        self._seen: OrderedDict[tuple, None] = OrderedDict()

    @property
    def mode(self) -> str:
        return reports_mode(self.hooks.get_config("desk", {}))

    def _update(self, change):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path.with_name(".desk-reports.lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "rb+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            state = _load(self.path)
            if not change(state):
                return False
            for name in ("threads", "reports"):
                for key in list(state[name])[:-MAX_ENTRIES]:
                    del state[name][key]
            with tempfile.NamedTemporaryFile("w", dir=self.path.parent, prefix=".desk-reports.",
                                             delete=False, encoding="utf-8") as out:
                temporary = Path(out.name)
                try:
                    json.dump(state, out, ensure_ascii=False)
                    out.close()
                    os.replace(temporary, self.path)
                finally:
                    temporary.unlink(missing_ok=True)
        return True

    def _link(self, thread_id, row_ids, target, by):
        def change(state):
            thread = state["threads"].pop(thread_id, {"rows": []})
            new = [row_id for row_id in row_ids if row_id not in thread["rows"]]
            state["threads"][thread_id] = {"rows": thread["rows"] + new, "to": target or thread.get("to")}
            return bool(new)

        if self._update(change):
            self.hooks.log("report_linked", thread_id=thread_id, rows=list(row_ids), by=by)

    def sent(self, calls, *, turn_ended=False) -> None:
        """Tie threads to the rows that sent messages name. `calls` is what DeskHooks._turn_calls yields."""
        if self.mode == "off":
            return
        tools = self.hooks._turn_tool_names("awaited_send_tools", "birdie_send_message")
        sends = [(args, match[1]) for _, name, args, result, ok in calls
                 if ok and name in tools and (match := THREAD_RE.search(result))]
        if not sends:
            return
        known = {row["id"] for row in self.hooks._desk_rows()}
        unnamed, linked = [], set()
        for args, thread_id in sends:
            rows = named_rows(str(args.get("content") or args.get("message") or ""), known)
            if rows:
                self._link(thread_id, rows, args.get("to"), "id")
                linked.update(rows)
            elif self.hooks._expects_answer(args):
                unnamed.append((args, thread_id))
        if not turn_ended:
            return
        created = [match[1] for _, name, args, result, ok in calls
                   if ok and name == "pa_desk" and args.get("operation") in ("wait", "task")
                   and (match := re.search(r'"action_id"\s*:\s*"(pa:desk:[0-9a-f]{16})"', result))]
        if len(unnamed) == 1 and len(created) == 1 and created[0] not in linked:
            args, thread_id = unnamed[0]
            self._link(thread_id, created, args.get("to"), "turn")
            return
        for args, thread_id in unnamed:
            self.hooks.log("handoff_unlinked", thread_id=thread_id, kind=args.get("kind"),
                           would="name the desk row in the message")

    def received(self, text: str) -> None:
        mode = self.mode
        if mode == "off" or not (messages := MESSAGE_RE.findall(text)):
            return
        threads = _load(self.path)["threads"]
        rows = {row["id"]: row["state"] for row in self.hooks._desk_rows()}
        stored = False
        for attrs, body in messages:
            meta = dict(ATTR_RE.findall(attrs))
            thread_id, message_id = meta.get("thread_id"), meta.get("message_id")
            if (thread_id, message_id) in self._seen:
                continue
            self._seen[thread_id, message_id] = None
            while len(self._seen) > MAX_ENTRIES:
                self._seen.popitem(last=False)
            mine = threads.get(thread_id, {}).get("rows", [])
            where = {"thread_id": thread_id, "message_id": message_id}
            reports = report_lines(body)
            if not reports and mine and meta.get("kind") == "result":
                self.hooks.log("report_missing", **where, rows=mine)
            for report in reports:
                named = named_rows(report.pop("row"), rows)
                reason = ("unknown_row" if not named else "unknown_thread" if not mine
                          else "other_row" if named[0] not in mine
                          else "row_not_open" if rows[named[0]] not in ("open", "parked") else None)
                if reason:
                    self.hooks.log("report_unmatched", **where, reason=reason, kind=report["kind"])
                    continue
                self.hooks.log("report_matched", **where, row=named[0], kind=report["kind"],
                               has_proof=bool(report["proof"]), stored=mode == "on")
                if mode == "on":
                    stored |= self._store(named[0], {**report, "from": meta.get("from"), **where,
                                                     "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        if stored:
            self._render()

    def _store(self, row_id, report) -> bool:
        def change(state):
            history = state["reports"].pop(row_id, [])
            known = any(old.get("message_id") == report["message_id"] and old.get("kind") == report["kind"]
                        for old in history)
            state["reports"][row_id] = history if known else [*history, report][-MAX_REPORTS:]
            return not known

        return self._update(change)

    def _render(self) -> None:
        from . import desk

        config = self.hooks.get_config("desk", {})
        if config.get("enabled") is True:
            desk.render_locked(self.hooks.root, config)
