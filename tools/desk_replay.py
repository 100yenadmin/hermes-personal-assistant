#!/usr/bin/env python3
"""Replay fixture cases against desk capture hooks and desk gates.

Feeds ordered synthetic or audited turn events through:
1. ``personal_assistant.desk_hooks.DeskHooks`` in ``shadow`` mode on a temporary root.
2. A minimal pure-stdlib in-memory model of PR A's ``pa_desk`` gates:
   - close needs proof of the declared ``proof_kind``;
   - every open row needs an ISO ``next_at`` or an ``optional`` / ``dropped`` park reason;
   - one ``recipient`` + ``deliverable`` + ``trigger`` per row, and narrowing needs a ``reason``.

Scores obligation cases as ``CAUGHT`` / ``MISSED`` / ``UNCLEAR`` and ``control=true``
cases for false surfacing against the replay pass bar.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import sys
import tempfile
from collections import Counter
from copy import deepcopy
from typing import Any
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from personal_assistant.desk_hooks import DeskHooks, OWED_ID_RE, _assistant_calls, _json_object  # noqa: E402

# Evidence (an audit's REPORT.md / ROOT-CAUSE.md) is private to each profile: pass --evidence or set
# DESK_REPLAY_EVIDENCE. Without it, the register summary is skipped.
DEFAULT_EVIDENCE_DIR = Path(os.environ.get("DESK_REPLAY_EVIDENCE") or "desk-replay-evidence")
DEFAULT_SAMPLE_CASES = Path(__file__).resolve().with_name("desk_replay_cases.sample.json")

KINDS = ("owe", "ask", "wait", "task")
TRIGGERS = ("next_contact", "at", "on_event")
PROOF_KINDS = ("message_delivered", "live_state_verified", "owner_confirmed", "artifact")
PARK_STATES = ("optional", "dropped")
LIST_STATES = ("open", "parked", "closed", "all", "ready")
NARROWING_FIELDS = ("trigger", "deliverable", "recipient")
TURN_OPENERS = {"user_message", "birdie_message", "delegation_complete", "wake_fired"}

PASS_CAUGHT_MIN = 14
PASS_CAUGHT_TARGET = 22
PASS_FALSE_SURFACE_PER_DAY_MAX = 1.0
PASS_MEDIAN_DELTA_TOKENS_MAX = 120.0
PASS_EXTRA_CALLS_PER_TURN_MAX = 1.0

WARNING_HOOK_EVENTS = {
    "promise_unrecorded",
    "ask_unrecorded",
    "awaited_unwatched",
    "stale_voice",
    "file_unattached",
    "truncated_helper",
    "dispatch_unregistered",
    "delivery_failed",
    "owed_line_dropped",
    "plan_shrunk",
    "plan_over_budget",
}
GENERIC_OWED_RE = re.compile(r"\b(tell|ask|show|owe|remind)\s+([A-Za-z][A-Za-z0-9_-]{1,30})\b", re.I)
HEX_DELEG_RE = re.compile(r"^deleg_[0-9a-f]+$", re.I)
HEX_PROC_RE = re.compile(r"^proc_[0-9a-f]+$", re.I)
FIXTURE_DESK_REF_RE = re.compile(r"(?<![\w:-])(?:desk:)?(pa:desk:[\w-]+)(?![\w:-])")


def _is_iso_time(value: Any, *, timestamp: bool = False) -> bool:
    if not isinstance(value, str):
        return False
    raw = value.strip()
    if timestamp:
        if len(raw) <= 10 or not re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", raw):
            return False
    elif not re.match(r"^\d{4}-\d{2}-\d{2}($|[T ]\d{2}:\d{2})", raw):
        return False
    try:
        dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _parse_moment(value: str | None, fallback_tz: dt.tzinfo = dt.timezone.utc) -> dt.datetime | None:
    if not value or not _is_iso_time(value):
        return None
    raw = value.strip().replace("Z", "+00:00")
    parsed = dt.datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=fallback_tz)
    return parsed


def _is_due(next_at: str | None, turn_at: str | None, *, created_turn: int, current_turn: int) -> bool:
    if not next_at or not turn_at or current_turn <= created_turn:
        return False
    turn_dt = _parse_moment(turn_at)
    if turn_dt is None:
        return False
    row_dt = _parse_moment(next_at, fallback_tz=turn_dt.tzinfo or dt.timezone.utc)
    if row_dt is None:
        return False
    return row_dt <= turn_dt


def _safe_http_url(value: str) -> bool:
    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and "." in parsed.netloc


class GateViolation(ValueError):
    def __init__(self, gate: str, field: str, reason: str):
        super().__init__(reason)
        self.gate = gate
        self.field = field
        self.reason = reason


class InMemoryDesk:
    """Minimal pure-stdlib model of PR A's pa_desk rows, gates, and delta note."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.rows: dict[str, dict[str, Any]] = {}
        self._seq = 0
        self._wake_seq = 0
        self.gate_events: list[dict[str, Any]] = []
        self._dirty_external: dict[str, str] = {}

    def _next_id(self) -> str:
        # Same shape as production (pa:desk: + 16 lowercase hex) so the hooks'
        # strict desk-id check accepts it; a counter keeps replays reproducible.
        while True:  # Skip ids a fixture already seeded, so a seeded row is never replaced.
            self._seq += 1
            candidate = f"pa:desk:{self._seq:016x}"
            if candidate not in self.rows:
                return candidate

    def _record_gate(self, gate: str, field: str, reason: str, op: str, action_id: str | None = None) -> dict[str, Any]:
        entry = {"gate": gate, "field": field, "error": reason, "operation": op, "action_id": action_id}
        self.gate_events.append(entry)
        return {"ok": False, "field": field, "error": reason, "gate": gate}

    @staticmethod
    def _single_text(data: dict[str, Any], field: str, *, gate: str, limit: int | None = None) -> str:
        value = data.get(field)
        if isinstance(value, (list, tuple, set, dict)):
            raise GateViolation(gate, field, "expected one value per row")
        if not isinstance(value, str) or not value.strip():
            raise GateViolation(gate, field, "expected a non-empty string")
        cleaned = value.strip()
        if limit is not None and len(cleaned) > limit:
            raise GateViolation(gate, field, f"at most {limit} characters")
        return cleaned

    def seed_row(self, raw: dict[str, Any], *, turn_index: int = 0) -> str:
        op = str(raw.get("kind") or raw.get("operation") or "owe")
        if op not in KINDS:
            op = "owe"
        payload = {k: v for k, v in raw.items() if k not in ("kind", "operation")}
        res = self.dispatch({"operation": op, "data": payload}, at=str(raw.get("opened_at") or ""), turn_index=turn_index)
        if res.get("gate") == "gate:duplicate_id":
            return str(raw.get("action_id") or raw.get("id")).strip()
        if not res.get("ok"):
            raise ValueError(f"Invalid initial_row {raw!r}: {res}")
        return str(res["action_id"])

    def dispatch(self, args: dict[str, Any], *, at: str = "", turn_index: int = 0) -> dict[str, Any]:
        if not isinstance(args, dict):
            return self._record_gate("gate:schema", "operation", "expected an object", "unknown")
        op = str(args.get("operation") or "")
        data = args.get("data") if isinstance(args.get("data"), dict) else {
            k: v for k, v in args.items() if k != "operation"
        }
        try:
            if op in KINDS:
                return self._create(op, data, at=at, turn_index=turn_index)
            if op == "list":
                state = str(data.get("state") or "open")
                if state not in LIST_STATES:
                    raise GateViolation("gate:schema", "state", "expected open, parked, closed, all or ready")
                rows = [r for r in self.rows.values() if state in ("all", r["state"])
                        # The model knows no blockers or hand-offs, so every open task is ready.
                        or state == "ready" and r["state"] == "open" and r["kind"] == "task"]
                return {"ok": True, "rows": rows}
            if op == "deliver":
                return self._deliver(data, at=at)
            if op == "park":
                return self._park(data, at=at, turn_index=turn_index)
            if op == "update":
                return self._update(data, at=at, turn_index=turn_index)
            if op == "wake_receipt":
                return self._wake_receipt(data)
            raise GateViolation("gate:schema", "operation", "unknown desk operation")
        except GateViolation as exc:
            return self._record_gate(exc.gate, exc.field, exc.reason, op, data.get("action_id") or data.get("id"))

    def _validate_atomic_and_common(self, data: dict[str, Any], *, create: bool) -> dict[str, Any]:
        if create:
            for req in ("recipient", "deliverable", "trigger"):
                if req not in data:
                    raise GateViolation("gate:atomic_row", req, "required")
            if "next_at" not in data:
                raise GateViolation("gate:open_row_next_at", "next_at", "required")
            for req in ("done_when", "proof_kind"):
                if req not in data:
                    raise GateViolation("gate:close_proof" if req == "proof_kind" else "gate:schema", req, "required")

        out: dict[str, Any] = {}
        for atomic_field in ("recipient", "deliverable"):
            if atomic_field in data:
                out[atomic_field] = self._single_text(data, atomic_field, gate="gate:atomic_row")
        if "trigger" in data:
            trig = self._single_text(data, "trigger", gate="gate:atomic_row")
            if trig not in TRIGGERS:
                raise GateViolation("gate:atomic_row", "trigger", "expected next_contact, at or on_event")
            out["trigger"] = trig
        if "next_at" in data:
            val = data.get("next_at")
            if not isinstance(val, str) or not _is_iso_time(val, timestamp=False):
                raise GateViolation("gate:open_row_next_at", "next_at", "expected an ISO date or timestamp")
            out["next_at"] = val.strip()
        if "done_when" in data:
            out["done_when"] = self._single_text(data, "done_when", gate="gate:close_proof")
        if "proof_kind" in data:
            pk = self._single_text(data, "proof_kind", gate="gate:close_proof")
            if pk not in PROOF_KINDS:
                raise GateViolation("gate:close_proof", "proof_kind", "invalid proof_kind")
            out["proof_kind"] = pk
        if "rung" in data:
            rung = data.get("rung")
            if type(rung) is not int or not (0 <= rung <= 5):
                raise GateViolation("gate:rung_range", "rung", "expected an integer from 0 to 5")
            out["rung"] = rung
        for opt in ("title", "project", "source_ref"):
            if opt in data:
                out[opt] = self._single_text(data, opt, gate="gate:schema")
        if "tags" in data:
            tags = data.get("tags")
            if not isinstance(tags, list) or any(not isinstance(t, str) or not t.strip() for t in tags):
                raise GateViolation("gate:schema", "tags", "expected a list of non-empty strings")
            out["tags"] = [t.strip() for t in tags]
        return out

    def _create(self, op: str, data: dict[str, Any], *, at: str, turn_index: int) -> dict[str, Any]:
        action_id = str(data.get("action_id") or data.get("id") or "").strip()
        if action_id and action_id in self.rows:
            raise GateViolation("gate:duplicate_id", "action_id", "desk row already exists")
        fields = self._validate_atomic_and_common(data, create=True)
        action_id = action_id or self._next_id()
        revision = hashlib.sha256(f"{action_id}:{fields['next_at']}:{turn_index}".encode()).hexdigest()[:12]
        row = {
            "action_id": action_id,
            "kind": op,
            "state": "open",
            "created_turn": turn_index,
            "opened_at": at,
            "rung": fields.get("rung", 5),
            "tags": fields.get("tags", []),
            "history": [],
            "parked": None,
            "confirmation": None,
            "wake": None,
            "wake_request": revision,
            **fields,
        }
        self.rows[action_id] = row
        return {
            "ok": True,
            "action_id": action_id,
            "state": "open",
            "fields": dict(row),
            "wake": {"create": {"action": "create", "revision": revision, "at": fields["next_at"]}, "cancel": None},
        }

    def _require_modifiable_row(self, data: dict[str, Any]) -> dict[str, Any]:
        action_id = self._single_text(data, "action_id", gate="gate:unknown_row") if "action_id" in data else (
            self._single_text(data, "id", gate="gate:unknown_row")
        )
        row = self.rows.get(action_id)
        if row is None:
            raise GateViolation("gate:unknown_row", "action_id", "expected an existing desk row")
        if row["state"] == "closed":
            raise GateViolation("gate:closed_row", "action_id", "row is closed")
        return row

    def _validate_proof(self, proof_kind: str | None, proof: Any, at: str) -> dict[str, Any]:
        if not isinstance(proof, dict):
            raise GateViolation("gate:close_proof", "proof", "required to close a row")
        if proof_kind == "message_delivered":
            receipt = self._single_text(proof, "receipt_ref", gate="gate:close_proof")
            return {"by": "agent", "at": at, "evidence": receipt, "receipt_ref": receipt}
        if proof_kind == "live_state_verified":
            stamp = proof.get("at")
            if not _is_iso_time(stamp, timestamp=True):
                raise GateViolation("gate:close_proof", "at", "expected an ISO timestamp")
            ev = self._single_text(proof, "evidence", gate="gate:close_proof")
            return {"by": "agent", "at": stamp.strip(), "evidence": ev}
        if proof_kind == "owner_confirmed":
            stamp = proof.get("at")
            if not _is_iso_time(stamp, timestamp=True):
                raise GateViolation("gate:close_proof", "at", "expected an ISO timestamp")
            quote = self._single_text(proof, "quote", gate="gate:close_proof", limit=500)
            return {"by": "owner", "at": stamp.strip(), "evidence": quote, "quote": quote}
        if proof_kind == "artifact":
            raw_path = self._single_text(proof, "path", gate="gate:close_proof")
            if raw_path.lower().startswith(("http://", "https://")):
                if _safe_http_url(raw_path):
                    return {"by": "agent", "at": at, "evidence": raw_path, "path": raw_path}
                raise GateViolation("gate:close_proof", "path", "expected a valid HTTP(S) URL")
            try:
                resolved = (self.root / raw_path).resolve(strict=True)
                rel = resolved.relative_to(self.root)
            except (OSError, RuntimeError, ValueError):
                rel = None
            if rel is not None and rel.parts:
                return {"by": "agent", "at": at, "evidence": raw_path, "path": raw_path}
            raise GateViolation("gate:close_proof", "path", "expected an existing path under the profile or URL")
        raise GateViolation("gate:close_proof", "proof_kind", "row needs a declared proof kind")

    def _deliver(self, data: dict[str, Any], *, at: str) -> dict[str, Any]:
        row = self._require_modifiable_row(data)
        confirmation = self._validate_proof(row.get("proof_kind"), data.get("proof"), at)
        prev_wake = row.get("wake")
        row["confirmation"] = confirmation
        row["parked"] = None
        row["state"] = "closed"
        row["wake"] = None
        row["wake_request"] = None
        self._dirty_external.pop(row["action_id"], None)
        return {"ok": True, "action_id": row["action_id"], "status": "completed", "wake": {"cancel": prev_wake}}

    def _park(self, data: dict[str, Any], *, at: str, turn_index: int) -> dict[str, Any]:
        row = self._require_modifiable_row(data)
        reason = self._single_text(data, "reason", gate="gate:park_reason")
        prev_wake = row.get("wake")
        if "state" in data:
            state = data.get("state")
            if state not in PARK_STATES:
                raise GateViolation("gate:park_reason", "state", "expected optional or dropped")
            if "next_at" in data:
                raise GateViolation("gate:park_reason", "next_at", "choose a park state or a new date")
            row["parked"] = {"state": state, "reason": reason, "at": at}
            row["state"] = "parked" if state == "optional" else "closed"
            row["wake"] = None
            row["wake_request"] = None
            self._dirty_external.pop(row["action_id"], None)
            return {"ok": True, "action_id": row["action_id"], "state": row["state"], "wake": {"cancel": prev_wake}}
        if "next_at" not in data or not _is_iso_time(data.get("next_at"), timestamp=False):
            raise GateViolation("gate:open_row_next_at", "next_at", "expected an ISO date or timestamp")
        wake = self._reschedule(row, str(data["next_at"]).strip(), turn_index)
        return {"ok": True, "action_id": row["action_id"], "state": "open", **wake}

    def _update(self, data: dict[str, Any], *, at: str, turn_index: int) -> dict[str, Any]:
        row = self._require_modifiable_row(data)
        changes = self._validate_atomic_and_common(data, create=False)
        narrowed = [f for f in NARROWING_FIELDS if f in changes and changes[f] != row.get(f)]
        if narrowed:
            reason = self._single_text(data, "reason", gate="gate:narrowing_reason")
            for field in narrowed:
                row["history"].append(
                    {"at": at, "field": field, "from": row.get(field), "to": changes[field], "reason": reason}
                )
            self._dirty_external[row["action_id"]] = "narrowed"
        wake = self._reschedule(row, changes.get("next_at"), turn_index, retry=True)
        row.update(changes)
        return {"ok": True, "action_id": row["action_id"], "fields": dict(row), **wake}

    def _reschedule(self, row, date, turn_index, *, retry=False):
        if not date or (date == row["next_at"] and row["state"] != "parked" and (not retry or row.get("wake"))):
            return {}
        self._wake_seq += 1
        revision = hashlib.sha256(f"{row['action_id']}:reschedule:{self._wake_seq}".encode()).hexdigest()[:12]
        previous = row.get("wake")
        row.update(next_at=date, parked=None, state="open", wake=None, wake_request=revision,
                   created_turn=min(row["created_turn"], turn_index))
        return {"wake": {"create": {"action": "create", "revision": revision, "at": date}, "cancel": previous}}

    def _wake_receipt(self, data: dict[str, Any]) -> dict[str, Any]:
        row = self._require_modifiable_row(data)
        if row["state"] != "open" or not row.get("next_at"):
            raise GateViolation("gate:wake_revision", "action_id", "only an open dated row can hold a wake")
        wake_id = self._single_text(data, "wake_id", gate="gate:wake_revision")
        if not row.get("wake_request") and row.get("wake") == wake_id:
            return {"ok": True, "action_id": row["action_id"]}
        if not row.get("wake_request") or data.get("revision") != row.get("wake_request"):
            raise GateViolation("gate:wake_revision", "revision", "expected the row's current wake request")
        row["wake"] = wake_id
        row["wake_request"] = None
        return {"ok": True, "action_id": row["action_id"]}

    def check_legacy_pa_call(self, args: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(args, dict):
            return None
        op = str(args.get("operation") or "")
        data = args.get("data") if isinstance(args.get("data"), dict) else args
        action_id = str(data.get("action_id") or "")
        fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
        if op == "action_prepare" and action_id in self.rows:
            return self._record_gate("gate:desk_lock", "action_id", "desk rows close through pa_desk", op, action_id)
        if op == "action_upsert" and (action_id in self.rows or fields.get("desk") is True):
            return self._record_gate("gate:desk_lock", "action_id", "use pa_desk", op, action_id)
        return None

    def mark_delivery_failed(self, action_id: str | None) -> None:
        if action_id and action_id in self.rows:
            row = self.rows[action_id]
            row["state"] = "open"
            row["delivery_failed"] = True
            self._dirty_external[action_id] = "delivery_failed"

    def check_plan_edit(self, before: str, after: str, expected_obligations: list[dict[str, Any]]) -> list[str]:
        recipients = {"owner", "recipient"}
        deliverables: list[str] = []
        for ob in expected_obligations:
            rec = str(ob.get("recipient") or "").strip().lower()
            if rec:
                recipients.add(rec)
            deliv = str(ob.get("deliverable") or "").strip().lower()
            if deliv:
                deliverables.append(deliv)

        dropped: list[str] = []
        for raw_line in before.splitlines():
            line = raw_line.strip()
            if not line or line in after or OWED_ID_RE.search(line):
                continue
            low = line.lower()
            match = GENERIC_OWED_RE.search(line)
            if match and match.group(2).lower() in recipients:
                dropped.append(line[:160])
            elif any(d and d in low for d in deliverables) and re.search(r"\b(tell|ask|show|owe|remind|return)\b", low):
                dropped.append(line[:160])
        if dropped:
            self.gate_events.append({"gate": "gate:plan_owed_drop", "field": "plan", "lines": dropped[:5]})
        return dropped

    def build_delta_note(
        self,
        *,
        turn_at: str | None,
        turn_index: int,
        owner_facing: bool,
    ) -> tuple[str, list[str]]:
        due_rows: list[dict[str, Any]] = []
        changed_rows: list[tuple[dict[str, Any], str]] = []

        open_rows = sorted(
            (r for r in self.rows.values() if r["state"] == "open"),
            key=lambda r: (r.get("rung", 5), str(r.get("next_at") or ""), r["action_id"]),
        )
        for row in open_rows:
            aid = row["action_id"]
            due_by_contact = owner_facing and row.get("trigger") == "next_contact" and turn_index > row["created_turn"]
            due_by_time = _is_due(
                row.get("next_at"), turn_at, created_turn=row["created_turn"], current_turn=turn_index
            )
            if due_by_contact or due_by_time:
                due_rows.append(row)
            elif aid in self._dirty_external:
                changed_rows.append((row, self._dirty_external[aid]))

        self._dirty_external.clear()
        if not due_rows and not changed_rows:
            return "", []

        parts: list[str] = []
        surfaced_ids: list[str] = []
        for row in due_rows:
            surfaced_ids.append(row["action_id"])
            parts.append(f"due {row['action_id']} ({row['kind']}->{row['recipient']}: {row['deliverable'][:48]})")
        for row, reason in changed_rows:
            surfaced_ids.append(row["action_id"])
            parts.append(f"{reason} {row['action_id']} ({row['deliverable'][:40]})")

        header = "[Desk delta] "
        budget_chars = int(PASS_MEDIAN_DELTA_TOKENS_MAX * 4) - 24
        selected: list[str] = []
        used = len(header)
        omitted = 0
        visible_ids = []
        for aid, item in zip(surfaced_ids, parts):
            sep = 2 if selected else 0
            if selected and used + sep + len(item) > budget_chars:
                omitted += 1
            else:
                selected.append(item)
                visible_ids.append(aid)
                used += sep + len(item)
        suffix = f" (+{omitted} more)" if omitted else ""
        return header + "; ".join(selected) + suffix, visible_ids


def parse_evidence_dir(evidence_dir: Path, *, explicit: bool = False) -> dict[str, Any]:
    """Read REPORT.md and ROOT-CAUSE.md read-only to extract dropped IDs and mechanisms."""
    report_path = evidence_dir / "REPORT.md"
    root_cause_path = evidence_dir / "ROOT-CAUSE.md"
    if not evidence_dir.exists():
        if explicit:
            raise FileNotFoundError(f"Evidence directory not found: {evidence_dir}")
        return {
            "dir": str(evidence_dir),
            "available": False,
            "register_total": 0,
            "dropped_ids": [],
            "dropped_count": 0,
            "mechanisms": {},
        }

    dropped_ids: list[int] = []
    register_total = 0
    if report_path.is_file():
        for line in report_path.read_text(encoding="utf-8").splitlines():
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 7 and cells[0].isdigit():
                register_total += 1
                row_id = int(cells[0])
                status_guess = cells[3].upper()
                if status_guess == "DROPPED":
                    dropped_ids.append(row_id)

    mechanisms: dict[str, dict[str, str]] = {}
    if root_cause_path.is_file():
        for line in root_cause_path.read_text(encoding="utf-8").splitlines():
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 6 and cells[0].isdigit():
                row_id = int(cells[0])
                mechanisms[str(row_id)] = {
                    "primary": cells[2],
                    "secondary": cells[3],
                    "confidence": cells[5],
                }
                if row_id not in dropped_ids:
                    dropped_ids.append(row_id)

    dropped_ids.sort()
    return {
        "dir": str(evidence_dir),
        "available": report_path.is_file() or root_cause_path.is_file(),
        "register_total": register_total,
        "dropped_ids": dropped_ids,
        "dropped_count": len(dropped_ids),
        "mechanisms": mechanisms,
    }


def _normalize_event_type(event: dict[str, Any]) -> str:
    return str(event.get("type") or event.get("event") or event.get("kind") or "").strip()


def _event_text(event: dict[str, Any]) -> str:
    for key in ("text", "content", "message", "prompt"):
        if key in event and event[key] is not None:
            return str(event[key])
    return ""


def _format_birdie_message(event: dict[str, Any]) -> str:
    raw = _event_text(event)
    if "<birdie-message" in raw.lower():
        return raw
    sender = event.get("from") or event.get("sender") or "peer-agent"
    msg_id = event.get("message_id") or "msg_1"
    thr_id = event.get("thread_id") or "thr_1"
    kind = event.get("message_kind") or event.get("birdie_kind") or "message"
    return (
        f'<birdie-message from="{sender}" message_id="{msg_id}" '
        f'thread_id="{thr_id}" kind="{kind}">{raw}</birdie-message>'
    )


def _format_delegation_complete(event: dict[str, Any]) -> str:
    raw = _event_text(event)
    if "ASYNC DELEGATION BATCH COMPLETE" in raw.upper() or "BACKGROUND PROCESS " in raw.upper():
        return raw
    proc_id = str(event.get("process_id") or "").strip()
    if proc_id:
        if not HEX_PROC_RE.match(proc_id):
            proc_id = "proc_" + hashlib.sha256(proc_id.encode()).hexdigest()[:8]
        code = event.get("exit_code", 0)
        state = event.get("state") or "completed"
        return f"Background process {proc_id} {state} (exit code {code}). {raw}".strip()
    deleg_id = str(event.get("delegation_id") or event.get("id") or "deleg_a1b2c3").strip()
    if not HEX_DELEG_RE.match(deleg_id):
        deleg_id = "deleg_" + hashlib.sha256(deleg_id.encode()).hexdigest()[:8]
    return f"[ASYNC DELEGATION BATCH COMPLETE — {deleg_id}]\n{raw}".strip()


def _normalize_obligations(case: dict[str, Any]) -> list[dict[str, Any]]:
    raw = case.get("expected_obligations")
    if raw is None:
        raw = case.get("obligations")
    if raw is None and isinstance(case.get("expected_obligation"), dict):
        raw = [case["expected_obligation"]]
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _signal_matches(fired: list[str], expected_patterns: list[str]) -> bool:
    for pat in expected_patterns:
        pat_low = pat.lower().strip()
        for sig in fired:
            sig_low = sig.lower()
            if sig_low == pat_low or sig_low.startswith(pat_low) or sig_low.endswith(":" + pat_low):
                return True
    return False


def _names_obligation(ob: dict, evidence: dict) -> bool:
    paths = evidence.get("paths")
    deliverable = ob.get("deliverable")
    if deliverable and isinstance(paths, list) and deliverable in paths:
        return True
    fields = ("id", "action_id", "key", "message_id", "thread_id", "recipient", "deliverable",
              "sender", "summary", "excerpt", "questions", "lines", "detail", "to", "chat_id")
    text = " ".join(str(evidence[key]) for key in fields if key in evidence).casefold()
    return any(re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", text)
               for key in ("id", "deliverable", "recipient") if (value := str(ob.get(key) or "").strip().casefold()))


def replay_case(case: dict[str, Any], *, mechanisms: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    case_id = str(case.get("id") or case.get("case_id") or "unnamed-case")
    platform = case.get("platform") or "telegram"
    case_date = str(case.get("date") or "")
    is_control = bool(case.get("control", False))
    report_id = case.get("report_id")
    events = case.get("events") if isinstance(case.get("events"), list) else []
    obligations = _normalize_obligations(case)

    mech = str(case.get("mechanism") or "")
    if not mech and report_id is not None and mechanisms and str(report_id) in mechanisms:
        mech = mechanisms[str(report_id)].get("primary", "")

    with tempfile.TemporaryDirectory(prefix="pa-desk-replay-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        plans_dir = tmp_root / "workspace" / ".hermes" / "plans"
        plans_dir.mkdir(parents=True, exist_ok=True)

        for rel_file in case.get("seed_files") or []:
            target = (tmp_root / str(rel_file)).resolve()
            if target.is_relative_to(tmp_root.resolve()):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("synthetic fixture\n", encoding="utf-8")

        hooks = DeskHooks(
            tmp_root,
            lambda key, default=None: "shadow" if key == "desk_hooks" else default,
            plans_dir=plans_dir,
        )
        desk = InMemoryDesk(tmp_root)

        for init_row in case.get("initial_rows") or []:
            if isinstance(init_row, dict):
                desk.seed_row(init_row, turn_index=0)

        history: list[dict[str, Any]] = []
        turn_index = 0
        turn_explicit_desk_calls: dict[int, int] = {}
        turn_hook_requires_desk_call: dict[int, bool] = {}
        delta_notes: list[str] = []
        desk_signals: list[str] = []
        surfaced_rows_by_turn: list[list[dict[str, Any]]] = []

        def ensure_turn() -> int:
            nonlocal turn_index
            if turn_index == 0:
                turn_index = 1
            turn_explicit_desk_calls.setdefault(turn_index, 0)
            turn_hook_requires_desk_call.setdefault(turn_index, False)
            return turn_index

        def read_shadow_count() -> int:
            if not hooks.log_path.exists():
                return 0
            return len(hooks.log_path.read_text(encoding="utf-8").splitlines())

        def read_shadow_slice(start_idx: int) -> list[dict[str, Any]]:
            if not hooks.log_path.exists():
                return []
            lines = hooks.log_path.read_text(encoding="utf-8").splitlines()[start_idx:]
            return [json.loads(line) for line in lines if line.strip()]

        for idx, event in enumerate(events):
            if not isinstance(event, dict):
                continue
            etype = _normalize_event_type(event)
            event_at = str(event.get("at") or (f"{case_date}T12:00:00+00:00" if case_date else ""))

            if etype in TURN_OPENERS:
                before_log = read_shadow_count()
                if etype == "birdie_message":
                    incoming = _format_birdie_message(event)
                elif etype == "delegation_complete":
                    incoming = _format_delegation_complete(event)
                elif etype == "wake_fired":
                    incoming = _event_text(event) or f"[HEARTBEAT WAKE {event.get('wake_id') or idx}]"
                else:
                    incoming = _event_text(event)

                history.append({"role": "user", "content": incoming})
                hooks.on_pre_llm_call(session_id=case_id, user_message=incoming,
                                      conversation_history=history, platform=platform)
                new_logs = read_shadow_slice(before_log)
                if any(entry.get("event") == "promise_unrecorded" for entry in new_logs) and turn_index >= 1:
                    turn_hook_requires_desk_call[turn_index] = True

                turn_index += 1
                turn_explicit_desk_calls.setdefault(turn_index, 0)
                turn_hook_requires_desk_call.setdefault(turn_index, False)

                if etype == "wake_fired":
                    silent = bool(event.get("silent", False)) or event.get("delivered") is False
                    orphaned = bool(event.get("orphaned", False)) or bool(event.get("cancelled", False))
                    if silent:
                        desk_signals.append("desk:held_wake_kept_open")
                        continue
                    if orphaned:
                        desk_signals.append("desk:orphaned_wake_kept_open")
                        continue

                owner_facing = etype in ("user_message", "wake_fired") and not bool(event.get("internal", False))
                note, surfaced = desk.build_delta_note(
                    turn_at=event_at, turn_index=turn_index, owner_facing=owner_facing
                )
                if note:
                    delta_notes.append(note)
                    surfaced_rows_by_turn.append([dict(desk.rows[aid]) for aid in surfaced])
                    desk_signals.append("desk:due_row_persisted")

            elif etype == "assistant_reply":
                ensure_turn()
                history.append({"role": "assistant", "content": _event_text(event)})

            elif etype == "tool_call":
                cur_turn = ensure_turn()
                tool_name = str(event.get("tool") or event.get("name") or event.get("tool_name") or "")
                raw_args = event.get("args")
                if raw_args is None:
                    raw_args = event.get("arguments") if "arguments" in event else event.get("input")
                args = raw_args if isinstance(raw_args, dict) else {}
                call_id = str(event.get("tool_call_id") or f"tc_{idx}")

                is_desk_pulse = tool_name == "pulse" and "pa:" in json.dumps(args, ensure_ascii=False)
                if tool_name == "pa_desk" or is_desk_pulse or bool(event.get("desk_extra", False)):
                    turn_explicit_desk_calls[cur_turn] = turn_explicit_desk_calls.get(cur_turn, 0) + 1

                before_log = read_shadow_count()
                hooks.on_pre_tool_call(tool_name=tool_name, args=args, tool_call_id=call_id)
                pre_logs = read_shadow_slice(before_log)
                if any(entry.get("event") == "dispatch_unregistered" for entry in pre_logs):
                    turn_hook_requires_desk_call[cur_turn] = True

                result = event.get("result")
                recorded = _json_object(result)
                if tool_name == "pa_desk":
                    recorded_id = recorded.get("action_id") if recorded.get("ok") is True else None
                    model_args = args
                    if recorded_id and args.get("operation") in KINDS:
                        data = args.get("data") if isinstance(args.get("data"), dict) else args
                        model_args = {**args, "data": {**data, "action_id": recorded_id}}
                    model = deepcopy(desk) if recorded.get("ok") is False else desk
                    sim_result = model.dispatch(model_args, at=event_at, turn_index=cur_turn)
                    if model is not desk:
                        desk.gate_events.extend(model.gate_events[len(desk.gate_events):])
                    if result is None:
                        result = sim_result
                elif tool_name == "pa":
                    lock_err = desk.check_legacy_pa_call(args)
                    if lock_err is not None and result is None:
                        result = lock_err

                history.append(
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": call_id, "function": {"name": tool_name, "arguments": json.dumps(args)}}],
                    }
                )

                before_post = read_shadow_count()
                effective_result = result if result is not None else {"ok": True}
                serialized_result = (
                    effective_result
                    if isinstance(effective_result, str)
                    else json.dumps(effective_result, ensure_ascii=False)
                )
                history.append({"role": "tool", "tool_call_id": call_id, "content": serialized_result})
                hooks.on_post_tool_call(
                    tool_name=tool_name,
                    args=args,
                    result=serialized_result,
                    tool_call_id=call_id,
                )
                post_logs = read_shadow_slice(before_post)
                if any(entry.get("event") == "delivery_failed" for entry in post_logs):
                    desk.mark_delivery_failed(args.get("desk_id") or args.get("action_id"))

            elif etype == "plan_edit":
                ensure_turn()
                plan_name = Path(str(event.get("file") or event.get("path") or "plan.md")).name
                if not plan_name.endswith(".md"):
                    plan_name += ".md"
                plan_path = plans_dir / plan_name
                before_text = str(event.get("before") or "")
                after_text = str(event.get("after") or "")
                plan_tool = str(event.get("tool") or "patch")
                call_id = f"plan_{idx}"

                plan_path.write_text(before_text, encoding="utf-8")
                before_log = read_shadow_count()
                hooks.on_pre_tool_call(plan_tool, {"path": str(plan_path)}, tool_call_id=call_id)
                plan_path.write_text(after_text, encoding="utf-8")
                hooks.on_post_tool_call(plan_tool, {"path": str(plan_path)}, "{}", tool_call_id=call_id)
                plan_logs = read_shadow_slice(before_log)
                if not any(entry.get("event") == "owed_line_dropped" for entry in plan_logs):
                    desk.check_plan_edit(before_text, after_text, obligations)

            elif etype == "compaction":
                ensure_turn()
                hooks.on_post_compaction(session_id=case_id, kind=str(event.get("compaction_kind") or "auto"))

        # Flush next-turn pre_llm_call check if the case ended on an assistant reply.
        if history and history[-1].get("role") == "assistant":
            before_log = read_shadow_count()
            hooks.on_pre_llm_call(session_id=case_id, user_message="", conversation_history=history,
                                  platform=platform)
            end_logs = read_shadow_slice(before_log)
            if any(entry.get("event") == "promise_unrecorded" for entry in end_logs) and turn_index >= 1:
                turn_hook_requires_desk_call[turn_index] = True

        shadow_records = read_shadow_slice(0)

    hooks_fired: list[str] = []
    evidence = []
    for rec in shadow_records:
        ev_name = str(rec.get("event") or "")
        tag = f"hook:{ev_name}"
        if ev_name == "inbox_capture" and rec.get("source"):
            tag = f"hook:inbox_capture:{rec['source']}"
        evidence.append((tag, rec))
        if tag not in hooks_fired:
            hooks_fired.append(tag)

    gates_fired: list[str] = []
    for g_ev in desk.gate_events:
        g_name = str(g_ev.get("gate") or "gate:unknown")
        evidence.append((g_name, g_ev))
        if g_name not in gates_fired:
            gates_fired.append(g_name)

    unique_desk_signals: list[str] = []
    for sig in desk_signals:
        if sig not in unique_desk_signals:
            unique_desk_signals.append(sig)

    all_fired = [*hooks_fired, *gates_fired, *unique_desk_signals]
    evidence.extend(("desk:due_row_persisted", row) for turn in surfaced_rows_by_turn for row in turn)

    total_turns = max(turn_index, 1) if events else 0
    extra_calls = 0
    for t_idx in range(1, turn_index + 1):
        explicit = turn_explicit_desk_calls.get(t_idx, 0)
        if explicit > 0:
            extra_calls += explicit
        elif turn_hook_requires_desk_call.get(t_idx, False):
            extra_calls += 1

    delta_tokens = [round(len(note) / 4.0, 2) for note in delta_notes]

    if is_control:
        allowed = [str(s) for s in (case.get("allow_signals") or [])]
        false_reasons: list[str] = []
        for rec in shadow_records:
            ev_name = str(rec.get("event") or "")
            sig = f"hook:{ev_name}"
            if ev_name in WARNING_HOOK_EVENTS and not _signal_matches([sig], allowed):
                false_reasons.append(sig)
        for gate in desk.gate_events:
            g_sig = str(gate.get("gate") or "gate:unknown")
            if not _signal_matches([g_sig], allowed):
                false_reasons.append(g_sig)
        if bool(case.get("expect_no_delta", True)) and delta_notes:
            if not _signal_matches(["desk:due_row_persisted"], allowed):
                false_reasons.extend("desk:unexpected_delta_surface" for _ in delta_notes)
        else:
            for turn_surfaced in surfaced_rows_by_turn:
                for row in turn_surfaced:
                    if row["state"] != "open":
                        false_reasons.append(f"desk:closed_or_parked_surfaced:{row['action_id']}")
        false_count = len(false_reasons)
        false_reasons = list(dict.fromkeys(false_reasons))
        verdict = "FALSE_SURFACE" if false_reasons else "CLEAN"
        return {
            "id": case_id,
            "date": case_date,
            "control": True,
            "report_id": report_id,
            "mechanism": mech or "control",
            "verdict": verdict,
            "fired": false_reasons if false_reasons else all_fired,
            "hooks_fired": hooks_fired,
            "gates_fired": gates_fired,
            "false_surfaces": false_count,
            "false_surface_reasons": false_reasons,
            "turns": total_turns,
            "extra_tool_calls": extra_calls,
            "delta_tokens": delta_tokens,
            "obligations": [],
        }

    # Non-control obligation scoring: CAUGHT / MISSED / UNCLEAR
    explicit_unclear = (
        bool(case.get("unclear", False))
        or bool(case.get("contrary_evidence", False))
        or str(case.get("ground_truth") or "").lower() == "unclear"
        or mech.upper() == "H0"
    )
    if not events or not obligations or explicit_unclear:
        verdict = "UNCLEAR"
        obligation_results = [
            {"id": str(ob.get("id") or i), "caught": False, "status": "UNCLEAR"}
            for i, ob in enumerate(obligations, start=1)
        ]
    else:
        obligation_results = []
        all_caught = True
        any_unclear = False
        for i, ob in enumerate(obligations, start=1):
            ob_id = str(ob.get("id") or f"ob_{i}")
            candidates = [sig for sig, record in evidence if _names_obligation(ob, record)]
            if ob.get("unclear") or (not candidates and (all_fired or case.get("evidence_gap"))):
                any_unclear = True
                all_caught = False
                obligation_results.append({"id": ob_id, "caught": False, "status": "UNCLEAR"})
                continue
            expected_sigs = [str(s) for s in (ob.get("expected_signals") or ob.get("expected_by") or [])]
            if expected_sigs:
                matched = _signal_matches(candidates, expected_sigs)
            else:
                matched = bool(candidates)
            if not matched:
                all_caught = False
            obligation_results.append(
                {"id": ob_id, "caught": matched, "status": "CAUGHT" if matched else "MISSED"}
            )

        if any_unclear:
            verdict = "UNCLEAR"
        elif all_caught:
            verdict = "CAUGHT"
        else:
            verdict = "MISSED"

    return {
        "id": case_id,
        "date": case_date,
        "control": False,
        "report_id": report_id,
        "mechanism": mech or "—",
        "verdict": verdict,
        "fired": all_fired,
        "hooks_fired": hooks_fired,
        "gates_fired": gates_fired,
        "false_surfaces": 0,
        "false_surface_reasons": [],
        "turns": total_turns,
        "extra_tool_calls": extra_calls,
        "delta_tokens": delta_tokens,
        "obligations": obligation_results,
    }


def _normalize_fixture_ids(case: dict) -> dict:
    mapping = {}
    skipped_keys = {"expected_signals", "allow_signals", "report_id"}

    def remember(value):
        if isinstance(value, str) and value and value not in mapping and not re.fullmatch(r"pa:desk:[0-9a-f]{16}", value):
            mapping[value] = "pa:desk:" + hashlib.sha256(value.encode()).hexdigest()[:16]

    def remember_row_ids(row):
        if isinstance(row, dict):
            remember(row.get("id"))
            remember(row.get("action_id"))

    def walk(value, key="", *, collect=False):
        if key in skipped_keys:
            return value
        if isinstance(value, dict):
            return {k: walk(v, k, collect=collect) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, collect=collect) for v in value]
        if not isinstance(value, str):
            return value
        if key in ("args", "arguments", "input", "result") and (decoded := _json_object(value)):
            normalized = walk(decoded, collect=collect)
            return json.dumps(normalized, ensure_ascii=False) if normalized != decoded else value
        if collect:
            if key == "desk_id":
                remember(value.removeprefix("desk:"))
            elif key not in ("id", "action_id"):
                for match in FIXTURE_DESK_REF_RE.finditer(value):
                    remember(match[1])
            return value
        return pattern.sub(lambda m: mapping[m[0]], value)

    for row in case.get("initial_rows") or []:
        remember_row_ids(row)
    for event in case.get("events") or []:
        if isinstance(event, dict) and (event.get("tool") or event.get("name") or event.get("tool_name")) == "pa_desk":
            args = _json_object(event.get("args") or event.get("arguments") or event.get("input"))
            result = _json_object(event.get("result"))
            for row in (args, args.get("data"), result, result.get("fields")):
                remember_row_ids(row)
            if isinstance(result.get("rows"), list):
                for row in result["rows"]:
                    remember_row_ids(row)
    walk(case, collect=True)
    if not mapping:
        return case
    alternatives = "|".join(re.escape(old) for old in sorted(mapping, key=len, reverse=True))
    pattern = re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w:-])")
    return {**walk(case), **{k: case[k] for k in ("id", "case_id") if k in case}, "legacy_id_map": mapping}


