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
REPORT_RE = re.compile(r"(?:desk:)?(pa:desk:[0-9a-f]{16}|(?<=desk:)[0-9a-f]{8})[ :\u2013\u2014-]+(progress|blocked|done)"
                       r"(?:\s*:|\s+[\u2013\u2014-])\s*(\S.*)", re.I)
PROOF_RE = re.compile(r"\s*\|\s*proof\s*:\s*", re.I)
MESSAGE_RE = re.compile(r"<birdie-message\b([^>]*)>(.*?)</birdie-message>", re.I | re.S)
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
THREAD_RE = re.compile(r"\bthread_id\W+(thr_\w+)")
KINDS = ("progress", "done", "blocked")
INBOX_TOOLS = ("birdie_check_inbox",)
MAX_TEXT, MAX_PROOF, MAX_REPORTS, MAX_ENTRIES = 300, 1000, 20, 500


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
    """Reports by row id, oldest first. A damaged entry is left out."""
    try:
        reports = _load(_path(root))["reports"]
    except (OSError, ValueError, TypeError, AttributeError):
        return {}
    return {row_id: [item for item in items if isinstance(item, dict)]
            for row_id, items in reports.items() if isinstance(items, list)}


def _rows_of(thread) -> list[str]:
    rows = thread.get("rows") if isinstance(thread, dict) else None
    return [row_id for row_id in rows if isinstance(row_id, str)] if isinstance(rows, list) else []


def handed_out(root) -> set[str]:
    """Row ids that a sent message named, so some session already has the work."""
    try:
        threads = _load(_path(root))["threads"].values()
    except (OSError, ValueError, TypeError, AttributeError):
        return set()
    return {row_id for thread in threads for row_id in _rows_of(thread)}


def current(reports: list[dict]) -> dict:
    """The newest report, unless the assistant has moved the row on since it came."""
    return reports[-1] if reports and not reports[-1].get("handled") else {}


def mark_handled(root, row_ids) -> None:
    """The assistant changed the row or sent the work out again, so earlier reports are answered."""
    def change(state):
        waiting = [item for row_id in row_ids for item in state["reports"].get(row_id, ())
                   if isinstance(item, dict) and not item.get("handled")]
        for item in waiting:
            item["handled"] = True
        return bool(waiting)

    if _path(root).exists():
        update(_path(root), change)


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
    found = {}
    for line in lines[:1] + lines[-1:]:
        if match := REPORT_RE.fullmatch(re.sub(r"\*\*|`", "", line).lstrip("-*\u2022_ ").rstrip()):
            text, *proof = PROOF_RE.split(match[3], maxsplit=1)
            report = {"row": match[1].lower(), "kind": match[2].lower(), "text": text[:MAX_TEXT],
                      "proof": proof[0] if proof and len(proof[0]) <= MAX_PROOF else None}
            key = report["row"], report["kind"]
            if key not in found or report["proof"]:
                found[key] = report
    return list(found.values())


