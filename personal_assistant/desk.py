"""Desk commitments and their profile-local Markdown view."""
from collections import defaultdict
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from .context import _confirmed, _iso_time, local_time, loop_fields, loop_state, owner_zone
from .desk_clocks import ask, clocks
from .desk_reports import current, handed_out, load_reports, mark_handled, reports_mode
from .privacy import safe_url
from .state import Ledger, legacy, now


KINDS = {
    "owe": ("our_promise", "us"),
    "ask": ("ask_owner", "owner"),
    "wait": ("waiting_on_them", "them"),
    "task": ("task", "us"),
}
TRIGGERS = ("next_contact", "at", "on_event")
PROOF_KINDS = ("message_delivered", "live_state_verified", "owner_confirmed", "artifact")
LIST_STATES = ("open", "parked", "closed", "all", "ready")
PARK_STATES = ("optional", "dropped")
NARROWING = ("trigger", "deliverable", "recipient")
ROW_FIELDS = {
    "title": "title", "recipient": "counterparty", "deliverable": "deliverable",
    "trigger": "trigger", "next_at": "chase_at", "done_when": "done_when",
    "proof_kind": "proof_kind", "rung": "rung", "project": "project",
    "tags": "tags", "source_ref": "source_ref", "priority": "priority", "blocked_by": "blocked_by",
}
CAP = 40_000

SCHEMA = {
    "name": "pa_desk",
    "description": "Track one promise, ask, wait or task per row. See personal-assistant references/desk.md for gates and HeartBeat wakes.",
    "parameters": {"type": "object", "required": ["operation"], "properties": {
        "operation": {"type": "string", "enum": [*KINDS, "update", "deliver", "park", "list", "wake_receipt"]},
        "data": {"type": "object", "description": (
            "A new row (owe, ask, wait, task) needs recipient, deliverable, trigger, next_at, done_when and proof_kind."), "properties": {
            **{name: {"type": "string"} for name in (
                "action_id", "title", "recipient", "deliverable", "done_when", "project",
                "source_ref", "reason", "wake_id",
            )},
            "trigger": {"type": "string", "enum": list(TRIGGERS)},
            "next_at": {"type": "string", "description": "ISO date or timestamp. Required for open rows."},
            "since": {"type": "string", "description": "ISO timestamp with a UTC offset. For closed lists only."},
            "revision": {"type": "string", "description": "Required for wake_receipt. Copy from wake.create.revision."},
            "proof_kind": {"type": "string", "enum": list(PROOF_KINDS)},
            "proof": {"type": "object", "properties": {name: {"type": "string"} for name in (
                "receipt_ref", "evidence", "at", "quote", "path", "report",
            )}},
            "state": {"type": "string", "enum": [*LIST_STATES, *PARK_STATES]},
            "rung": {"type": "integer", "minimum": 0, "maximum": 5},
            "tags": {"type": "array", "items": {"type": "string"}},
            "blocked_by": {"type": "array", "items": {"type": "string"},
                           "description": "IDs of rows that must close first. An empty list clears it."},
            "priority": {"type": ["string", "integer"]},
        }},
    }},
}


class DeskError(ValueError):
    def __init__(self, field, reason):
        super().__init__(reason)
        self.field = field


def error(field, reason):
    return {"ok": False, "field": field, "error": reason}


def _text(data, field, limit=None):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise DeskError(field, "expected a non-empty string")
    if limit is not None and len(value) > limit:
        raise DeskError(field, f"at most {limit} characters")
    return value.strip()


def _choice(data, field, choices):
    value = data.get(field)
    if value not in choices:
        raise DeskError(field, "expected " + " or ".join(choices))
    return value


def _time(data, field, *, timestamp=False):
    value = _text(data, field)
    if not _iso_time(value, timestamp=timestamp):
        raise DeskError(field, "expected an ISO timestamp" if timestamp else "expected an ISO date or timestamp")
    return value


def _valid_rung(value):
    return type(value) is int and 0 <= value <= 5