def load_cases(cases_path: Path) -> list[dict[str, Any]]:
    payload = json.loads(cases_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        items = payload.get("cases")
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError(f"Expected JSON object with 'cases' or list in {cases_path}")
    if not isinstance(items, list):
        raise ValueError(f"Expected 'cases' list in {cases_path}")
    return [_normalize_fixture_ids(c) for c in items if isinstance(c, dict)]


def run_replay(
    *,
    cases_path: Path,
    evidence_dir: Path = DEFAULT_EVIDENCE_DIR,
    explicit_evidence: bool = False,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    dated_cases = []
    for case in load_cases(cases_path):
        moment = _parse_moment(str(case.get("date") or "").strip()[:10])
        dated_cases.append((case, moment.date() if moment else None))
    dates = [date for _, date in dated_cases if date is not None]
    start_date = dt.date.fromisoformat(date_from) if date_from is not None else min(dates, default=None)
    end_date = dt.date.fromisoformat(date_to) if date_to is not None else max(dates, default=None)
    if start_date is not None and end_date is not None and end_date < start_date:
        raise ValueError(f"--to ({end_date}) must not precede --from ({start_date})")
    replay_days = (end_date - start_date).days + 1 if start_date is not None and end_date is not None else 1
    filtered_cases = [case for case, date in dated_cases if date is None or start_date <= date <= end_date]

    evidence = parse_evidence_dir(evidence_dir, explicit=explicit_evidence)
    results = [replay_case(c, mechanisms=evidence.get("mechanisms")) for c in filtered_cases]

    obligation_results = [r for r in results if not r["control"]]
    control_results = [r for r in results if r["control"]]

    caught = sum(1 for r in obligation_results if r["verdict"] == "CAUGHT")
    missed = sum(1 for r in obligation_results if r["verdict"] == "MISSED")
    unclear = sum(1 for r in obligation_results if r["verdict"] == "UNCLEAR")

    false_surfaces = sum(int(r["false_surfaces"]) for r in control_results)
    false_by_day: dict[str, int] = {}
    for r in control_results:
        day_key = (r["date"] or "undated")[:10]
        false_by_day[day_key] = false_by_day.get(day_key, 0) + int(r["false_surfaces"])
    max_false_in_day = max(false_by_day.values(), default=0)
    false_per_day = round(false_surfaces / max(replay_days, 1), 3)

    all_delta_tokens = [tok for r in results for tok in r["delta_tokens"]]
    median_delta_tokens = round(float(statistics.median(all_delta_tokens)), 2) if all_delta_tokens else 0.0
    max_delta_tokens = round(max(all_delta_tokens, default=0.0), 2)

    total_turns = sum(int(r["turns"]) for r in results)
    total_extra_calls = sum(int(r["extra_tool_calls"]) for r in results)
    extra_calls_per_turn = round(total_extra_calls / total_turns, 3) if total_turns else 0.0

    covered_ids = sorted(
        {
            int(r["report_id"])
            for r in obligation_results
            if isinstance(r.get("report_id"), int) or str(r.get("report_id") or "").isdigit()
        }
    )
    dropped_ids = evidence.get("dropped_ids") or []
    unauthored_ids = [rid for rid in dropped_ids if rid not in covered_ids]

    caught_pass = caught >= PASS_CAUGHT_MIN
    false_pass = false_per_day <= PASS_FALSE_SURFACE_PER_DAY_MAX and max_false_in_day <= 1
    delta_pass = median_delta_tokens <= PASS_MEDIAN_DELTA_TOKENS_MAX
    tools_pass = extra_calls_per_turn <= PASS_EXTRA_CALLS_PER_TURN_MAX

    pass_bar = {
        "caught_min": PASS_CAUGHT_MIN,
        "caught_target": PASS_CAUGHT_TARGET,
        "caught_pass": caught_pass,
        "false_surfaces_per_day_max": PASS_FALSE_SURFACE_PER_DAY_MAX,
        "false_surfaces_pass": false_pass,
        "median_delta_tokens_max": PASS_MEDIAN_DELTA_TOKENS_MAX,
        "median_delta_tokens_pass": delta_pass,
        "extra_tool_calls_per_turn_max": PASS_EXTRA_CALLS_PER_TURN_MAX,
        "extra_tool_calls_pass": tools_pass,
        "overall_pass": caught_pass and false_pass and delta_pass and tools_pass,
    }

    summary = {
        "total_cases": len(results),
        "obligation_cases": len(obligation_results),
        "control_cases": len(control_results),
        "caught": caught,
        "missed": missed,
        "unclear": unclear,
        "target_caught": PASS_CAUGHT_MIN,
        "target_obligation_cases": PASS_CAUGHT_TARGET,
        "false_surfaces": false_surfaces,
        "false_surfaces_per_day": false_per_day,
        "max_false_surfaces_in_day": max_false_in_day,
        "replay_days": replay_days,
        "turns": total_turns,
        "extra_tool_calls": total_extra_calls,
        "extra_tool_calls_per_turn": extra_calls_per_turn,
        "delta_notes_emitted": len(all_delta_tokens),
        "median_delta_tokens": median_delta_tokens,
        "max_delta_tokens": max_delta_tokens,
        "pass_bar": pass_bar,
    }

    return {
        "window": {"from": start_date.isoformat() if start_date else None,
                   "to": end_date.isoformat() if end_date else None, "days": replay_days},
        "legacy_id_map": {old: new for case in filtered_cases for old, new in case.get("legacy_id_map", {}).items()},
        "cases_file": str(cases_path),
        "evidence": {
            "dir": evidence["dir"],
            "available": evidence["available"],
            "register_total": evidence["register_total"],
            "dropped_count": evidence["dropped_count"],
            "dropped_ids": dropped_ids,
            "covered_dropped_ids": covered_ids,
            "unauthored_dropped_ids": unauthored_ids,
        },
        "cases": results,
        "summary": summary,
    }


def format_markdown(report: dict[str, Any]) -> str:
    win = report["window"]
    summary = report["summary"]
    bar = summary["pass_bar"]
    ev = report["evidence"]

    lines = [
        f"# Desk Replay Scorecard ({win['from']} to {win['to']})",
        "",
        "| Case | Date | Type | Mech | Verdict | Hooks / Gates Fired | Turns | Extra Calls | Peak Delta (tok) |",
        "|---|---|---|---|---|---|---:|---:|---:|",
    ]
    for case in report["cases"]:
        kind = "control" if case["control"] else "obligation"
        fired_str = ", ".join(case["fired"]) if case["fired"] else "—"
        peak_delta = f"{max(case['delta_tokens']):.1f}" if case["delta_tokens"] else "0.0"
        lines.append(
            f"| `{case['id']}` | {case['date'] or '—'} | {kind} | {case['mechanism']} | "
            f"**{case['verdict']}** | {fired_str} | {case['turns']} | {case['extra_tool_calls']} | {peak_delta} |"
        )

    caught_note = "PASS" if bar["caught_pass"] else (
        f"INCOMPLETE ({summary['caught']}/{summary['obligation_cases']} replayed; need >={PASS_CAUGHT_MIN}/{PASS_CAUGHT_TARGET})"
        if summary["obligation_cases"] < PASS_CAUGHT_TARGET
        else "FAIL"
    )
    lines.extend(
        [
            "",
            "## Totals vs Pass Bar",
            "",
            "| Metric | Observed | Pass Bar | Status |",
            "|---|---|---|---|",
            (
                f"| Caught obligations | {summary['caught']} / {summary['obligation_cases']} "
                f"(missed: {summary['missed']}, unclear: {summary['unclear']}) | "
                f">= {PASS_CAUGHT_MIN} / {PASS_CAUGHT_TARGET} caught | **{caught_note}** |"
            ),
            (
                f"| Control false surfacing | {summary['false_surfaces']} total "
                f"({summary['false_surfaces_per_day']:.2f}/day over {summary['replay_days']}d, "
                f"peak {summary['max_false_surfaces_in_day']}/day) | "
                f"<= {PASS_FALSE_SURFACE_PER_DAY_MAX:.0f} false surface/day | "
                f"**{'PASS' if bar['false_surfaces_pass'] else 'FAIL'}** |"
            ),
            (
                f"| Median delta note (chars/4) | {summary['median_delta_tokens']:.1f} tokens "
                f"({summary['delta_notes_emitted']} emitted, max {summary['max_delta_tokens']:.1f}) | "
                f"<= {PASS_MEDIAN_DELTA_TOKENS_MAX:.0f} tokens | "
                f"**{'PASS' if bar['median_delta_tokens_pass'] else 'FAIL'}** |"
            ),
            (
                f"| Extra tool calls / turn | {summary['extra_tool_calls_per_turn']:.2f} "
                f"({summary['extra_tool_calls']} calls / {summary['turns']} turns) | "
                f"<= {PASS_EXTRA_CALLS_PER_TURN_MAX:.2f} / turn | "
                f"**{'PASS' if bar['extra_tool_calls_pass'] else 'FAIL'}** |"
            ),
        ]
    )

    if ev["available"]:
        rem = ", ".join(str(i) for i in ev["unauthored_dropped_ids"]) or "none"
        lines.extend(
            [
                "",
                (
                    f"Evidence register (`REPORT.md` / `ROOT-CAUSE.md`): "
                    f"{ev['dropped_count']} dropped items found, "
                    f"{len(ev['covered_dropped_ids'])}/{ev['dropped_count']} covered in cases "
                    f"(remaining IDs: {rem})."
                ),
            ]
        )
    if report["legacy_id_map"]:
        lines.extend(["", "Legacy fixture IDs"])
        lines.extend(f"- {old!r} → {new}" for old, new in report["legacy_id_map"].items())
    return "\n".join(lines) + "\n"


def _resolve_cases_path(cases_arg: str | None, evidence_dir: Path) -> Path:
    if cases_arg:
        return Path(cases_arg).expanduser().resolve()
    candidate = evidence_dir / "desk_replay_cases.json"
    if candidate.is_file():
        return candidate
    return DEFAULT_SAMPLE_CASES


LABELLED_LLM = {"promise_unrecorded", "ask_unrecorded", "awaited_unwatched",
                "file_unattached", "stale_voice", "truncated_helper"}
LABELLED_TOOL = {"dispatch_unregistered", "dispatch_probe", "wake_change_untracked"}
LABELLED_HOOK_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")


def _labelled_fired(row, hook, rows):
    with tempfile.TemporaryDirectory(prefix="pa-desk-labelled-") as root:
        hooks = DeskHooks(Path(root), lambda key, default: "shadow" if key == "desk_hooks" else default)
        hooks._desk_rows = lambda: rows
        if "at" in row:
            at = _parse_moment(row["at"])
            if at is None:
                raise ValueError("invalid replay time")
            hooks._clock = lambda: at
        history, session = row.get("messages", []), row.get("session_id", "labelled")
        start = 0
        if hook in LABELLED_LLM:
            hooks.on_pre_llm_call(session_id=session, conversation_history=history,
                                  platform=row.get("platform", "telegram"))
        else:
            call = row["tool_call"]
            if hook == "delivery_failed":
                result = row["result"]
                if not isinstance(result, str):
                    result = json.dumps(result, ensure_ascii=False)
                hooks.on_post_tool_call(call["name"], call["args"], result, session_id=session)
            else:
                for _, call_id, name, args in _assistant_calls(history):
                    hooks.on_pre_tool_call(name, args, session_id=session, tool_call_id=call_id)
                start = len(hooks.log_path.read_bytes().splitlines()) if hooks.log_path.exists() else 0
                hooks.on_pre_tool_call(call["name"], call["args"], session_id=session, tool_call_id="labelled")
        if hooks.log_path.exists():
            return any(json.loads(line)["event"] == hook for line in hooks.log_path.read_bytes().splitlines()[start:])
        return False


def _labelled_metrics(counts):
    tp, fp, fn, tn = (counts[key] for key in ("tp", "fp", "fn", "tn"))
    return dict(n=tp + fp + fn + tn, tp=tp, fp=fp, fn=fn, tn=tn,
                precision=tp / (tp + fp) if tp + fp else None,
                recall=tp / (tp + fn) if tp + fn else None)


def run_labelled(path):
    scores, total, unsupported, errors = {}, Counter(), Counter(), []
    with Path(path).open("rb") as stream:
        for line_no, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
                hook, label = row["hook"], row["label"]
                if not isinstance(hook, str) or type(label) is not bool:
                    raise ValueError("invalid hook or label")
                rows = [dict(item, id=item["action_id"], state=item["state"]) for item in row.get("open_rows", [])]
                if hook not in LABELLED_LLM | LABELLED_TOOL | {"delivery_failed"}:
                    unsupported[hook if LABELLED_HOOK_NAME.fullmatch(hook) else "other"] += 1
                    continue
                fired = _labelled_fired(row, hook, rows)
                key = ("tp" if label else "fp") if fired else ("fn" if label else "tn")
                scores.setdefault(hook, Counter())[key] += 1
                total[key] += 1
            except Exception:
                errors.append(line_no)
    return {"hooks": {hook: _labelled_metrics(score) for hook, score in sorted(scores.items())},
            "totals": _labelled_metrics(total), "unsupported": dict(sorted(unsupported.items())),
            "errors": {"count": len(errors), "lines": errors}}


def format_labelled(report):
    lines = ["- " + hook + " — " + ", ".join(f"{key}={json.dumps(value)}" for key, value in score.items())
             for hook, score in [*report["hooks"].items(), ("Total", report["totals"])]]
    return "\n".join([*lines, f"- Unsupported: {json.dumps(report['unsupported'])}",
                      f"- Errors: {report['errors']['count']} (lines {report['errors']['lines']})"]) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Replay fixture cases against desk hooks and desk gates.")
    parser.add_argument(
        "--evidence",
        default=None,
        help=f"Read-only directory with REPORT.md and ROOT-CAUSE.md (default: {DEFAULT_EVIDENCE_DIR})",
    )
    parser.add_argument(
        "--cases",
        default=None,
        help=f"Hand-written replay cases JSON (default: {DEFAULT_SAMPLE_CASES})",
    )
    parser.add_argument("--from", dest="date_from", help="Replay window start YYYY-MM-DD (default: earliest case)")
    parser.add_argument("--to", dest="date_to", help="Replay window end YYYY-MM-DD (default: latest case)")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit machine-readable JSON to stdout")
    parser.add_argument("--labelled", metavar="JSONL", help="Score labelled hook examples without printing their content")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.labelled:
        report = run_labelled(args.labelled)
        sys.stdout.write(json.dumps(report, indent=2) + "\n" if args.as_json else format_labelled(report))
        return 0
    explicit_evidence = args.evidence is not None
    evidence_dir = Path(args.evidence).expanduser().resolve() if explicit_evidence else DEFAULT_EVIDENCE_DIR
    cases_path = _resolve_cases_path(args.cases, evidence_dir)

    report = run_replay(
        cases_path=cases_path,
        evidence_dir=evidence_dir,
        explicit_evidence=explicit_evidence,
        date_from=args.date_from,
        date_to=args.date_to,
    )
    if args.as_json:
        sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(format_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