def update(path, change) -> bool:
    """Apply `change` to the stored state under a lock. Nothing is written when it returns false."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.with_name(".desk-reports.lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        state = _load(path)
        if not change(state):
            return False
        for key in list(state["reports"])[:-MAX_ENTRIES]:
            del state["reports"][key]
        with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".desk-reports.",
                                         delete=False, encoding="utf-8") as out:
            temporary = Path(out.name)
            try:
                json.dump(state, out, ensure_ascii=False)
                out.close()
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
    return True


class DeskReports:
    def __init__(self, hooks):
        self.hooks = hooks
        self.path = _path(hooks.root)
        self._seen: OrderedDict[tuple, None] = OrderedDict()

    @property
    def mode(self) -> str:
        return reports_mode(self.hooks.get_config("desk", {}))

    def _link(self, thread_id, row_ids, target, unfinished):
        new = []

        def change(state):
            threads = state["threads"]
            newest = next(reversed(threads), None) == thread_id
            old = threads.pop(thread_id, None)
            known = _rows_of(old)
            new.extend(row_id for row_id in row_ids if row_id not in known)
            threads[thread_id] = {"rows": known + new, "to": target or (old.get("to") if isinstance(old, dict) else None)}
            # A row counts as handed out while a thread names it, so an open row keeps its newest thread.
            named, spare = set(), []
            for key, thread in reversed(threads.items()):
                rows = unfinished.intersection(_rows_of(thread))
                if rows <= named:
                    spare.insert(0, key)
                named |= rows
            for key in spare[:max(0, len(threads) - MAX_ENTRIES)]:
                del threads[key]
            return not newest or threads.get(thread_id) != old

        update(self.path, change)
        if new:
            self.hooks.log("report_linked", thread_id=thread_id, rows=list(row_ids))

    def _first_time(self, *key) -> bool:
        if key in self._seen:
            return False
        self._seen[key] = None
        while len(self._seen) > MAX_ENTRIES:
            self._seen.popitem(last=False)
        return True

    def sent(self, calls, *, turn_ended=False) -> None:
        """Tie threads to the rows that sent messages name. `calls` is what DeskHooks._turn_calls yields."""
        if self.mode == "off":
            return
        tools = self.hooks._turn_tool_names("awaited_send_tools", "birdie_send_message")
        sends = [(args, match[1]) for _, name, args, result, ok in calls
                 if ok and name in tools and (match := THREAD_RE.search(result))]
        if not sends:
            return
        states = {row["id"]: row["state"] for row in self.hooks._desk_rows()}
        known, unfinished = set(states), {row_id for row_id, state in states.items() if state != "closed"}
        for args, thread_id in sends:
            rows = named_rows(str(args.get("content") or args.get("message") or ""), known)
            if rows:
                self._link(thread_id, rows, args.get("to"), unfinished)
                if not turn_ended:  # The turn check repeats sends already handled as they went out.
                    mark_handled(self.hooks.root, rows)
                    if self.mode == "on":
                        self._render()
            elif turn_ended and self.hooks._expects_answer(args) and self._first_time("unlinked", thread_id):
                self.hooks.log("handoff_unlinked", thread_id=thread_id, kind=args.get("kind"),
                               would="name the desk row in the message")

    def received(self, text: str) -> None:
        mode = self.mode
        if mode == "off" or not (messages := MESSAGE_RE.findall(text)):
            return
        threads = _load(self.path)["threads"]
        rows = {row["id"]: row["state"] for row in self.hooks._desk_rows()}
        stored, found = False, []
        for attrs, body in messages:
            meta = dict(ATTR_RE.findall(attrs))
            thread_id, message_id = meta.get("thread_id"), meta.get("message_id")
            if not self._first_time(thread_id, message_id):
                continue
            mine = threads.get(thread_id, {}).get("rows", [])
            where = {"thread_id": thread_id, "message_id": message_id}
            reports = report_lines(body)
            if not reports and mine and meta.get("kind") == "result":
                # Naming the row without a status means the sender was not told the form.
                self.hooks.log("report_missing", **where, rows=mine,
                               names_row=any(row_id in mine for row_id in named_rows(body, rows)))
            found += [(meta, where, mine, report) for report in reports]
        # One delivery can hold several messages, not in the order they were sent, and the newest report is the
        # one shown. A problem must not be hidden by a done report beside it, nor a done report by progress.
        for meta, where, mine, report in sorted(found, key=lambda item: KINDS.index(item[-1]["kind"])):
            row_id = report.pop("row")
            named = named_rows(row_id if row_id.startswith("pa:") else f"desk:{row_id}", rows)
            reason = ("unknown_row" if not named else "unknown_thread" if not mine
                      else "other_row" if named[0] not in mine
                      else "row_not_open" if rows[named[0]] not in ("open", "parked") else None)
            if reason:
                self.hooks.log("report_unmatched", **where, reason=reason, kind=report["kind"])
                continue
            self.hooks.log("report_matched", **where, row=named[0], kind=report["kind"],
                           has_proof=bool(report["proof"]), stored=mode == "on")
            if mode == "on":
                try:
                    stored |= self._store(named[0], {**report, "from": meta.get("from"), **where,
                                                     "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
                except Exception:  # Read again, the messages get another try; what is stored stays single.
                    for _, unread, _, _ in found:
                        self._seen.pop((unread["thread_id"], unread["message_id"]), None)
                    raise
        if stored:
            self._render()

    def _store(self, row_id, report) -> bool:
        def change(state):
            history = state["reports"].pop(row_id, [])
            for old in history:
                if old.get("message_id") == report["message_id"] and old.get("kind") == report["kind"]:
                    # The first and last line may name the row differently, and only one of them carries the proof.
                    if old.get("proof") or not report["proof"]:
                        return False
                    old.update(text=report["text"], proof=report["proof"])
                    state["reports"][row_id] = history
                    return True
            # Progress can be held back and arrive late, so it never replaces an unanswered done report.
            late = report["kind"] == "progress" and history and current(history).get("kind") == "done"
            history.insert(len(history) - 1 if late else len(history), report)
            state["reports"][row_id] = history[-MAX_REPORTS:]
            return True

        return update(self.path, change)

    def _render(self) -> None:
        from . import desk

        config = self.hooks.get_config("desk", {})
        if config.get("enabled") is True:
            desk.render_locked(self.hooks.root, config)