def _row_changes(data, *, create=False):
    if create:
        for field in ("recipient", "deliverable", "trigger", "done_when", "proof_kind", "next_at"):
            if field not in data:
                raise DeskError(field, "required")
    fields = {}
    for field in ROW_FIELDS:
        if field not in data:
            continue
        value = data[field]
        if field == "trigger":
            value = _choice(data, field, TRIGGERS)
        elif field == "proof_kind":
            value = _choice(data, field, PROOF_KINDS)
        elif field == "next_at":
            value = _time(data, field)
        elif field == "rung":
            if not _valid_rung(value):
                raise DeskError(field, "expected an integer from 0 to 5")
        elif field in ("tags", "blocked_by"):
            if not isinstance(value, list) or any(not isinstance(tag, str) or not tag.strip() for tag in value):
                raise DeskError(field, "expected a list of non-empty strings")
        elif field == "priority" and type(value) is int:
            pass
        else:
            value = _text(data, field)
        fields[ROW_FIELDS[field]] = value
    return fields


def _reported_proof(kind, reports, message_id, at):
    """Turn a stored done report into the proof the row asks for. The assistant is the one confirming it."""
    report = current(reports)
    if report.get("message_id") != message_id or report.get("kind") != "done" or not report.get("proof"):
        raise DeskError("report", "expected the message_id of this row's newest report, done and with proof, "
                                  "with no row change or new hand-off since")
    if kind == "artifact":
        return {"path": report["proof"]}
    if kind == "live_state_verified":
        return {"evidence": report["proof"], "at": at}
    raise DeskError("report", f"a report cannot prove {kind}")


def _confirmation(root, kind, proof, at):
    if not isinstance(proof, dict):
        raise DeskError("proof", "required to close a row")
    if kind == "message_delivered":
        receipt = _text(proof, "receipt_ref")
        return {"by": "agent", "at": at, "evidence": receipt, "receipt_ref": receipt}
    if kind == "live_state_verified":
        return {"by": "agent", "at": _time(proof, "at", timestamp=True), "evidence": _text(proof, "evidence")}
    if kind == "owner_confirmed":
        quote = _text(proof, "quote", limit=500)
        return {"by": "owner", "at": _time(proof, "at", timestamp=True), "evidence": quote, "quote": quote}
    if kind == "artifact":
        path = _text(proof, "path")
        url = path.lower().startswith(("http://", "https://"))
        if url and safe_url(path):
            return {"by": "agent", "at": at, "evidence": path, "path": path}
        if not url:
            try:
                relative = (root / path).resolve(strict=True).relative_to(root)
            except (OSError, RuntimeError, ValueError):
                pass
            else:
                if relative.parts:
                    return {"by": "agent", "at": at, "evidence": path, "path": path}
        raise DeskError("path", "expected an existing path under the profile or an HTTP(S) URL")
    raise DeskError("proof_kind", "row needs a declared proof kind")


def _row_state(row):
    state = loop_state(row, {})
    if state is not None and row["fields"].get("desk") is not True and row["status"] == "dismissed":
        return "closed"
    return "open" if state == "done_unconfirmed" else state


def _rows(ledger):
    for row in ledger.list("action") if ledger.path.exists() else []:
        state = _row_state(row)
        if state is not None:
            yield {**row, "state": state,
                   "needs_triage": state == "open" and row["fields"].get("desk") is not True}


def _instant(value):
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                return stamp.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return None


def _field_time(fields, field, key):
    value = fields.get(field)
    return _instant(value.get(key)) if isinstance(value, dict) else None


def _landed_rows(rows, since):
    landed = []
    for row in rows:
        if row["state"] != "closed":
            continue
        fields = row["fields"]
        if fields.get("desk") is True:
            stamp = (_field_time(fields, "confirmation", "recorded_at")
                     or _field_time(fields, "parked", "at"))
        else:
            stamp = (_field_time(fields, "confirmation", "at")
                     or _field_time(fields, "loop_cancelled", "at"))
        stamp = stamp or _instant(row["updated_at"])
        if stamp is not None and stamp > since:
            cancelled = row["status"] in ("cancelled", "dismissed") or fields.get("loop_cancelled")
            outcome = "dropped" if cancelled and not _confirmed(fields) else "done"
            landed.append((stamp, {**row, "landed_at": stamp.isoformat(), "outcome": outcome}))
    landed.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in landed]


