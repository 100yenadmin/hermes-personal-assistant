"""Issue #394's desk tool contract with synthetic profile data."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from personal_assistant import desk
from personal_assistant.entry import dispatch as pa
from personal_assistant.observe import due_probe, open_probe
from personal_assistant.state import Ledger


ROOT = Path(__file__).resolve().parents[1]
NEXT = "2026-12-13T10:00:00+00:00"
EVAL = "2026-12-13T11:00:00+00:00"


@pytest.fixture
def call(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, "now", lambda: EVAL)

    def invoke(operation, **data):
        return desk.dispatch(tmp_path, {"operation": operation, "data": data})

    return invoke


def create(call, operation="owe", **changes):
    return call(operation, **{
        "recipient": "Fixture Recipient",
        "deliverable": "Fix the synthetic issue",
        "done_when": "Fixture Recipient receives the confirmed fix",
        "trigger": "at",
        "next_at": NEXT,
        "proof_kind": "message_delivered",
        **changes,
    })


def reject(result, field):
    assert set(result) == {"ok", "field", "error"}
    assert result["ok"] is False
    assert result["field"] == field
    assert len(json.dumps(result)) < 300


def test_two_promises_close_independently_and_narrow_with_history(call):
    fix = create(call)
    explain = create(call, deliverable="Explain the synthetic issue")
    assert fix["action_id"] != explain["action_id"]
    closed = call("deliver", action_id=fix["action_id"], proof={"receipt_ref": "fixture:fix"})
    assert closed["fields"]["confirmation"]["receipt_ref"] == "fixture:fix"
    assert [row["action_id"] for row in call("list", state="closed")["rows"]] == [fix["action_id"]]
    assert [row["action_id"] for row in call("list")["rows"]] == [explain["action_id"]]
    update = dict(action_id=explain["action_id"], trigger="next_contact",
                  deliverable="Explain only the fixture schedule")
    reject(call("update", **update), "reason")
    assert call("list")["rows"][0]["fields"]["history"] == []
    result = call("update", **update, reason="Fixture scope was revised")
    assert result["fields"]["trigger"] == update["trigger"]
    assert result["fields"]["deliverable"] == update["deliverable"]
    assert result["fields"]["history"] == [
        {"at": EVAL, "field": "trigger", "from": "at", "to": "next_contact",
         "reason": "Fixture scope was revised"},
        {"at": EVAL, "field": "deliverable", "from": "Explain the synthetic issue",
         "to": "Explain only the fixture schedule", "reason": "Fixture scope was revised"},
    ]
    reject(call("update", action_id=explain["action_id"], recipient="Fixture Owner"), "reason")


@pytest.mark.parametrize(("kind", "proof", "field"), [
    ("message_delivered", None, "proof"),
    ("message_delivered", {}, "receipt_ref"),
    ("message_delivered", {"receipt_ref": "  "}, "receipt_ref"),
    ("live_state_verified", {"at": EVAL}, "evidence"),
    ("live_state_verified", {"evidence": "Fixture inspected"}, "at"),
    ("owner_confirmed", {"at": EVAL}, "quote"),
    ("owner_confirmed", {"quote": "Fixture confirmed"}, "at"),
    ("owner_confirmed", {"quote": "x" * 501, "at": EVAL}, "quote"),
    ("artifact", {}, "path"),
    ("artifact", {"path": "."}, "path"),
    ("artifact", {"path": "../outside"}, "path"),
    ("artifact", {"path": "https://"}, "path"),
])
def test_close_gates_leave_row_open(call, kind, proof, field):
    row = create(call, proof_kind=kind)
    data = {"action_id": row["action_id"]}
    if proof is not None:
        data["proof"] = proof
    reject(call("deliver", **data), field)
    assert call("list")["rows"][0]["action_id"] == row["action_id"]


@pytest.mark.parametrize(("kind", "proof", "retained", "value"), [
    ("live_state_verified", {"at": EVAL, "evidence": "Fixture inspected"}, "at", EVAL),
    ("owner_confirmed", {"at": EVAL, "quote": "Fixture confirmed"}, "quote", "Fixture confirmed"),
    ("artifact", {"path": "fixture.txt"}, "path", "fixture.txt"),
    ("artifact", {"path": "https://example.invalid/fixture"}, "path", "https://example.invalid/fixture"),
])
def test_valid_proof_is_stored(tmp_path, call, kind, proof, retained, value):
    (tmp_path / "fixture.txt").write_text("Synthetic artifact", encoding="utf-8")
    row = create(call, proof_kind=kind)
    action = call("deliver", action_id=row["action_id"], proof=proof)
    assert action["ok"] and action["status"] == "completed"
    assert action["fields"]["confirmation"][retained] == value


def test_artifact_refuses_path_resolving_to_profile_root(tmp_path, call):
    (tmp_path / "root-link").symlink_to(tmp_path, target_is_directory=True)
    row = create(call, proof_kind="artifact")
    reject(call("deliver", action_id=row["action_id"], proof={"path": "root-link"}), "path")


def test_artifact_refuses_symlink_outside_profile(tmp_path, call):
    profile = tmp_path / "profile"
    profile.mkdir()
    outside = tmp_path / "fixture.txt"
    outside.touch()
    (profile / "outside.txt").symlink_to(outside)

    def in_profile(operation, **data):
        return desk.dispatch(profile, {"operation": operation, "data": data})

    row = create(in_profile, proof_kind="artifact")
    reject(in_profile("deliver", action_id=row["action_id"], proof={"path": "outside.txt"}), "path")


def test_date_atomicity_and_park_gates(call):
    reject(call("owe", recipient="Fixture Recipient", deliverable="Fix", trigger="at",
                done_when="Fixture fixed", proof_kind="artifact"), "next_at")
    reject(create(call, next_at="someday"), "next_at")
    reject(create(call, recipient=["Fixture Recipient", "Fixture Owner"]), "recipient")
    reject(create(call, deliverable=["Fix", "Explain"]), "deliverable")
    reject(create(call, trigger=["at", "on_event"]), "trigger")
    row = create(call)
    reject(call("update", action_id=row["action_id"], next_at=None), "next_at")
    reject(call("park", action_id=row["action_id"], state="optional"), "reason")


def test_update_never_ignores_a_state(call):
    """A row once stayed open after update answered ok to `state: dropped`."""
    row = create(call)
    identity = row["action_id"]
    call("wake_receipt", action_id=identity, wake_id="wake-1", revision=row["wake"]["create"]["revision"])
    reject(call("update", action_id=identity, state="dropped"), "reason")
    for state in ("closed", "done", None, ["dropped"]):
        refused = call("update", action_id=identity, state=state, reason="Not needed")
        reject(refused, "state")
        assert "park with a reason" in refused["error"] and "leave state out" in refused["error"] and "deliver with proof" in refused["error"]
    reject(call("update", action_id=identity, state="dropped", reason="Not needed", title="New"), "state")
    assert [item["action_id"] for item in call("list")["rows"]] == [identity]
    dropped = call("update", action_id=identity, state="dropped", reason="Not needed")
    assert dropped["ok"] and dropped["status"] == "cancelled" and dropped["wake"] == {"cancel": "wake-1"}
    assert call("list")["rows"] == [] and [item["action_id"] for item in call("list", state="closed")["rows"]] == [identity]


def test_update_refuses_what_it_would_ignore(call):
    identity = create(call)["action_id"]
    for field, value in (("status", "dropped"), ("proof", {"path": "x"}), ("wake_id", "wake-1")):
        refused = call("update", action_id=identity, reason="Done", **{field: value})
        reject(refused, field)
        assert "leave it out" in refused["error"]
    assert call("list")["rows"][0]["action_id"] == identity


def test_a_copied_open_state_is_no_obstacle(call):
    identity = create(call)["action_id"]
    moved = call("update", action_id=identity, state="open", next_at="2099-02-01")
    assert moved["ok"] and moved["fields"]["chase_at"].startswith("2099-02-01")
    assert call("update", action_id=identity, state="optional", reason="Later")["fields"]["parked"]["state"] == "optional"
    reject(call("update", action_id=identity, state="open"), "state")
    assert call("list")["rows"] == []
    again = call("update", action_id=identity, state="open", next_at="2099-03-01")
    assert again["ok"] and again["wake"]["create"] and [item["action_id"] for item in call("list")["rows"]] == [identity]


def test_the_schema_names_what_a_new_row_needs(call):
    text = desk.SCHEMA["parameters"]["properties"]["data"]["description"]
    full = {"recipient": "Fixture Recipient", "deliverable": "Fix", "trigger": "at", "next_at": "2099-01-01", "done_when": "Fixed", "proof_kind": "artifact"}
    assert call("owe", **full)["ok"]
    for field in full:
        assert field in text
        reject(call("owe", **{key: value for key, value in full.items() if key != field}), field)


@pytest.mark.parametrize("rung", [-1, 6, True, 2.0, "2", None])
def test_rung_validation_on_create_and_update(call, rung):
    reject(create(call, rung=rung), "rung")
    row = create(call, rung=0)
    identity = row["action_id"]
    reject(call("update", action_id=identity, rung=rung), "rung")
    assert call("list")["rows"][0]["fields"]["rung"] == 0
    updated = call("update", action_id=identity, rung=5)
    assert updated["ok"] and updated["fields"]["rung"] == 5


@pytest.mark.parametrize(("kind", "loop_kind", "actor"), [
    ("owe", "our_promise", "us"), ("ask", "ask_owner", "owner"),
    ("wait", "waiting_on_them", "them"), ("task", "task", "us"),
])
def test_core_readers_include_desk_rows(tmp_path, monkeypatch, call, kind, loop_kind, actor):
    row = create(call, operation=kind)
    assert row["action_id"].startswith("pa:desk:")
    assert row["action_type"] == "commitment"
    assert row["fields"]["loop_kind"] == loop_kind
    assert row["fields"]["next_actor"] == actor
    assert row["fields"]["counterparty"] == "Fixture Recipient"
    assert row["fields"]["chase_at"] == NEXT
    next_action = pa(tmp_path, {"operation": "next_action", "data": {"loops_only": True, "at": EVAL}})
    [item] = next_action["candidates"]
    assert item["action_id"] == row["action_id"]
    assert item["chase"]["next_chase_at"] == NEXT
    title = row["fields"]["deliverable"]
    assert item["title"] == title
    summary = pa(tmp_path, {"operation": "context", "data": {"kind": "action"}})
    assert summary["items"][0]["title"] == title
    monkeypatch.setenv("PA_OBSERVE_NOW", EVAL)
    ledger = Ledger(tmp_path, read_only=True)
    assert [item["id"] for item in due_probe(ledger, titles=False)["due"]] == [row["action_id"]]
    assert [item["id"] for item in open_probe(ledger, titles=False)["loops"]] == [row["action_id"]]
    assert [item["title"] for item in due_probe(ledger, titles=True)["due"]] == [title]
    assert [item["title"] for item in open_probe(ledger, titles=True)["loops"]] == [title]
    parked = call("park", action_id=row["action_id"], state="optional", reason="Fixture can wait")
    assert parked["wake"] == {"cancel": None}
    assert call("list")["rows"] == []
    assert call("list", state="parked")["rows"][0]["action_id"] == row["action_id"]
    assert due_probe(ledger, titles=False)["due"] == []
    assert open_probe(ledger, titles=False)["loops"] == []


@pytest.mark.parametrize(("field", "value"), [
    ("loop_kind", "task"), ("counterparty", "Fixture Owner"), ("deliverable", "Fixture changed"),
    ("trigger", "on_event"), ("chase_at", None), ("done_when", "Fixture narrowed"),
    ("proof_kind", "artifact"), ("status", "completed"),
    ("confirmation", {"by": "agent", "at": EVAL, "evidence": "Fixture"}),
    ("loop_cancelled", {"by": "agent", "at": EVAL}),
    ("parked", {"state": "optional", "at": EVAL, "reason": "Fixture"}),
    ("history", [{"reason": "Fixture"}]), ("desk", False), ("rung", 2),
    ("wake_request", "fixture-request"),
    ("last_wake", "fixture-wake"),
    ("derived_fields", ["desk", "chase_at"]), ("source_record_id", "fixture:source"),
])
def test_action_upsert_blocks_each_desk_gate(tmp_path, call, field, value):
    row = create(call)
    with pytest.raises(ValueError, match="^use pa_desk$"):
        pa(tmp_path, {"operation": "action_upsert",
                      "data": {"action_id": row["action_id"], "fields": {field: value}}})


def test_action_upsert_column_removal_and_legacy_triage(tmp_path, call):
    row = create(call)
    for mutation in ({"status": "cancelled"}, {"remove": ["chase_at"]}, {"remove": ["rung"]}):
        with pytest.raises(ValueError, match="^use pa_desk$"):
            pa(tmp_path, {"operation": "action_upsert", "data": {"action_id": row["action_id"], **mutation}})
    fields = {"loop_kind": "our_promise", "counterparty": "Fixture Recipient", "chase_at": NEXT}
    data = {"action_id": "fixture:legacy-loop", "action_type": "commitment", "fields": fields}
    pa(tmp_path, {"operation": "action_upsert", "data": data})
    fields["counterparty"] = "Fixture Owner"
    assert pa(tmp_path, {"operation": "action_upsert", "data": data})["fields"] == fields
    indexed = {item["action_id"]: item for item in call("list", state="all")["rows"]}
    assert indexed["fixture:legacy-loop"]["needs_triage"]
    assert not indexed[row["action_id"]]["needs_triage"]


@pytest.mark.parametrize("since", ["2026-12-13", "2026-12-13T10:00:00", None])
def test_closed_list_requires_since_with_offset(call, since):
    result = call("list", state="closed", since=since)
    reject(result, "since")
    assert "offset" in result["error"]


@pytest.mark.parametrize("state", ["open", "parked", "all"])
def test_other_list_states_refuse_since(call, state):
    reject(call("list", state=state, since=EVAL), "since")


def test_landed_view_orders_close_instants_and_preserves_plain_list(tmp_path, monkeypatch, call):
    from personal_assistant import state

    done = create(call, proof_kind="live_state_verified")["action_id"]
    call("deliver", action_id=done, proof={"at": NEXT, "evidence": "Fixture complete"})
    dropped = create(call)["action_id"]
    monkeypatch.setattr(desk, "now", lambda: "2026-12-13T12:45:00+02:00")
    call("park", action_id=dropped, state="dropped", reason="Fixture cancelled")
    monkeypatch.setattr(state, "now", lambda: "2026-12-13T10:30:00+00:00")
    ledger = Ledger(tmp_path)
    confirmed = {"by": "agent", "at": "2026-12-13T15:30:00+04:00", "evidence": "Fixture receipt"}
    cancelled = {"by": "agent", "at": "2026-12-13T02:15:00-08:00"}
    for identity, status, fields in [
        ("fixture:confirmed", "dismissed", {"confirmation": confirmed, "loop_cancelled": cancelled}),
        ("fixture:fallback", "completed", {"confirmation": {**confirmed, "at": "2026-12-13T12:30:00"}}),
        ("fixture:cancelled", "pending", {"loop_cancelled": cancelled}),
        ("fixture:naive-confirmed", "cancelled",
         {"confirmation": {**confirmed, "at": "2026-12-13T12:30:00"}, "loop_cancelled": cancelled}),
        ("fixture:open", "completed", {}),
    ]:
        ledger.put("action", identity, {"loop_kind": "task", **fields}, status=status)

    rows = call("list", state="closed", since="2026-12-13T11:15:00+01:00")["rows"]
    assert [(row["action_id"], row["landed_at"], row["outcome"]) for row in rows] == [
        ("fixture:confirmed", "2026-12-13T11:30:00+00:00", "done"),
        (done, EVAL, "done"),
        (dropped, "2026-12-13T10:45:00+00:00", "dropped"),
        ("fixture:fallback", "2026-12-13T10:30:00+00:00", "done"),
    ]
    rows = call("list", state="closed", since="2026-12-13T10:14:00Z")["rows"]
    assert {row["action_id"]: (row["landed_at"], row["outcome"]) for row in rows[-2:]} == {
        "fixture:cancelled": ("2026-12-13T10:15:00+00:00", "dropped"),
        "fixture:naive-confirmed": ("2026-12-13T10:15:00+00:00", "done"),
    }
    assert all("landed_at" not in row and "outcome" not in row
               for row in call("list", state="closed")["rows"])


def test_legacy_triage_and_archive_follow_desk_state(tmp_path, call):
    ledger = Ledger(tmp_path)
    ledger.put("action", "fixture:dismissed", {"loop_kind": "task"}, status="dismissed")
    ledger.put("action", "fixture:completed", {"loop_kind": "task"}, status="completed")
    row = create(call)
    assert call("deliver", action_id=row["action_id"], proof={"receipt_ref": "fixture:done"})["ok"]

    rows = {item["action_id"]: item for item in call("list", state="all")["rows"]}
    assert (rows["fixture:dismissed"]["state"], rows["fixture:dismissed"]["needs_triage"]) == ("closed", False)
    assert (rows["fixture:completed"]["state"], rows["fixture:completed"]["needs_triage"]) == ("open", True)
    assert desk.loop_state(ledger.get("action", "fixture:completed"), {}) == "done_unconfirmed"
    output = tmp_path / "exports/desk"
    archive, = output.glob("DESK-archive-*.md")
    assert row["action_id"] in archive.read_text()
    assert "fixture:dismissed" not in archive.read_text()
    assert "fixture:completed" in (output / "DESK.md").read_text()


def test_action_upsert_refuses_invalidation_on_desk_row(tmp_path, call):
    row = create(call)
    identity = row["action_id"]
    for fields in ({}, {"source_record_id": identity, "derived_fields": ["desk", "chase_at"]}):
        data = {"action_id": identity, "fields": fields, "invalidate": {identity: ["status"]}}
        with pytest.raises(ValueError, match="^use pa_desk$"):
            pa(tmp_path, {"operation": "action_upsert", "data": data})
    saved = Ledger(tmp_path, read_only=True).get("action", identity)
    assert saved["status"] == row["status"]
    assert saved["fields"] == row["fields"]


def test_source_invalidation_preserves_desk_and_still_pauses_non_desk(tmp_path, call):
    row = create(call)
    identity = row["action_id"]
    ledger = Ledger(tmp_path)
    source = {"source_record_id": "fixture:source", "source_fields": ["date"]}
    # Simulate a desk row with dependency metadata saved before the desk lock.
    before = ledger.put("action", identity, {**source, "derived_fields": ["desk", "chase_at"]})
    ledger.put("action", "fixture:dependent", {**source, "derived_fields": ["next_action"],
                                               "next_action": "Review fixture"})

    pa(tmp_path, {"operation": "action_upsert", "data": {
        "action_id": "fixture:source", "invalidate": {"fixture:source": ["date"]},
    }})

    assert ledger.get("action", identity) == before
    dependent = ledger.get("action", "fixture:dependent")
    assert dependent["status"] == "paused"
    assert "next_action" not in dependent["fields"]
    assert dependent["fields"]["blocked_reason"] == "source details changed; recompute before resuming"


@pytest.mark.parametrize("prepare_options", [{}, {"enforcement_profile": "exact_action"}])
def test_action_prepare_refuses_desk_rows(tmp_path, call, prepare_options):
    row = create(call)
    identity = row["action_id"]
    data = {"action_id": identity, "summary": {"provider": "fixture", "final_action": "Fixture action"},
            **prepare_options}
    with pytest.raises(ValueError, match="^desk rows close through pa_desk$"):
        pa(tmp_path, {"operation": "action_prepare", "data": data})
    assert Ledger(tmp_path, read_only=True).get("action", identity) == {k: v for k, v in row.items()
                                                                       if k not in {"ok", "wake"}}


def test_wake_create_move_receipt_cancel_and_resume(tmp_path, call):
    row = create(call)
    identity = row["action_id"]
    wake = row["wake"]
    assert wake["cancel"] is None
    assert set(wake["create"]) == {"action", "title", "note", "reason", "trigger", "owner_asked", "revision"}
    assert wake["create"]["action"] == "create"
    assert f"pa:{identity}" in wake["create"]["note"]
    assert wake["create"]["trigger"] == {"kind": "at", "at": NEXT}
    assert wake["create"]["revision"] == row["fields"]["wake_request"]
    call("wake_receipt", action_id=identity, wake_id="fixture-wake-1", revision=wake["create"]["revision"])
    ledger = Ledger(tmp_path, read_only=True)
    assert ledger.get("action", identity)["fields"]["wake"] == "fixture-wake-1"
    moved_date = "2026-12-14T10:00:00+00:00"
    moved = call("update", action_id=identity, next_at=moved_date)["wake"]
    assert moved["cancel"] == "fixture-wake-1"
    assert moved["create"]["trigger"]["at"] == moved_date
    assert moved["create"]["revision"] != wake["create"]["revision"]
    assert ledger.get("action", identity)["fields"].get("wake") is None
    call("wake_receipt", action_id=identity, wake_id="fixture-wake-2", revision=moved["create"]["revision"])
    reject(call("wake_receipt", action_id=identity, wake_id="fixture-stale",
                revision=wake["create"]["revision"]), "revision")
    assert ledger.get("action", identity)["fields"]["wake"] == "fixture-wake-2"
    assert call("park", action_id=identity, state="optional", reason="Fixture paused")["wake"] == {
        "cancel": "fixture-wake-2",
    }
    assert ledger.get("action", identity)["fields"].get("wake") is None
    resumed = call("park", action_id=identity, next_at=moved_date, reason="Fixture resumed")
    assert resumed["wake"]["cancel"] is None
    assert resumed["wake"]["create"]["trigger"]["at"] == moved_date
    assert resumed["fields"]["last_wake"] == "fixture-wake-2"
    call("wake_receipt", action_id=identity, wake_id="fixture-wake-3",
         revision=resumed["wake"]["create"]["revision"])
    assert ledger.get("action", identity)["fields"]["last_wake"] == "fixture-wake-2"
    result = call("deliver", action_id=identity, proof={"receipt_ref": "fixture:sent"})
    assert result["wake"] == {"cancel": "fixture-wake-3"}
    assert ledger.get("action", identity)["fields"].get("wake") is None


@pytest.mark.parametrize("transition", ["move", "park"])
def test_stale_wake_receipt_refused_after_return_to_same_date(call, transition):
    row = create(call)
    identity = row["action_id"]
    original = row["wake"]["create"]["revision"]
    if transition == "move":
        moved = call("update", action_id=identity, next_at="2026-12-14T10:00:00+00:00")
        assert moved["ok"] and moved["wake"]["create"]["revision"] != original
    else:
        parked = call("park", action_id=identity, state="optional", reason="Fixture paused")
        assert parked["ok"] and parked["fields"].get("wake_request") is None

    restored = call("update", action_id=identity, next_at=NEXT)
    current = restored["wake"]["create"]["revision"]
    assert current != original
    reject(call("wake_receipt", action_id=identity, wake_id="fixture-stale", revision=original), "revision")
    receipt = call("wake_receipt", action_id=identity, wake_id="fixture-current", revision=current)
    assert receipt["ok"] and receipt["fields"]["wake"] == "fixture-current"
    assert receipt["fields"].get("wake_request") is None
    reject(call("wake_receipt", action_id=identity, wake_id="fixture-duplicate", revision=current), "revision")
    repeat = call("wake_receipt", action_id=identity, wake_id="fixture-current", revision=current)
    assert repeat["ok"] and repeat["fields"]["wake"] == "fixture-current"


def test_same_date_update_retries_only_when_wake_is_missing(call):
    date = "2026-12-13"
    row = create(call, next_at=date)
    identity = row["action_id"]
    original = row["wake"]["create"]["revision"]
    assert original != date
    reject(call("wake_receipt", action_id=identity, wake_id="fixture-unbound"), "revision")

    retried = call("update", action_id=identity, next_at=date)
    assert retried["wake"]["create"]["revision"] != original
    assert retried["wake"]["create"]["trigger"] == row["wake"]["create"]["trigger"]
    assert retried["wake"]["cancel"] is None
    receipt = call("wake_receipt", action_id=identity, wake_id="fixture-wake",
                   revision=retried["wake"]["create"]["revision"])
    assert receipt["ok"] and receipt["fields"]["wake"] == "fixture-wake"

    unchanged = call("update", action_id=identity, next_at=date)
    assert unchanged["ok"] and "wake" not in unchanged
    assert unchanged["fields"]["wake"] == "fixture-wake"


def test_renderer_priority_cap_and_triage(tmp_path, call):
    pa(tmp_path, {"operation": "action_upsert", "data": {
        "action_id": "fixture:triage", "fields": {"loop_kind": "our_promise", "title": "Fixture triage"},
    }})
    latter = create(call, title="Fixture later", rung=4)
    first = create(call, title="Fixture first", rung=0)
    path = tmp_path / "exports/desk/DESK.md"
    content = path.read_text(encoding="utf-8")
    assert content.index("## Rung 0") < content.index("## Rung 4") < content.index("## needs_triage")
    assert f"{first['action_id']} · Fixture first · Fixture Recipient · {NEXT} · " in content
    for _ in range(12):
        create(call, rung=5, done_when="到" * 1300)
    content = path.read_text(encoding="utf-8")
    assert path.stat().st_size <= 40_000
    assert "left out" in content
    assert first["action_id"] in content and latter["action_id"] in content
    assert "fixture:triage" not in content


def test_renderer_counts_unplaceable_rows(tmp_path, call):
    ledger = Ledger(tmp_path)
    for index, rung in enumerate([6, "2", True, 2.0, []]):
        ledger.put("action", f"fixture:invalid-rung:{index}", {"desk": True, "loop_kind": "task", "rung": rung})
    row = create(call, rung=2)
    content = (tmp_path / "exports/desk/DESK.md").read_text(encoding="utf-8")
    assert "5 row(s) left out" in content
    assert row["action_id"] in content
    assert "fixture:invalid-rung:" not in content


def test_render_failure_returns_saved_row_and_wake(tmp_path, monkeypatch, call):
    first = create(call)
    call("deliver", action_id=first["action_id"], proof={"receipt_ref": "fixture:sent"})
    archive = tmp_path / "exports/desk/DESK-archive-2026-12.md"
    archive.chmod(0o666)
    monkeypatch.setattr(desk, "now", lambda: "2027-01-01T10:00:00+00:00")
    result = create(call, next_at="2027-01-02T10:00:00+00:00")
    assert result["ok"] and 0 < len(result["render_error"]) < 300
    assert result["wake"]["cancel"] is None
    assert result["wake"]["create"]["trigger"]["at"] == "2027-01-02T10:00:00+00:00"
    ledger = Ledger(tmp_path, read_only=True)
    [saved] = [row for row in ledger.list("action") if row["status"] == "pending"]
    assert saved["action_id"] == result["action_id"]
    assert saved["fields"] == result["fields"]


def test_renderer_archive_roll_and_atomic_replace(tmp_path, monkeypatch, call):
    row = create(call)
    output = tmp_path / "exports/desk"
    path = output / "DESK.md"
    original = path.read_bytes()
    replace = desk.os.replace
    seen = []

    def spy(source, target):
        if target == path:
            seen.append((target.read_bytes(), source.read_bytes()))
        replace(source, target)

    monkeypatch.setattr(desk.os, "replace", spy)
    identity = row["action_id"]
    assert call("deliver", action_id=identity, proof={"receipt_ref": "fixture:sent"})["ok"]
    december = output / "DESK-archive-2026-12.md"
    assert seen == [(original, path.read_bytes())]
    assert identity not in path.read_text(encoding="utf-8")
    assert december.read_text(encoding="utf-8").count(identity) == 1

    monkeypatch.setattr(desk, "now", lambda: "2027-01-01T10:00:00+00:00")
    second = create(call)
    call("wake_receipt", action_id=second["action_id"], wake_id="fixture-wake-january",
         revision=second["wake"]["create"]["revision"])
    dropped = call("park", action_id=second["action_id"], state="dropped", reason="Fixture stopped")
    assert dropped["fields"]["loop_cancelled"]["at"].startswith("2027-01")
    assert dropped["wake"] == {"cancel": "fixture-wake-january"}
    assert Ledger(tmp_path, read_only=True).get("action", second["action_id"])["fields"].get("wake") is None
    assert december.read_text(encoding="utf-8").count(identity) == 1
    january = output / "DESK-archive-2027-01.md"
    assert january.read_text(encoding="utf-8").count(second["action_id"]) == 1
    assert not list(output.glob(".DESK*"))


@pytest.mark.parametrize("absolute", [True, False])
def test_configured_path_stays_in_profile(tmp_path, absolute):
    home = tmp_path / "profile"
    home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (home / "redirect").symlink_to(outside, target_is_directory=True)

    def invoke(output, operation, **data):
        return desk.dispatch(home, {"operation": operation, "data": data}, config={"output_dir": output})

    for bad in (str(outside), "../outside", "redirect"):
        reject(create(lambda op, **data: invoke(bad, op, **data)), "output_dir")
    assert invoke("unused", "list")["rows"] == []
    target = str(home / "fixture/desk") if absolute else "fixture/desk"
    assert create(lambda op, **data: invoke(target, op, **data))["ok"]
    assert (home / "fixture/desk/DESK.md").is_file()
    assert not (outside / "DESK.md").exists()


def test_native_registration_uses_desk_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    spec = importlib.util.spec_from_file_location(
        "pa_desk_plugin_fixture", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    tools, settings = {}, {}
    ctx = SimpleNamespace(
        get_config=lambda key, default: settings.get(key, default),
        register_tool=lambda **tool: tools.update({tool["name"]: tool}),
        register_hook=lambda *args: None,
        register_skill=lambda *args, **kwargs: None,
    )
    module.register(ctx)
    assert list(tools) == ["pa", "pa_desk", "pa_call"]
    assert tools["pa_desk"]["schema"] == desk.SCHEMA
    assert not (tmp_path / "state").exists()
    handler = tools["pa_desk"]["handler"]
    reject(json.loads(handler({"operation": "list"})), "enabled")
    settings["desk"] = {"enabled": True, "output_dir": "desk-view"}
    result = create(lambda op, **data: json.loads(handler({"operation": op, "data": data})))
    assert result["ok"]
    assert (tmp_path / "desk-view/DESK.md").is_file()


def test_pack_validator_expected_tools():
    result = subprocess.run([sys.executable, str(ROOT / "scripts/validate_pack.py")],
                            cwd=ROOT, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["ok"] is True