def _wake(ledger, identity, date, previous):
    return {"create": {
        "action": "create", "title": f"Desk {identity}", "reason": "Dated desk commitment",
        "note": f"Load personal-assistant references/desk.md and check pa:{identity} on the desk.",
        "trigger": {"kind": "at", "at": local_time(date, owner_zone(ledger)).isoformat()},
        "owner_asked": False,
        "revision": uuid4().hex[:12],
    }, "cancel": previous}


def _blockers(row):
    """`pa` writes blocked_by as one ID, `pa_desk` as a list."""
    value = row["fields"].get("blocked_by")
    return [value] if isinstance(value, str) else [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _check_blockers(ledger, identity, blockers):
    """Every blocker must be a tracked row, and none may wait on this row in turn."""
    rows = {row["action_id"]: _blockers(row) for row in _rows(ledger)}
    waiting, seen = list(blockers), set()
    while waiting:
        blocker = waiting.pop()
        if blocker == identity:
            raise DeskError("blocked_by", "a row cannot wait on itself, directly or through other rows")
        if blocker in blockers and blocker not in rows:
            raise DeskError("blocked_by", f"no tracked row {blocker}")
        if blocker not in seen:
            seen.add(blocker)
            waiting.extend(rows.get(blocker, []))


def _ready_rows(rows, taken, zone):
    """Open desk tasks that nobody was handed and that wait on no unfinished row, first rung first."""
    unfinished = {row["action_id"] for row in rows if row["state"] != "closed"}
    ready = [row for row in rows if row["state"] == "open" and not row["needs_triage"]
             and row["fields"]["loop_kind"] == "task" and row["action_id"] not in taken
             and unfinished.isdisjoint(_blockers(row))]
    return sorted(ready, key=lambda row: (row["fields"].get("rung", 5), local_time(str(row["fields"].get("chase_at") or "9999-12-31"), zone).timestamp()))


def _edit(ledger, operation, data, at, reports=None, answer=None):
    if operation in KINDS:
        fields = _row_changes(data, create=True)
        kind, actor = KINDS[operation]
        fields = {"desk": True, "loop_kind": kind, "next_actor": actor, "opened_at": at,
                  "rung": 5, "tags": [], "history": [], **fields}
        identity = f"pa:desk:{uuid4().hex[:16]}"
        _check_blockers(ledger, identity, fields.get("blocked_by", []))
        return identity, fields, "pending", _wake(ledger, identity, fields["chase_at"], None)

    identity = _text(data, "action_id")
    row = ledger.get("action", identity)
    if not row or row["fields"].get("desk") is not True:
        raise DeskError("action_id", "expected an existing desk row")
    prior = row["fields"]
    if _row_state(row) == "closed":
        raise DeskError("action_id", "row is closed")
    if operation == "deliver":
        proof = data.get("proof")
        if isinstance(proof, dict) and "report" in proof:
            proof = _reported_proof(prior.get("proof_kind"), (reports or {}).get(identity, []), proof["report"], at)
            source = current((reports or {}).get(identity, []))
        else:
            source = None
        proof = _confirmation(ledger.root, prior.get("proof_kind"), proof, at)
        if source:
            proof["reported"] = {key: source.get(key) for key in ("from", "message_id", "at")}
        proof["recorded_at"] = at
        return identity, {"confirmation": proof, "parked": None}, "completed", {"cancel": prior.get("wake")}
    if operation == "wake_receipt":
        if _row_state(row) != "open" or not prior.get("chase_at"):
            raise DeskError("action_id", "only an open dated row can hold a wake")
        request = prior.get("wake_request")
        if not request and prior.get("wake") and _text(data, "wake_id") == prior.get("wake"):
            return identity, {}, None, None  # A repeated receipt for the stored wake changes nothing.
        if not request or data.get("revision") != request:
            raise DeskError("revision", "expected the row's current wake request")
        return identity, {"wake": _text(data, "wake_id"), "wake_request": None}, None, None

    if operation == "update":
        # Answering ok to a field that changes nothing lets the caller tell the owner that a row is closed.
        for field in data:
            if field not in {"action_id", "reason", "state", *ROW_FIELDS}:
                raise DeskError(field, "update does not take this field, so leave it out; to close a row, use deliver with proof, or park with a reason and state dropped")
        # A copied "open" is true of an open row, and a new date opens a parked one.
        if "state" in data and not (data["state"] == "open" and (_row_state(row) == "open" or "next_at" in data)):
            if data["state"] not in PARK_STATES or not data.keys() <= {"action_id", "state", "reason"}:
                raise DeskError("state", "to change other fields, leave state out; a new next_at opens a parked row. To close a row, use "
                                "deliver with proof, or park with a reason and state optional or dropped")
            operation = "park"
    if operation == "park":
        reason = _text(data, "reason")
        if "state" in data:
            state = _choice(data, "state", PARK_STATES)
            if "next_at" in data:
                raise DeskError("next_at", "choose a park state or a new date")
            fields = {"parked": {"state": state, "reason": reason, "at": at}}
            status = None
            if state == "dropped":
                fields.update(loop_cancelled={"by": "agent", "at": at}, reason=reason)
                status = "cancelled"
            return identity, fields, status, {"cancel": prior.get("wake")}
        fields = {"chase_at": _time(data, "next_at"), "reason": reason}
    else:
        fields = _row_changes(data)
        _check_blockers(ledger, identity, fields.get("blocked_by", []))
        narrowed = [field for field in NARROWING
                    if ROW_FIELDS[field] in fields and fields[ROW_FIELDS[field]] != prior.get(ROW_FIELDS[field])]
        if narrowed:
            reason = _text(data, "reason")
            fields["history"] = [*prior.get("history", []), *(
                {"at": at, "field": field, "from": prior.get(ROW_FIELDS[field]),
                 "to": fields[ROW_FIELDS[field]], "reason": reason} for field in narrowed
            )]

    date = fields.get("chase_at")
    if date and (date != prior.get("chase_at") or _row_state(row) == "parked"):
        fields["parked"] = None
        return identity, fields, None, _wake(ledger, identity, date, prior.get("wake"))
    if date:
        gone = clocks([{**row, "state": "open"}], answer, owner_zone(ledger)).get(identity, {}).get("state") == "none"
        if gone and prior.get("wake"):
            fields["last_wake"] = prior["wake"]  # Nothing left to cancel, but an orphaned wake can be brought back.
        if gone or not prior.get("wake"):
            return identity, fields, None, _wake(ledger, identity, date, None)
    return identity, fields, None, None


def _output_dir(root, config):
    directory = config.get("output_dir", "exports/desk")
    try:
        path = root / directory
        path = path.resolve()
        path.relative_to(root)
        legacy._ensure_directory(root, path, label="desk output directory")
        return path
    except (OSError, RuntimeError, TypeError, ValueError):
        raise DeskError("output_dir", "expected a writable directory under the profile") from None


NO_CLOCK = ("{count} of these rows have no live clock, so nothing will ring for them. For each row whose clock says none: do what is already due, but if its turn "
            "already ran, check first what that did; check a report that says done too. If the row stays open and why says that its wake was never confirmed, look in pulse list first (this chat's wakes only): an active wake titled Desk and the row's id, due at the row's date, only has to be recorded with wake_receipt and the row's wake_request as revision. In every other case update it with only its next_at (a new date if that one has passed), then create the wake it returns. If pulse refuses, tell the owner once.")
STILL_STOPPED = ("No new reminder was set; clock says why. If the old one was cancelled and the owner wants it back, park the row and update it with "
                 "the date. If it is paused, or waits for a yes, that is what has to change.")
SHOWN_CLOCKS = {"none": "NO LIVE CLOCK", "stopped": "CLOCK STOPPED"}


def _ask(ledger, *more):
    """Ask HeartBeat about every open row's wake, before the desk lock is taken: its database can be busy for a while."""
    return ask([*more, *(row["fields"].get("wake") for row in _rows(ledger) if row["state"] == "open")])


def _with_clocks(ledger, rows, answer):
    """Rows for the caller, each with what HeartBeat says about its wake now."""
    known = clocks(rows, answer, owner_zone(ledger))
    return [{**row, **({"clock": known[row["action_id"]]} if row["action_id"] in known else {})} for row in rows]


def _listed(ledger, rows):
    rows = _with_clocks(ledger, list(rows), _ask(ledger))
    count = sum(row.get("clock", {}).get("state") == "none" for row in rows)
    return {"ok": True, "rows": rows, **({"next_step": NO_CLOCK.format(count=count)} if count else {})}


def _line(row):
    fields = row["fields"]
    cells = (row["action_id"], fields.get("title") or fields.get("deliverable") or fields.get("summary"),
             fields.get("counterparty"), fields.get("chase_at"), fields.get("done_when"))
    line = " · ".join(" ".join(str(cell).split()) if cell else "—" for cell in cells)
    clock = row.get("clock") or {}
    if clock.get("state") in SHOWN_CLOCKS:
        line += f" · {SHOWN_CLOCKS[clock['state']]}: {' '.join(str(clock.get('why')).split())}"
    return line + "\n"


def _quote(report):
    """A report is someone else's words, so it is shown as a dated quote."""
    def flat(value):
        return " ".join(str(value or "").split()).replace('"', "'")

    proof = f" · proof: {flat(report['proof'])}" if report.get("proof") else ""
    return (f"  > {str(report.get('at'))[:16].replace('T', ' ')} UTC, {flat(report.get('from')) or 'unknown'} "
            f"reported {report.get('kind')}: \"{flat(report.get('text'))}\"{proof}\n")


def _open_markdown(rows, reports, written):
    reports = reports or {}
    groups = defaultdict(list)
    unplaced = 0
    for row in rows:
        if row["state"] != "open":
            continue
        rung = row["fields"].get("rung", 5)
        if current(reports.get(row["action_id"], [])).get("kind") == "done":
            groups["Reported done, check it"].append(row)
        elif row["needs_triage"]:
            groups["needs_triage"].append(row)
        elif _valid_rung(rung):
            groups[rung].append(row)
        else:
            unplaced += 1
    result = bytearray(f"# Desk\nWritten {written:%Y-%m-%d %H:%M %z}.".encode())
    states = [row["clock"]["state"] for row in rows if "clock" in row]
    if unanswered := states.count("unchecked"):
        result.extend(f" HeartBeat gave no answer about {unanswered} reminder(s), so nobody knows whether they will ring.".encode())
    elif states:  # The page isn't written again when a reminder is lost.
        result.extend(b" Reminders were checked then; pa_desk list checks them now.")
    result.extend(b"\n")
    remaining = unplaced + sum(map(len, groups.values()))
    note_suffix = "" if unplaced else " at the 40 KB cap"
    for group in ("Reported done, check it", *range(6), "needs_triage"):
        heading = f"\n## {'Rung ' + str(group) if isinstance(group, int) else group}\n"
        for row in groups[group]:
            entry = (heading + _line(row) + (_quote(report) if (report := current(reports.get(row["action_id"], []))) else "")).encode()
            note = f"\n{remaining} row(s) left out{note_suffix}.\n".encode()
            if len(result) + len(entry) + (len(note) if remaining > 1 else 0) > CAP:
                return bytes(result + note)
            result.extend(entry)
            heading = ""
            remaining -= 1
    if remaining:
        result.extend(f"\n{remaining} row(s) left out.\n".encode())
    return bytes(result)


def _atomic_write(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _archive_path(output, stamp):
    return output / f"DESK-archive-{stamp[:7]}.md"


def _render(root, output, rows, reports=None):
    archives = defaultdict(list)
    for row in rows:
        if row["state"] == "closed" and row["fields"].get("desk") is True:
            fields = row["fields"]
            stamp = ((fields.get("parked") or {}).get("at")
                     or (fields.get("confirmation") or {}).get("recorded_at") or row["updated_at"])
            archives[_archive_path(output, stamp)].append(row)
    for path, closed in archives.items():
        legacy._validate_existing_path(root, path, label="desk output directory")
        prior = path.read_text(encoding="utf-8") if path.exists() else "# Desk archive\n"
        known = {line.partition(" · ")[0] for line in prior.splitlines()}
        added = [_line(row) for row in closed if row["action_id"] not in known]
        if added:
            _atomic_write(path, (prior + "".join(added)).encode())
    _atomic_write(output / "DESK.md", _open_markdown(rows, reports, local_time(now(), owner_zone(Ledger(root, read_only=True)))))


def _shown_reports(root, config):
    return load_reports(root) if reports_mode(config) == "on" else {}


def render_locked(root, config):
    ledger = Ledger(root, read_only=True)
    legacy._ensure_directory(ledger.root, ledger.path.parent)
    lock = ledger.path.with_name(".pa-desk.lock")
    legacy._validate_existing_path(ledger.root, lock)
    answer = _ask(ledger)
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        _render(ledger.root, _output_dir(ledger.root, config), _with_clocks(ledger, list(_rows(ledger)), answer),
                _shown_reports(ledger.root, config))


def dispatch(profile_root, args, *, config=None):
    """Apply one desk operation; return pulse calls for the caller to execute."""
    try:
        if not isinstance(args, dict):
            raise DeskError("operation", "expected an operation")
        op = args.get("operation")
        if op not in SCHEMA["parameters"]["properties"]["operation"]["enum"]:
            raise DeskError("operation", "unknown desk operation")
        data = args.get("data", {})
        if not isinstance(data, dict):
            raise DeskError("data", "expected an object")
        ledger = Ledger(profile_root, read_only=op == "list")
        if op == "list":
            reports = _shown_reports(ledger.root, config)

            def reported(rows):
                return [{**row, **({"reports": reports[row["action_id"]]} if reports.get(row["action_id"]) else {})}
                        for row in rows]

            state = _choice({"state": data.get("state", "open")}, "state", LIST_STATES)
            if "since" in data:
                if state != "closed":
                    raise DeskError("since", "requires state closed")
                since = _instant(data["since"])
                if since is None:
                    raise DeskError("since", "expected an ISO timestamp with a UTC offset")
                return {"ok": True, "rows": reported(_landed_rows(_rows(ledger), since))}
            if state == "ready":
                taken = handed_out(ledger.root) if reports_mode(config) != "off" else set()
                return _listed(ledger, _ready_rows(list(_rows(ledger)), taken, owner_zone(ledger)))
            return _listed(ledger, reported(row for row in _rows(ledger) if state in ("all", row["state"])))
        output = _output_dir(ledger.root, config or {})
        lock = ledger.path.with_name(".pa-desk.lock")
        legacy._validate_existing_path(ledger.root, lock)
        answer = _ask(ledger, data.get("wake_id"))
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "rb+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            at = now()
            reports = _shown_reports(ledger.root, config)
            identity, fields, status, wake = _edit(ledger, op, data, at, reports, answer)
            legacy._validate_existing_path(ledger.root, output / "DESK.md", label="desk output directory")
            if status in {"completed", "cancelled"}:
                legacy._validate_existing_path(ledger.root, _archive_path(output, at), label="desk output directory")
            if wake is not None and "cancel" in wake:
                if wake["cancel"] is not None:
                    fields["last_wake"] = wake["cancel"]
                fields["wake"] = None
                fields["wake_request"] = wake.get("create", {}).get("revision")
            before = ledger.get("action", identity)
            unarmed = op in ("update", "park") and "next_at" in data and wake is None
            zone = owner_zone(ledger) if unarmed else None  # Read before the write: an error after it would hide that it happened.
            row = ledger.put("action", identity, loop_fields(fields), action_type="commitment", status=status)
            # An update that changes nothing but the wake is a repair, so a report that came in still waits for its check.
            words = lambda item: {key: value for key, value in item["fields"].items() if key not in ("wake", "wake_request", "last_wake")}
            answers = op == "park" or op == "update" and (_row_state(before) != "open" or words(before) != words(row))
            result = {"ok": True, **row, **({"wake": wake} if wake is not None else {})}
            if unarmed:  # No new reminder is handed out, so say what the old one does.
                clock = clocks([{**row, "state": _row_state(row)}], answer, zone).get(identity)
                result.update({"clock": clock} if clock else {})
                if clock and clock["state"] == "stopped":
                    result["next_step"] = STILL_STOPPED
            try:
                if answers:  # Also while reports are hidden, or an old one would return with the setting.
                    mark_handled(ledger.root, [identity])
            except Exception:  # A damaged reports file must not keep the page from being written.
                result["report_error"] = "could not mark earlier reports as answered"
            try:
                if answers:
                    reports = _shown_reports(ledger.root, config)
                _render(ledger.root, output, _with_clocks(ledger, list(_rows(ledger)), answer), reports)
            except Exception:
                result["render_error"] = "could not render the profile desk"
        return result
    except DeskError as exc:
        return error(exc.field, str(exc))
    except (OSError, RuntimeError, ValueError):
        return error("desk", "could not read or write the profile desk")
