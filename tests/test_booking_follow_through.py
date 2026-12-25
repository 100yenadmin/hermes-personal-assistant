"""Synthetic provider readbacks: no provider, model or calendar calls."""
import copy
import datetime as dt
import json
from pathlib import Path

import pytest
from icalendar import Calendar
from jsonschema import Draft7Validator

from personal_assistant.action_gateway import ActionAuthorizationStore, Gateway, GatewayPolicy
from personal_assistant.automation import upsert_automation_rule
from personal_assistant.automation_workflow import cron_precheck, preferences
from personal_assistant.entry import SCHEMA, dispatch
from personal_assistant.state import Ledger, stable_id


ACTION = "fixture-booking"
TRIP = "fixture-trip"
SUMMARY = {"provider": "fixture-provider", "final_action": "reserve room"}
READBACK = {
    "item": {"kind": "hotel", "title": "Fixture stay", "start": "2026-11-12T15:00:00+09:00",
             "end": "2026-11-13T10:00:00+09:00", "timezone": "Asia/Tokyo",
             "location": "Fixture hotel", "reference": "SYNTHETIC-123"},
    "reminders": [{"label": "Cancellation deadline", "due_at": "2026-11-10T15:00:00+09:00"},
                  {"label": "Leave for hotel", "due_at": "2026-11-12T13:00:00+09:00"}],
}
OTHER = {"uid": "untouched", "summary": "Existing event", "start": "2026-11-14T15:00:00+09:00",
         "timezone": "Asia/Tokyo", "all_day": False, "source_record_id": "other"}


def daily_ops(write):
    """A configuration daily-ops itself accepts, with the given calendar write scope."""
    return {"tenant": {"profile_id": "fixture-profile", "owner_email": "owner@example.invalid"},
            "delivery": {"target": "fixture-topic", "verified": True}, "timezone": "Asia/Tokyo",
            "accounts": {"work": "owner@example.invalid", "personal": None},
            "calendar": {"provider": "gog", "read_scope": {"accepted": True, "calendar_ids": ["primary"]},
                         "write_scope": write}}


VALID_WRITE = {"accepted": True, "calendar_ids": ["primary"], "invites": False}


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.delenv("TRAVEL_LEDGER_DB", raising=False)
    monkeypatch.setenv("DAILY_OPS_CONFIG", str(tmp_path / "missing-config.json"))
    result = Ledger(tmp_path)
    result.put("trip", TRIP, {"events": [OTHER], "timezone": "Asia/Tokyo"}, status="active")
    return result


def prepare(ledger, *, governed=True, trip_id=TRIP, claim=True, action_id=ACTION, prepare_trip=None):
    if trip_id:
        ledger.put("action", action_id, {}, action_type="note", trip_id=trip_id)
    data = {"action_id": action_id, "summary": SUMMARY}
    if prepare_trip:
        data["trip_id"] = prepare_trip
    scope = {"session_id": "fixture-session" if action_id == ACTION else f"fixture-session:{action_id}",
             "task_id": "fixture-task"}
    if governed:
        data.update({
            "enforcement_profile": "exact_action", "action_revision": "r1", "workflow_id": "booking",
            "workflow_revision": "v1", "tool_name": "fixture_reserve", "tool_args": {"room": "fixture"},
            "semantic_target": {"paths": [["room"]], "value": ["fixture"]},
            "fresh_until": "2030-01-01T00:00:00+00:00", "execution_budget": 1,
            "required_pre_action_projections": ["authority"], "preconditions": {"authority": "confirmed"},
            "expected_readback": "booking/v1",
        })
    dispatch(ledger.root, {"operation": "action_prepare", "data": data}, runtime_scope=scope)
    dispatch(ledger.root, {"operation": "action_confirm", "data": {
        "action_id": action_id, "summary": SUMMARY, "confirmation": "Reserve these exact details",
    }}, runtime_scope=scope)
    if claim:
        if governed:
            store = ActionAuthorizationStore(ledger, ledger.root.name)
            policy = GatewayPolicy.from_dict({"protocol": "pa.gateway-policy/v1", "version": "fixture-v1",
                                              "pass_through_tools": [], "denied_tools": []})
            gateway = Gateway(store, policy, now=lambda: "2026-11-09T00:00:00+00:00")
            assert gateway.evaluate({"tool_name": "fixture_reserve", "tool_input": {"room": "fixture"},
                                     **scope}) is None
        else:
            dispatch(ledger.root, {"operation": "action_claim", "data": data})


def record(ledger, value=READBACK, outcome="confirmed"):
    return dispatch(ledger.root, {"operation": "action_result", "data": {
        "action_id": ACTION, "outcome": outcome, "proof": "Synthetic provider readback",
        "follow_through": copy.deepcopy(value),
    }})


@pytest.mark.parametrize("governed", [True, False])
def test_a_trip_named_at_prepare_carries_the_booking_onto_that_trip(ledger, governed):
    # #273: the link comes from action_prepare itself, with no earlier upsert.
    prepare(ledger, governed=governed, trip_id=None, prepare_trip=TRIP)
    assert ledger.get("action", ACTION)["trip_id"] == TRIP
    result = record(ledger)
    assert result["status"] == ("verified" if governed else "confirmed")
    events = ledger.get("trip", TRIP)["fields"]["events"]
    assert [event.get("booking_action_id") for event in events] == [None, ACTION]


@pytest.mark.parametrize("governed", [True, False])
def test_confirmed_bookkeeping_through_dispatch(ledger, governed):
    prepare(ledger, governed=governed)
    result = record(ledger)
    assert result["status"] == ("verified" if governed else "confirmed")
    assert ledger.get("action", ACTION)["fields"]["booked_item"] == READBACK["item"]
    assert ledger.get("action", ACTION)["trip_id"] == TRIP
    events = ledger.get("trip", TRIP)["fields"]["events"]
    assert len(events) == 2 and events[0] == OTHER
    event = events[1]
    source_id = stable_id(TRIP, f"pa-booking:{ACTION}", "master")
    assert event == {
        "uid": f"pa-booking:{ACTION}", "recurrence_id": "", "summary": "Fixture stay",
        "start": READBACK["item"]["start"], "end": READBACK["item"]["end"],
        "all_day": False, "timezone": "Asia/Tokyo", "location": "Fixture hotel",
        "description": "Booked", "url": "", "status": "CONFIRMED",
        "source_url": "", "warnings": [], "verified_at": event["verified_at"],
        "source_record_id": source_id, "source": "provider_readback", "booking_action_id": ACTION,
    }
    assert dt.datetime.fromisoformat(event["verified_at"]).utcoffset() == dt.timedelta(0)
    for n, reminder in enumerate(READBACK["reminders"], 1):
        row = ledger.get("action", f"{ACTION}:reminder:{n}")
        assert row["action_type"] == "commitment" and row["trip_id"] is None
        assert row["fields"] == {"title": reminder["label"], "due_at": reminder["due_at"],
                                 "timezone": "Asia/Tokyo", "booking_action_id": ACTION,
                                 "reminder_kind": "booking", "trip_ref": TRIP}
    follow = result["follow_through"]
    assert follow["trip_item"] == source_id and follow["trip_note"] == f"added to {TRIP}"
    assert follow["reminders"] == [f"{ACTION}:reminder:1", f"{ACTION}:reminder:2"]
    path = Path(follow["ics_path"])
    assert path == ledger.root / "exports" / "bookings" / f"{ACTION}.ics"
    parsed = Calendar.from_ical(path.read_bytes()).walk("VEVENT")
    assert len(parsed) == 1
    for name, field in (("DTSTART", "start"), ("DTEND", "end")):
        assert parsed[0].decoded(name) == dt.datetime.fromisoformat(READBACK["item"][field])
    assert str(parsed[0]["SUMMARY"]) == "Fixture stay"
    assert str(parsed[0]["UID"]) == f"pa-booking:{ACTION}"
    assert "ATTENDEE" not in parsed[0] and not parsed[0].walk("VALARM")
    assert not (path.parent / "Trip.ics").exists()
    assert follow["calendar_write_allowed"] is False
    assert "offer to add it, or the calendar file if you have no such tool" in follow["next_step"]
    assert "MEDIA:<ics_path>; only where files can't be sent, such as a terminal, give the path instead" in follow["next_step"]
    assert "never offer or send it in a group" in follow["next_step"]
    assert "one private event on their own calendar, never a shared or work one, with no attendees and no notifications" in follow["next_step"]


@pytest.mark.parametrize("governed", [True, False])
def test_rerecord_replaces_event_and_cancels_dropped_reminders(ledger, governed):
    prepare(ledger, governed=governed)
    first = record(ledger)
    updated = copy.deepcopy(READBACK)
    updated["item"]["title"] = "Updated readback title"
    updated["reminders"] = updated["reminders"][:1]
    second = record(ledger, updated)
    events = ledger.get("trip", TRIP)["fields"]["events"]
    assert len(events) == 2 and events[0] == OTHER
    assert events[1]["summary"] == updated["item"]["title"]
    assert second["follow_through"]["ics_path"] == first["follow_through"]["ics_path"]
    assert ledger.get("action", f"{ACTION}:reminder:2")["status"] == "cancelled"
    updated["reminders"] = []
    record(ledger, updated)
    assert ledger.get("action", f"{ACTION}:reminder:1")["status"] == "cancelled"


@pytest.mark.parametrize("supplied_trip", [None, TRIP])
def test_trip_fallback_or_no_trip(ledger, supplied_trip):
    prepare(ledger, trip_id=None)
    value = copy.deepcopy(READBACK)
    if supplied_trip:
        value["trip_id"] = supplied_trip
    result = record(ledger, value)
    assert ledger.get("action", ACTION)["trip_id"] is None
    follow = result["follow_through"]
    if supplied_trip:
        assert follow["trip_item"] and follow["trip_note"] == f"added to {TRIP}"
        assert len(ledger.get("trip", TRIP)["fields"]["events"]) == 2
    else:
        assert follow["trip_item"] is None and follow["trip_note"] == "no trip on this action"
        assert ledger.get("trip", TRIP)["fields"]["events"] == [OTHER]
        assert "trip_ref" not in ledger.get("action", f"{ACTION}:reminder:1")["fields"]


@pytest.mark.parametrize("change,field,outcome", [
    ({}, "follow_through", "failed"), ({}, "follow_through", "unknown"),
    ({"item.end": "2026-11-12T14:00:00+09:00"}, "item.end", "confirmed"),
    ({"item.start": "2026-11-12T15:00:00"}, "item.start", "confirmed"),
    ({"item.end": "2026-11-13T10:00:00"}, "item.end", "confirmed"),
    ({"item.timezone": "Invalid/Zone"}, "item.timezone", "confirmed"),
    ({"item.kind": "invented"}, "item.kind", "confirmed"),
    ({"item.title": ""}, "item.title", "confirmed"),
    ({"item.extra": "unknown"}, "item.extra", "confirmed"),
    ({"extra": "unknown"}, "follow_through.extra", "confirmed"),
    ({"reminders": [{"label": "late", "due_at": "2026-11-12T16:00:00+09:00"}]}, "due_at", "confirmed"),
    ({"reminders": [{"label": "early", "due_at": "2026-10-12T14:00:00+09:00"}]}, "due_at", "confirmed"),
    ({"reminders": [{"label": "floating", "due_at": "2026-11-10T14:00:00"}]}, "due_at", "confirmed"),
    ({"reminders": [{"label": "x", "due_at": "2026-11-10T14:00:00+09:00", "x": 1}]}, "reminders", "confirmed"),
    ({"reminders": READBACK["reminders"] * 2}, "reminders", "confirmed"),
    ({"trip_id": "missing"}, "trip_id", "confirmed"),
])
def test_refusals_write_nothing(ledger, change, field, outcome):
    prepare(ledger, trip_id=None)
    value = copy.deepcopy(READBACK)
    for key, changed in change.items():
        if key.startswith("item."):
            value["item"][key.split(".")[1]] = changed
        else:
            value[key] = changed
    before = ledger.path.read_bytes()
    with pytest.raises(ValueError, match=field):
        record(ledger, value, outcome)
    assert ledger.path.read_bytes() == before
    assert not (ledger.root / "exports").exists()
    assert not any(":reminder:" in row["action_id"] for row in ledger.list("action"))


def test_different_existing_trip_refused(ledger):
    ledger.put("trip", "other-trip", {"events": []})
    prepare(ledger)
    value = {**READBACK, "trip_id": "other-trip"}
    before = ledger.path.read_bytes()
    with pytest.raises(ValueError, match="follow_through.trip_id"):
        record(ledger, value)
    assert ledger.path.read_bytes() == before
    assert not (ledger.root / "exports").exists()


@pytest.mark.parametrize("field", ["kind", "title", "start", "timezone"])
def test_required_item_fields(ledger, field):
    prepare(ledger)
    value = copy.deepcopy(READBACK)
    del value["item"][field]
    before = ledger.path.read_bytes()
    with pytest.raises(ValueError, match=f"item.{field}"):
        record(ledger, value)
    assert ledger.path.read_bytes() == before


def test_failed_transition_does_not_bookkeep(ledger):
    prepare(ledger, claim=False)
    before = ledger.path.read_bytes()
    with pytest.raises(ValueError, match="never saw the approved call"):
        record(ledger)
    assert ledger.path.read_bytes() == before
    assert not (ledger.root / "exports").exists()


@pytest.mark.parametrize("config,allowed", [
    (daily_ops(VALID_WRITE), True),
    (daily_ops(dict(VALID_WRITE, accepted=False)), False),
    (daily_ops(dict(VALID_WRITE, accepted="true")), False),
    # Accepted but rejected by daily-ops validation: no calendar IDs, or a calendar it cannot read.
    (daily_ops(dict(VALID_WRITE, calendar_ids=[])), False),
    (daily_ops(dict(VALID_WRITE, calendar_ids=["elsewhere"])), False),
    ({"calendar": {"write_scope": {"accepted": True}}}, False),
    ({"calendar": None}, False), (None, False), ("unreadable", False),
])
def test_calendar_scope_is_explicit_and_config_failure_is_safe(ledger, monkeypatch, config, allowed):
    path = ledger.root / "config-fixture.json"
    if config == "unreadable":
        path.mkdir()
    elif config is not None:
        path.write_text(json.dumps(config))
    monkeypatch.setenv("DAILY_OPS_CONFIG", str(path))
    prepare(ledger)
    result = record(ledger)["follow_through"]
    assert result["calendar_write_allowed"] is allowed
    assert result["calendar_ids"] == (["primary"] if allowed else [])
    if allowed:
        assert result["next_step"].startswith("If this booking, or the old one it replaces, is on their calendar and theirs alone to change, add nothing here. Otherwise, if the owner said yes")


def test_reminder_wakes_before_trip_starts(ledger):
    preferences(ledger, {"timezone": "UTC"})
    upsert_automation_rule(ledger, "due_source_check", {
        "kind": "due_source_check", "accepted": True, "timezone": "UTC",
        "destination": "fixture-owner", "destination_verified": True,
    })
    prepare(ledger)
    record(ledger)
    wake = cron_precheck(ledger, "due_source_check", enabled=True,
                         moment=dt.datetime.fromisoformat("2026-11-10T08:00:00+00:00"))
    assert wake["wakeAgent"] and f"{ACTION}:reminder:1" in wake["due_action_ids"]


def in_days(count):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=count)).replace(microsecond=0).isoformat()


def coming(*reminders):
    """The fixture stay, twenty days from now."""
    return {"item": {**READBACK["item"], "start": in_days(20), "end": in_days(21)}, "reminders": list(reminders)}


def test_a_future_reminder_asks_for_its_wake(ledger):
    """A stored reminder never fires by itself, so the result has to ask for the wake."""
    prepare(ledger)
    due = in_days(19)
    follow = record(ledger, coming({"label": "Too late already", "due_at": in_days(-1)}, {"label": "Leave for hotel", "due_at": due}))["follow_through"]
    identity = f"{ACTION}:reminder:2"
    assert follow["reminders"] == [f"{ACTION}:reminder:1", identity]
    [wake] = follow["wakes"]
    assert (wake["action"], wake["trigger"], wake["owner_asked"]) == ("create", {"kind": "at", "at": due}, True)
    assert f'"action_id":"{identity}"' in wake["note"] and f"its due_at is {due}" in wake["note"]
    assert "pass each entry of wakes to pulse" in follow["next_step"] and "armed: true" in follow["next_step"] and "say that the reminder is not set" in follow["next_step"]

    assert "say so if it is over 15 minutes late" in wake["note"] and "status to dismissed" in wake["note"] and "Otherwise change nothing" in wake["note"]

    # What the note asks for works, and a second wake then finds nothing to say.
    read = lambda: dispatch(ledger.root, {"operation": "context", "data": {"kind": "action", "action_id": identity}})["action"]
    assert (read()["status"], read()["fields"]["due_at"]) == ("pending", due)
    dispatch(ledger.root, {"operation": "action_upsert", "data": {"action_id": identity, "status": "dismissed"}})
    assert read()["status"] == "dismissed"
    assert record(ledger, coming({"label": "Too late already", "due_at": in_days(-1)}, {"label": "Leave for hotel", "due_at": due}))["follow_through"]["wakes"] == []


def accept_due_check(ledger):
    preferences(ledger, {"timezone": "UTC"})
    upsert_automation_rule(ledger, "due_source_check", {
        "kind": "due_source_check", "accepted": True, "timezone": "UTC",
        "destination": "fixture-owner", "destination_verified": True})


def test_an_accepted_due_check_does_not_replace_the_wake(ledger):
    """The rule is saved before its job exists, and a job can be paused or removed."""
    accept_due_check(ledger)
    prepare(ledger)
    assert len(record(ledger, coming({"label": "Leave", "due_at": in_days(19)}))["follow_through"]["wakes"]) == 1


def test_a_told_reminder_leaves_the_next_actions(ledger):
    prepare(ledger)
    record(ledger, coming({"label": "Leave", "due_at": in_days(19)}))
    identity = f"{ACTION}:reminder:1"
    listed = lambda: json.dumps(dispatch(ledger.root, {"operation": "next_action", "data": {}}))
    assert identity in listed()
    dispatch(ledger.root, {"operation": "action_upsert", "data": {"action_id": identity, "status": "dismissed"}})
    assert identity not in listed()


@pytest.mark.parametrize("status", ["dismissed", "completed"])
def test_a_told_reminder_is_not_told_again_by_a_later_due_check(ledger, status):
    prepare(ledger)
    record(ledger)
    ledger.put("action", f"{ACTION}:reminder:1", {}, status=status)
    accept_due_check(ledger)
    due = cron_precheck(ledger, "due_source_check", enabled=True, moment=dt.datetime.fromisoformat("2026-11-10T08:00:00+00:00"))
    assert f"{ACTION}:reminder:1" not in due.get("due_action_ids", [])


def test_an_ungoverned_booking_asks_for_the_same_wake(ledger):
    prepare(ledger, governed=False)
    assert len(record(ledger, coming({"label": "Leave", "due_at": in_days(19)}))["follow_through"]["wakes"]) == 1


def test_a_moved_reminder_asks_for_a_new_wake_and_a_dropped_one_for_none(ledger):
    prepare(ledger)
    first, moved = in_days(18), in_days(19)
    old = record(ledger, coming({"label": "Leave", "due_at": first}))["follow_through"]["wakes"][0]
    new = record(ledger, coming({"label": "Leave", "due_at": moved}))["follow_through"]["wakes"][0]
    stored = ledger.get("action", f"{ACTION}:reminder:1")["fields"]["due_at"]
    assert f"its due_at is {stored}," in new["note"] and f"its due_at is {stored}," not in old["note"]  # The old wake stays silent.
    dropped = record(ledger, coming())["follow_through"]
    assert dropped["wakes"] == [] and "Nothing reminds the owner yet" not in dropped["next_step"]


@pytest.mark.parametrize("told", [False, True])
def test_moving_only_the_reminder_returns_the_wake_for_its_new_time(ledger, told):
    prepare(ledger)
    old = record(ledger, coming({"label": "Cancel", "due_at": in_days(17)}, {"label": "Leave", "due_at": in_days(18)}))["follow_through"]["wakes"][1]
    row, new = f"{ACTION}:reminder:2", in_days(19)
    write = lambda **data: dispatch(ledger.root, {"operation": "action_upsert", "data": {"action_id": row, **data}})
    if told:
        assert "wakes" not in write(status="dismissed")
    result = write(fields={"due_at": new})
    assert result["status"] == "pending" and "armed: true" in result["next_step"]
    [wake] = result["wakes"]
    assert wake["trigger"] == {"kind": "at", "at": new} and wake["owner_asked"] is True and wake["title"] == old["title"]
    stored = ledger.get("action", row)["fields"]["due_at"]
    assert f"its due_at is {stored}," in wake["note"] and f"its due_at is {stored}," not in old["note"]  # The old wake stays silent.
    assert ledger.get("action", f"{ACTION}:reminder:1")["status"] == "pending"
    assert "wakes" not in write(fields={"due_at": new, "title": "Leave now"})  # Nothing moved.
    late = write(fields={"due_at": in_days(-1)})
    assert "wakes" not in late and "already passed" in late["next_step"]
    assert "wakes" not in write(fields={"due_at": in_days(20)}, status="cancelled")
    assert write(fields={"due_at": in_days(19)})["status"] == "cancelled"
    assert write(fields={"due_at": in_days(18)}, status="pending")["wakes"]


def test_a_reminder_time_without_an_offset_is_refused_before_it_is_stored(ledger):
    prepare(ledger)
    record(ledger, coming({"label": "Leave", "due_at": in_days(18)}))
    row = f"{ACTION}:reminder:1"
    before = ledger.get("action", row)
    with pytest.raises(ValueError, match="offset"):
        dispatch(ledger.root, {"operation": "action_upsert", "data": {"action_id": row, "fields": {"due_at": "2030-01-01T10:00:00"}}})
    assert ledger.get("action", row) == before


def test_an_ordinary_reminder_gets_no_booking_wake(ledger):
    dispatch(ledger.root, {"operation": "action_upsert", "data": {"action_id": "call", "action_type": "commitment", "fields": {"title": "Call", "due_at": in_days(3)}}})
    assert "wakes" not in dispatch(ledger.root, {"operation": "action_upsert", "data": {"action_id": "call", "fields": {"due_at": in_days(4)}}})


def test_without_follow_through_preserves_result_contract(ledger):
    prepare(ledger, governed=False)
    result = dispatch(ledger.root, {"operation": "action_result", "data": {
        "action_id": ACTION, "outcome": "confirmed", "proof": "Synthetic readback",
    }})
    assert result["status"] == "confirmed" and "follow_through" not in result
    assert "booked_item" not in result["fields"]
    assert ledger.get("trip", TRIP)["fields"]["events"] == [OTHER]
    assert not (ledger.root / "exports").exists()
    with pytest.raises(ValueError, match="state"):
        ledger.result(ACTION, "confirmed", "Synthetic readback")


def test_optional_readback_fields_are_not_invented(ledger):
    prepare(ledger)
    value = {"item": {k: v for k, v in READBACK["item"].items() if k in {"kind", "title", "start", "timezone"}}}
    result = record(ledger, value)
    assert result["fields"]["booked_item"] == value["item"]
    event = ledger.get("trip", TRIP)["fields"]["events"][-1]
    assert event["end"] is None and event["description"] == "Booked"
    assert "DTEND" not in Calendar.from_ical(Path(result["follow_through"]["ics_path"]).read_bytes()).walk("VEVENT")[0]


def test_follow_through_schema():
    validator = Draft7Validator(SCHEMA["parameters"])
    request = {"operation": "action_result", "data": {
        "action_id": ACTION, "outcome": "confirmed", "follow_through": READBACK,
    }}
    assert not list(validator.iter_errors(request))
    for value in ({**READBACK, "extra": True}, {**READBACK, "item": {**READBACK["item"], "extra": True}},
                  {**READBACK, "reminders": READBACK["reminders"] * 2}):
        request["data"]["follow_through"] = value
        assert list(validator.iter_errors(request))
    request["data"]["follow_through"] = READBACK
    request["data"]["outcome"] = "failed"
    assert list(validator.iter_errors(request))


def test_rerecord_keeps_handled_reminders(ledger):
    prepare(ledger)
    record(ledger)
    first, second = f"{ACTION}:reminder:1", f"{ACTION}:reminder:2"
    ledger.put("action", first, {}, status="completed")
    ledger.put("action", second, {}, status="dismissed")
    one = copy.deepcopy(READBACK)
    one["reminders"] = one["reminders"][:1]
    record(ledger, one)
    # Same time: a handled reminder is not reopened; a dropped handled one is not cancelled.
    assert ledger.get("action", first)["status"] == "completed"
    assert ledger.get("action", second)["status"] == "dismissed"
    moved = copy.deepcopy(one)
    moved["reminders"][0]["due_at"] = "2026-11-10T18:00:00+09:00"
    record(ledger, moved)
    assert ledger.get("action", first)["status"] == "pending"


def test_calendar_scope_read_from_the_profile_config(ledger, monkeypatch):
    monkeypatch.delenv("DAILY_OPS_CONFIG", raising=False)
    monkeypatch.chdir(ledger.root.parent)
    (ledger.root / "daily_ops.config.json").write_text(json.dumps(daily_ops(VALID_WRITE)), encoding="utf-8")
    prepare(ledger)
    assert record(ledger)["follow_through"]["calendar_write_allowed"] is True


def test_trip_reimport_keeps_the_booked_item(ledger):
    from personal_assistant.trips import import_trip
    prepare(ledger)
    record(ledger)
    ics = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//fixture//EN\r\nBEGIN:VEVENT\r\nUID:flight-1\r\n"
           b"DTSTAMP:20261101T000000Z\r\nDTSTART:20261112T010000Z\r\nDTEND:20261112T030000Z\r\n"
           b"SUMMARY:Fixture flight\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    import_trip(ledger, TRIP, ics, title="Fixture trip", timezone="Asia/Tokyo")
    events = ledger.get("trip", TRIP)["fields"]["events"]
    booked = [e for e in events if e.get("uid") == f"pa-booking:{ACTION}"]
    assert len(booked) == 1 and not booked[0].get("source_missing")
    assert any(e.get("uid") == "untouched" and e.get("source_missing") for e in events)


def test_fallback_trip_sticks_across_rerecords(ledger):
    ledger.put("trip", "other-trip", {"events": [], "timezone": "Asia/Tokyo"}, status="active")
    prepare(ledger, trip_id=None)
    record(ledger, dict(copy.deepcopy(READBACK), trip_id=TRIP))
    with pytest.raises(ValueError, match="recorded on"):
        record(ledger, dict(copy.deepcopy(READBACK), trip_id="other-trip"))
    assert ledger.get("trip", "other-trip")["fields"]["events"] == []
    # Omitting the trip on a later re-record keeps the booking on its trip.
    assert record(ledger)["follow_through"]["trip_note"] == f"added to {TRIP}"
    booked = [e for e in ledger.get("trip", TRIP)["fields"]["events"] if e.get("uid") == f"pa-booking:{ACTION}"]
    assert len(booked) == 1


def test_trip_event_carries_no_booking_reference(ledger):
    prepare(ledger)
    follow = record(ledger)["follow_through"]
    event = next(e for e in ledger.get("trip", TRIP)["fields"]["events"] if e.get("uid") == f"pa-booking:{ACTION}")
    assert "SYNTHETIC-123" not in json.dumps(event)
    # The owner's own booking file keeps the reference for their calendar.
    assert "SYNTHETIC-123" in Path(follow["ics_path"]).read_text()


def test_moved_booking_pauses_derived_actions(ledger):
    prepare(ledger)
    follow = record(ledger)["follow_through"]
    ledger.put("action", "fixture-derived", {"title": "Leave for the hotel", "source_record_id": follow["trip_item"],
               "source_fields": ["start"], "derived_fields": ["leave_by"], "leave_by": "x"}, status="pending")
    record(ledger)  # Same readback: nothing changed, nothing paused.
    assert ledger.get("action", "fixture-derived")["status"] == "pending"
    moved = copy.deepcopy(READBACK)
    moved["item"]["start"] = "2026-11-12T16:00:00+09:00"
    record(ledger, moved)
    derived = ledger.get("action", "fixture-derived")
    assert derived["status"] == "paused" and "leave_by" not in derived["fields"]


@pytest.mark.parametrize("status,paused", [
    ("claimed_once", False), ("provider_result", False), ("verified", False), ("reconciled", False),
    ("submitting", False), ("approval_required", True),
])
def test_moved_booking_never_pauses_an_attempted_transaction(ledger, status, paused):
    prepare(ledger)
    follow = record(ledger)["follow_through"]
    # A second booking whose time was derived from the first one's itinerary event.
    fields = {"enforcement_profile": "exact_action", "source_record_id": follow["trip_item"], "source_fields": ["start"]}
    stamp = "2026-11-09T00:00:00+00:00"
    with ledger.connect() as conn:
        conn.execute("insert into actions values(?,?,?,?,?,?,?,?)",
                     ("fixture-transfer", None, "transaction", "fixture-provider", status, json.dumps(fields), stamp, stamp))
    moved = copy.deepcopy(READBACK)
    moved["item"]["start"] = "2026-11-12T16:00:00+09:00"
    record(ledger, moved)
    assert ledger.get("action", "fixture-transfer")["status"] == ("paused" if paused else status)
    if status in {"claimed_once", "provider_result"}:
        # The attempted booking can still record its readback.
        assert ledger.result("fixture-transfer", "confirmed", "Synthetic transfer readback")["status"] == "verified"


def test_yes_in_a_new_chat_finds_a_prepared_action_with_no_trip_link(ledger):
    # s37 run 2 in the 0.28.0-rc.1 wave: the action was prepared without a trip link, a trip-filtered
    # next_action came back empty, and PA prepared a second action for the same yes.
    from personal_assistant.entry import dispatch
    summary = {"provider": "lab_booking", "final_action": "lab_booking_submit", "item": "offer-maple-1930"}
    dispatch(ledger.root, {"operation": "action_prepare", "data": {"action_id": "unlinked-booking", "summary": summary}})
    ids = lambda rows: [row["action_id"] for row in rows]
    # 0.30.0-rc.1 wave, s37 run 3: the model sent the trip filter anyway, so it no longer hides a waiting action (#315).
    by_trip = dispatch(ledger.root, {"operation": "next_action", "data": {"trip_id": TRIP}})["candidates"]
    assert ids(by_trip) == ["unlinked-booking"]
    assert by_trip[0]["trip_id"] is None and "waits for the owner's yes" in by_trip[0]["trip_filter"]
    assert "unlinked-booking" in ids(dispatch(ledger.root, {"operation": "next_action", "data": {}})["candidates"])
    listed = dispatch(ledger.root, {"operation": "next_action", "data": {"limit": 20}})
    assert "unlinked-booking" in ids(listed["candidates"])
    read = dispatch(ledger.root, {"operation": "context", "data": {"kind": "action", "action_id": "unlinked-booking"}})
    assert read["action"]["fields"]["material_summary"]["item"] == "offer-maple-1930"
    skill = (Path(__file__).parents[1] / "skills/personal-assistant/SKILL.md").read_text()
    assert "with no `trip_id`" in skill and "a trip filter still lists it, marked `trip_filter`, while it waits for the yes, for submission or for a provider outcome" in skill
    assert "read each waiting candidate (status `prepared` or `approval_required`) with `pa context` and its `action_id`" in skill
    assert "none is waiting for that same offer or item, unless its details changed" in skill


@pytest.mark.parametrize("status,listed,note", [
    ("prepared", True, "waits for the owner's yes"), ("approval_required", True, "waits for the owner's yes"),
    ("authorized", True, "already said yes"), ("approved_revision", True, "already said yes"),
    ("submitting", True, "unknown outcome"), ("claimed_once", True, "unknown outcome"),
    ("unknown", True, "unknown outcome"), ("provider_result", True, "unknown outcome"),
    ("paused", False, None), ("failed", False, None), ("verified", False, None), ("cancelled", False, None),
])
def test_trip_filter_keeps_unlinked_actions_until_their_outcome_is_known(ledger, status, listed, note):
    # #315: an unlinked action stays listed under any trip filter until its outcome is known.
    from personal_assistant.entry import dispatch
    stamp = "2026-11-09T00:00:00+00:00"
    with ledger.connect() as conn:
        conn.execute("insert into actions values(?,?,?,?,?,?,?,?)",
                     ("fixture-unlinked", None, "transaction", "fixture-provider", status, json.dumps({}), stamp, stamp))
        conn.execute("insert into actions values(?,?,?,?,?,?,?,?)",
                     ("fixture-other-trip", "trip-elsewhere", "transaction", "fixture-provider", status, json.dumps({}), stamp, stamp))
    rows = dispatch(ledger.root, {"operation": "next_action", "data": {"trip_id": TRIP, "limit": 20}})["candidates"]
    ids = [row["action_id"] for row in rows]
    assert ("fixture-unlinked" in ids) is listed
    assert "fixture-other-trip" not in ids
    for row in rows:
        assert ("trip_filter" in row) is (row["action_id"] == "fixture-unlinked")
    if listed:
        assert ids[0] == "fixture-unlinked" and note in rows[0]["trip_filter"]


def test_unlinked_waiting_row_comes_first_under_a_trip_filter(ledger):
    # Review of #315: with eight or more dated trip rows, an undated unlinked row must still reach page one.
    from personal_assistant.entry import dispatch
    stamp = "2026-11-09T00:00:00+00:00"
    with ledger.connect() as conn:
        for index in range(9):
            fields = {"due_at": f"2026-11-1{index}T09:00:00+09:00"}
            conn.execute("insert into actions values(?,?,?,?,?,?,?,?)",
                         (f"fixture-trip-{index}", TRIP, "commitment", "fixture-provider", "open",
                          json.dumps(fields), stamp, stamp))
        conn.execute("insert into actions values(?,?,?,?,?,?,?,?)",
                     ("fixture-unlinked", None, "transaction", "fixture-provider", "approval_required",
                      json.dumps({}), stamp, stamp))
    page = dispatch(ledger.root, {"operation": "next_action", "data": {"trip_id": TRIP}})
    assert page["candidates"][0]["action_id"] == "fixture-unlinked"
    assert "trip_filter" not in page["candidates"][1]


@pytest.mark.parametrize("change,told", [
    ({}, "pulse list"), ({"due_at": "2099-01-01T10:00:00"}, "no usable time"), ({"due_at": None}, "no usable time"),
    ({"due_at": "2020-01-01T10:00:00+00:00"}, None), ({"status": "dismissed"}, None), ({"reminder_kind": "other"}, None)])
def test_a_later_look_at_a_reminder_says_that_its_alarm_is_not_proven(tmp_path, change, told):
    """Asked again, PA called reminders saved although no alarm was ever set: only the first answer had said so."""
    ledger = Ledger(tmp_path)
    fields = {"title": "Leave for dinner", "due_at": "2099-01-01T10:00:00Z", "reminder_kind": "booking", "booking_action_id": "b1", **change}
    ledger.put("action", "b1:reminder:1", {k: v for k, v in fields.items() if k != "status" and v is not None},
               action_type="commitment", status=change.get("status", "pending"))
    read = lambda operation, **data: dispatch(tmp_path, {"operation": operation, "data": data})
    views = [read("context", kind="action", action_id="b1:reminder:1")["action"], read("context", kind="action")["items"][0],
             *read("next_action")["candidates"]]
    assert len(views) == (2 if change.get("status") else 3)
    for view in views:
        assert (told in view["alarm"]) if told else "alarm" not in view
    # The missing alarm can be set from the row itself, with the same request as right after the booking.
    assert [w["trigger"]["at"] for w in views[0].get("wakes", [])] == (["2099-01-01T10:00:00Z"] if told == "pulse list" else [])
    assert all("b1:reminder:1" in w["note"] and w["owner_asked"] is True for w in views[0].get("wakes", []))
    assert not {"alarm", "wakes"} & set(ledger.get("action", "b1:reminder:1")["fields"])


@pytest.mark.parametrize("booking,status,handed", [({}, "verified", 1), ({"replaced_by": "b2"}, "verified", 0), ({}, "cancelled", 0)])
def test_a_booking_that_is_off_hands_out_no_alarm(tmp_path, booking, status, handed):
    ledger = Ledger(tmp_path)
    ledger.put("action", "b1", {"title": "Dinner", **booking}, action_type="commitment", status=status)
    ledger.put("action", "b1:reminder:1", {"title": "Leave", "due_at": "2099-01-01T10:00:00Z", "reminder_kind": "booking", "booking_action_id": "b1"},
               action_type="commitment", status="pending")
    row = dispatch(tmp_path, {"operation": "context", "data": {"kind": "action", "action_id": "b1:reminder:1"}})["action"]
    assert len(row.get("wakes", [])) == handed and "pulse list" in row["alarm"]


FLIGHT_AT = "2099-03-02T14:06:00+07:00"


def flight_trip(tmp_path, title="Flight ZZ 143 AAA-BBB", kind="flight"):
    """A booked flight with a "leave" reminder, and the same flight in the trip's stored facts."""
    from personal_assistant.booking_follow_through import complete
    ledger = Ledger(tmp_path)
    ledger.put("trip", "T1", {"events": [], "timezone": "Asia/Bangkok"}, title="Trip", status="active")
    ledger.put("action", "b1", {"title": title, "verified_at": "2099-01-01T00:00:00+00:00"}, action_type="commitment", status="verified", trip_id="T1")
    complete(ledger, "b1", {"kind": kind, "title": title, "start": FLIGHT_AT, "timezone": "Asia/Bangkok", "location": "AAA"},
             [{"label": "Leave for the airport", "due_at": "2099-03-02T11:06:00+07:00"}], "T1")
    call = lambda operation, **data: dispatch(tmp_path, {"operation": operation, "data": data})
    fly = lambda leaves=FLIGHT_AT, arrives="2099-03-02T18:00:00+07:00", **more: call(
        "trip_watch_plan", action="record_facts", trip_id="T1", source="user", segments=[{
            "segment_id": "s1", "carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": leaves,
            "scheduled_arrival": arrives, "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok", **more}])
    look = lambda: call("context", kind="action", action_id="b1:reminder:1")["action"]
    return ledger, call, fly, look


@pytest.mark.parametrize("title", ["Flight ZZ 143 AAA-BBB", "Flight to Bangkok"])
@pytest.mark.parametrize("leaves,arrives", [("2099-03-02T10:06:00+07:00", "2099-03-02T14:00:00+07:00"), ("2099-03-02T20:06:00+07:00", "2099-03-02T23:59:00+07:00")])
def test_a_moved_flight_hands_out_no_alarm_for_its_old_time(tmp_path, title, leaves, arrives):
    """PA would have set "leave at 11:06" for a flight that by then had left at 10:06, and called it a reminder."""
    _, call, fly, look = flight_trip(tmp_path, title)
    assert "outdated_reminders" not in fly() and len(look()["wakes"]) == 1
    assert [item["action_id"] for item in fly(leaves, arrives)["outdated_reminders"]] == ["b1:reminder:1"]
    row = look()
    assert "wakes" not in row and "set no alarm" in row["alarm"] and "may be wrong" in row["alarm"]
    assert leaves in row["alarm"], "in the zone of the airport"
    listed = [*call("next_action")["candidates"], *call("context", kind="action")["items"]]
    assert [item["alarm"] == row["alarm"] for item in listed if item["action_id"] == "b1:reminder:1"] == [True, True]
    # Moved, or saved again with the same time because it still fits: then the alarm can be set.
    for due in ("2099-03-02T07:06:00+07:00", "2099-03-02T07:06:00+07:00"):
        call("action_upsert", action_id="b1:reminder:1", fields={"due_at": due})
        assert [wake["trigger"]["at"] for wake in look()["wakes"]] == [due]
        # Later news that leaves the departure as it is doesn't make the corrected reminder old again.
        assert "outdated_reminders" not in fly(leaves, arrives, status="delayed") and len(look()["wakes"]) == 1
    # Moved back to the first time: the reminder now has the time of the move.
    assert "outdated_reminders" in fly() and "wakes" not in look()


@pytest.mark.parametrize("how", ["facts", "entry"])
def test_a_cancelled_flight_hands_out_no_alarm(tmp_path, how):
    _, call, fly, look = flight_trip(tmp_path)
    fly()
    if how == "facts":
        assert "is off" in fly(status="cancelled")["outdated_reminders"][0]["problem"]
    else:
        call("trip_watch_plan", action="mark_entry", trip_id="T1", entry="ZZ 143", mark="cancelled", quote="it's cancelled")
    assert "wakes" not in look() and "is off" in look()["alarm"]


@pytest.mark.parametrize("title", ["Flight ZZ 143 AAA-BBB", "Flight to Bangkok", "ZZ 143 AAA-BBB, then ZZ 45 BBB-CCC"])
def test_another_flight_keeps_its_alarm(tmp_path, title):
    """The same number a day later is cancelled, the onward flight moves, and a change of a few minutes is no move."""
    _, _, fly, look = flight_trip(tmp_path, title)
    fly()
    fly("2099-03-02T14:16:00+07:00")
    fly("2099-03-03T14:06:00+07:00", "2099-03-03T18:00:00+07:00", segment_id="s3", status="cancelled")
    assert len(look()["wakes"]) == 1
    for leaves in ("2099-03-02T19:00:00+07:00", "2099-03-02T21:00:00+07:00"):
        fly(leaves, "2099-03-02T23:00:00+07:00", segment_id="s4", number="45", origin="BBB", destination="CCC")
    fly("2099-03-02T14:16:00+07:00")
    fly("2099-03-09T14:06:00+07:00", "2099-03-09T18:00:00+07:00", segment_id="s2", origin="BBB", destination="AAA", status="cancelled")
    assert len(look()["wakes"]) == 1


@pytest.mark.parametrize("kind,title", [
    ("transfer", "Car to the airport for ZZ 143"), ("restaurant", "Dinner after ZZ 143"), (None, "Taxi for ZZ 143"), (None, "Hotel Papillon")])
def test_what_is_booked_around_a_flight_keeps_its_alarm(tmp_path, kind, title):
    """The car is still booked when its flight is off; whether the owner needs it is their decision."""
    ledger, _, fly, look = flight_trip(tmp_path, title)
    if kind:
        ledger.put("action", "b1", {"booked_item": {"kind": kind, "title": title}})
    fly()
    fly(status="cancelled")
    assert len(look()["wakes"]) == 1


def test_a_cancelled_entry_and_an_odd_row_need_no_stored_flight(tmp_path):
    ledger, call, _, look = flight_trip(tmp_path)
    [event] = ledger.get("trip", "T1")["fields"]["events"]
    for odd in ({"segment_id": "odd", "carrier": "ZZ", "number": "143"}, "odd"):
        ledger.put("action", "pa:trip-facts:T1", {"segments": [odd]}, action_type="trip_facts", status="active")
        assert len(look()["wakes"]) == 1 and call("context", kind="trip", trip_id="T1")["count"] == 1
    ledger.put("trip", "T1", {"events": [{**event, "status": "CANCELLED"}]})
    assert "is off" in look()["alarm"]


@pytest.mark.parametrize("source,status", [("inbox", "cancelled"), ("user", "scheduled")])
@pytest.mark.parametrize("first", ["inbox", "user"])
def test_the_booking_mail_read_again_does_not_bring_a_cancelled_flight_back(tmp_path, first, source, status):
    _, call, _, look = flight_trip(tmp_path)
    fly = lambda **more: call("trip_watch_plan", action="record_facts", trip_id="T1", source=first, segments=[{
        "carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": FLIGHT_AT, "scheduled_arrival": "2099-03-02T18:00:00+07:00",
        "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok", **more}])
    fly()
    assert "name that event and ask" in fly(status="cancelled")["calendar"]
    again = call("trip_watch_plan", action="record_facts", trip_id="T1", source=source, segments=[{
        "carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": FLIGHT_AT, "scheduled_arrival": "2099-03-02T18:00:00+07:00",
        "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok"}])
    assert again["segments"][0]["status"] == status and ("source user" in again.get("tell_owner", "")) == (source == "inbox") and ("calendar" in again) == (source == "user")
    assert ("wakes" in look()) == (source == "user")


def test_a_ringing_alarm_reads_that_its_flight_is_off(tmp_path):
    """The wake reads the row before it speaks, also when its time has come."""
    ledger, _, fly, look = flight_trip(tmp_path)
    fly(status="cancelled")
    ledger.put("action", "b1:reminder:1", {"due_at": "2020-01-01T10:00:00+00:00"})
    assert "is off" in look()["alarm"]


def test_a_look_at_the_trip_shows_the_moved_flight_and_its_reminder(tmp_path):
    """PA told the owner the old departure and a reminder an hour after the new one: it had only read the trip's entry."""
    ledger, call, fly, _ = flight_trip(tmp_path)
    look = lambda: call("context", kind="trip", trip_id="T1")
    assert "flights" not in look()
    fly()
    fly("2099-03-02T03:06:00+00:00", "2099-03-02T07:00:00+00:00")
    [flight] = look()["flights"]
    assert (flight["flight"], flight["scheduled_departure"], flight["status"]) == ("ZZ 143", "2099-03-02T10:06:00+07:00", "scheduled")
    assert 'Moved since the booking: "Flight ZZ 143' in look()["flights_note"] and "differ" not in look()["flights_note"]
    # The entry is the newer one here (a rebooking, or a calendar read in again): PA doesn't know that, so it takes no side.
    [event] = ledger.get("trip", "T1")["fields"]["events"]
    ledger.put("trip", "T1", {"events": [{**event, "start": "2099-03-02T06:00:00+07:00"}]})
    assert 'Times differ: "Flight ZZ 143' in look()["flights_note"] and "Moved" not in look()["flights_note"] and "change no reminder" in look()["flights_note"]
    ledger.put("trip", "T1", {"events": [event]})
    ledger.put("trip", "T2", {"events": []}, title="Other", status="active")
    named = lambda trip: [item["action_id"] for item in call("next_action", trip_id=trip)["candidates"]]
    assert named("T1") == ["b1:reminder:1"] and named("T2") == []


def test_a_reminder_left_out_is_named_and_one_the_owner_cancelled_stays_off(tmp_path):
    from personal_assistant.booking_follow_through import complete
    ledger, call, _, look = flight_trip(tmp_path)
    item = {"kind": "flight", "title": "Flight ZZ 143 AAA-BBB", "start": FLIGHT_AT, "timezone": "Asia/Bangkok"}
    reminder = {"label": "Leave for the airport", "due_at": "2099-03-02T11:06:00+07:00"}
    without = complete(ledger, "b1", item, [], "T1")
    assert [row["action_id"] for row in without["dropped_reminders"]] == ["b1:reminder:1"] and "tell the owner" in without["next_step"]
    back = complete(ledger, "b1", item, [reminder], "T1")
    assert len(back["wakes"]) == 1 and look()["status"] == "pending" and "dropped_reminders" not in back
    call("action_upsert", action_id="b1:reminder:1", action_type="commitment", status="cancelled", fields={})
    again = complete(ledger, "b1", item, [reminder], "T1")
    assert again["wakes"] == [] and look()["status"] == "cancelled" and "still off: Leave for the airport" in again["next_step"]
    moved = complete(ledger, "b1", item, [{**reminder, "due_at": "2099-03-02T10:06:00+07:00"}], "T1")
    assert len(moved["wakes"]) == 1 and look()["status"] == "pending"


def test_a_reminder_corrected_under_an_older_version_stays_right_when_a_mail_repeats_the_flight(tmp_path):
    ledger, call, fly, look = flight_trip(tmp_path)
    fly()
    fly("2099-03-02T10:06:00+07:00", "2099-03-02T14:00:00+07:00")
    call("action_upsert", action_id="b1:reminder:1", action_type="commitment", status="pending", fields={"due_at": "2099-03-02T07:06:00+07:00"})
    facts = ledger.get("action", "pa:trip-facts:T1")["fields"]
    [flight] = facts["segments"]
    flight.pop("timed_at")  # As 0.38 saved it.
    ledger.put("action", "pa:trip-facts:T1", {"segments": [flight]})
    call("trip_watch_plan", action="record_facts", trip_id="T1", source="inbox", segments=[{
        "carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": "2099-03-02T10:06:00+07:00",
        "scheduled_arrival": "2099-03-02T14:00:00+07:00", "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok"}])
    assert len(look()["wakes"]) == 1


def test_reminders_are_known_by_what_they_say_not_by_their_place(tmp_path):
    from personal_assistant.booking_follow_through import complete
    ledger, call, _, look = flight_trip(tmp_path)
    item = {"kind": "flight", "title": "Flight ZZ 143 AAA-BBB", "start": FLIGHT_AT, "timezone": "Asia/Bangkok"}
    check, leave, pack = ({"label": label, "due_at": f"2099-03-02T{at}:00+07:00"} for label, at in (("Check in", "10:00"), ("Leave", "11:06"), ("Pack", "08:00")))
    record = lambda *reminders: complete(ledger, "b9", item, list(reminders), "T1")
    state = lambda: {row["fields"]["title"]: row["status"] for n in range(1, 4) if (row := ledger.get("action", f"b9:reminder:{n}"))}
    record(check, leave)
    # The first one left out: that one is named, and the other keeps its row.
    without = record(leave)
    assert [row["title"] for row in without["dropped_reminders"]] == ["Check in"] and without["reminders"] == ["b9:reminder:2"]
    assert state() == {"Check in": "cancelled", "Leave": "pending"}
    record(check, leave)
    call("action_upsert", action_id="b9:reminder:1", action_type="commitment", status="cancelled", fields={})
    # The owner took "Check in" off: another order, a new one before it, or the same moment written differently doesn't bring it back.
    for again in ((leave, check), (pack, check, leave), ({**check, "due_at": "2099-03-02T03:00:00+00:00"}, leave)):
        told = record(*again)
        assert state()["Check in"] == "cancelled" and "still off: Check in" in told["next_step"] and state()["Leave"] == "pending"
    assert len(record({**check, "due_at": "2099-03-02T09:00:00+07:00"}, leave)["wakes"]) == 2
    # All three places taken: a new one can get the place of the one left out, so only the time tells their wakes apart.
    record(pack, {**check, "due_at": "2099-03-02T09:00:00+07:00"}, leave)
    swapped = record(pack, {"label": "Taxi", "due_at": "2099-03-02T09:30:00+07:00"}, leave)
    [gone] = swapped["dropped_reminders"]
    assert gone["title"] == "Check in" and gone["action_id"] in swapped["reminders"] and "names that action_id and that due_at" in swapped["next_step"]


def test_a_reminder_put_on_again_hands_out_its_alarm_and_an_owners_no_outlives_a_readback(tmp_path):
    from personal_assistant.booking_follow_through import complete
    ledger, call, _, look = flight_trip(tmp_path)
    item = {"kind": "flight", "title": "Flight ZZ 143 AAA-BBB", "start": FLIGHT_AT, "timezone": "Asia/Bangkok"}
    reminder = {"label": "Leave for the airport", "due_at": "2099-03-02T11:06:00+07:00"}
    put = lambda status: call("action_upsert", action_id="b1:reminder:1", action_type="commitment", status=status, fields={})
    put("cancelled")
    on = put("pending")
    assert on["wakes"][0]["trigger"]["at"] == reminder["due_at"] and "pulse list" in on["next_step"]
    assert "wakes" not in put("pending")
    ledger.put("action", "b1:reminder:9", {"reminder_kind": "booking", "title": "No time"}, action_type="commitment", status="cancelled")
    assert call("action_upsert", action_id="b1:reminder:9", action_type="commitment", status="pending", fields={})["status"] == "pending"
    complete(ledger, "b1", item, [], "T1")
    put("cancelled")  # Told that it was left out, the owner says: yes, off.
    again = complete(ledger, "b1", item, [reminder], "T1")
    assert again["wakes"] == [] and look()["status"] == "cancelled"


def test_the_booking_mail_read_again_overrules_neither_the_owner_nor_an_earlier_time(tmp_path):
    ledger, call, fly, look = flight_trip(tmp_path)
    seg = {"carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": FLIGHT_AT, "scheduled_arrival": "2099-03-02T16:00:00+07:00",
           "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok"}
    mail = lambda **more: call("trip_watch_plan", action="record_facts", trip_id="T1", source="inbox", segments=[{**seg, **more}])
    mail()
    mail(status="cancelled")
    call("trip_watch_plan", action="mark_entry", trip_id="T1", entry="ZZ 143", mark="confirmed", quote="It is on again")
    assert "wakes" in look()
    mail()
    assert "wakes" in look()
    later = {"scheduled_departure": "2099-03-02T15:06:00+07:00", "scheduled_arrival": "2099-03-02T19:00:00+07:00"}
    mail(**later)
    mail(**later, status="cancelled")
    told = mail()
    assert told["segments"][0]["status"] == "cancelled" and "tell_owner" in told


def test_a_flight_that_is_on_again_names_its_silent_reminders(tmp_path):
    ledger, call, fly, look = flight_trip(tmp_path)
    put = lambda **more: call("action_upsert", action_id="b1:reminder:1", action_type="commitment", fields=more.pop("fields", {}), **more)
    mark = lambda word: call("trip_watch_plan", action="mark_entry", trip_id="T1", entry="ZZ 143", mark=word, quote="Said so")
    assert "still_off" not in mark("confirmed")
    mark("cancelled")
    put(status="cancelled")
    back = mark("confirmed")
    assert [row["action_id"] for row in back["still_off"]] == ["b1:reminder:1"] and "tell the owner" in back["next_step"]
    assert "still_off" not in mark("confirmed")
    # The same through the stored flight, back at an earlier time: the old reminder isn't armed as it was.
    seg = {"carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": FLIGHT_AT, "scheduled_arrival": "2099-03-02T16:00:00+07:00",
           "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok"}
    save = lambda source="user", **more: call("trip_watch_plan", action="record_facts", trip_id="T1", source=source, segments=[{**seg, **more}])
    save()
    save(status="cancelled")
    with pytest.raises(ValueError, match="nothing was changed. The booking for this reminder is off"):
        put(status="pending")
    early = save(scheduled_departure="2099-03-02T10:06:00+07:00", scheduled_arrival="2099-03-02T14:00:00+07:00")
    assert [row["action_id"] for row in early["still_off"]] == ["b1:reminder:1"]
    with pytest.raises(ValueError, match="nothing was changed. This flight now leaves at 2099-03-02T10:06"):
        put(status="pending")
    assert look()["status"] == "cancelled"
    assert put(status="pending", fields={"due_at": "2099-03-02T07:06:00+07:00"})["wakes"][0]["trigger"]["at"] == "2099-03-02T07:06:00+07:00"


def test_a_cancellation_mail_read_again_after_the_owners_word_is_told(tmp_path):
    ledger, call, fly, look = flight_trip(tmp_path)
    seg = {"carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": FLIGHT_AT, "scheduled_arrival": "2099-03-02T16:00:00+07:00",
           "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok"}
    mail = lambda **more: call("trip_watch_plan", action="record_facts", trip_id="T1", source="inbox", segments=[{**seg, **more}])
    mail()
    assert "tell_owner" not in mail(status="cancelled")
    call("trip_watch_plan", action="mark_entry", trip_id="T1", entry="ZZ 143", mark="confirmed", quote="It is on again")
    quiet = mail()  # The booking mail: it agrees with the owner.
    assert quiet["segments"][0]["status"] == "scheduled" and "tell_owner" not in quiet
    assert "old mail read again" in mail(status="cancelled")["tell_owner"]


def test_a_reworded_reminder_that_was_done_stays_done_and_is_named_and_old_times_are_doubted(tmp_path):
    from personal_assistant.booking_follow_through import complete
    ledger, call, fly, look = flight_trip(tmp_path)
    item = {"kind": "flight", "title": "Flight ZZ 143 AAA-BBB", "start": FLIGHT_AT, "timezone": "Asia/Bangkok"}
    at = lambda label, time: {"label": label, "due_at": f"2099-03-02T{time}:00+07:00"}
    done = lambda status: call("action_upsert", action_id="b1:reminder:2", action_type="commitment", status=status, fields={})
    record = lambda *reminders: complete(ledger, "b1", item, list(reminders), "T1")
    assert record(at("Check in", "10:00"))["reminders"] == ["b1:reminder:2"]
    done("completed")
    # Reworded or a different one? PA can't know: it doesn't ring again for something done, and says so.
    told = record(at("Bag drop", "10:00"))
    assert told["wakes"] == [] and "not set: Bag drop (b1:reminder:2, before: Check in)" in told["next_step"]
    assert done("pending")["wakes"][0]["trigger"]["at"] == "2099-03-02T10:00:00+07:00"
    done("cancelled")
    assert "before: Bag drop" in record(at("Drop the bags", "10:00"))["next_step"]
    assert "on again because the time is new: Drop the bags" in record(at("Drop the bags", "10:30"))["next_step"]
    fly()
    fly("2099-03-02T10:06:00+07:00", "2099-03-02T14:00:00+07:00")
    old = record(at("Drop the bags", "10:30"))
    assert old["wakes"] == [] and "now leaves at 2099-03-02T10:06" in old["next_step"]
    assert "now leaves at" in call("context", kind="action", action_id="b1:reminder:2")["action"]["alarm"]


def test_only_the_flight_that_is_back_names_its_reminders_however_it_was_cancelled(tmp_path):
    from personal_assistant.booking_follow_through import complete
    ledger, call, fly, look = flight_trip(tmp_path)
    put = lambda name, status, **fields: call("action_upsert", action_id=f"{name}:reminder:1", action_type="commitment", status=status, fields=fields)
    at = lambda day, time: f"2099-03-{day:02}T{time}:00+07:00"
    for name, kind, title, start in (("b2", "flight", "Flight home", at(9, "12:06")), ("b3", "flight", "Flight ZZ 143 AAA-BBB", at(9, "18:06")), ("b4", "car", "Car for ZZ 143", FLIGHT_AT)):
        ledger.put("action", name, {"title": title, "verified_at": "2099-01-01T00:00:00+00:00", "booked_item": {"kind": kind}}, action_type="commitment", status="verified", trip_id="T1")
        complete(ledger, name, {"kind": kind, "title": title, "start": start, "timezone": "Asia/Bangkok"}, [{"label": "Leave", "due_at": start.replace("T1", "T0")}], "T1")
    for name in ("b1", "b2", "b3", "b4"):
        put(name, "cancelled")
    seg = {"carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": FLIGHT_AT, "scheduled_arrival": "2099-03-02T16:00:00+07:00",
           "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok"}
    save = lambda source, **more: call("trip_watch_plan", action="record_facts", trip_id="T1", source=source, segments=[{**seg, **more}])
    named = lambda answer: [row["action_id"] for row in answer.get("still_off", [])]
    save("inbox")
    save("inbox", status="cancelled")
    # Cancelled by a mail, on again by the owner's word on the entry, which itself was never cancelled.
    [uid] = [event["uid"] for event in ledger.get("trip", "T1")["fields"]["events"] if event.get("booking_action_id") == "b1"]
    assert named(call("trip_watch_plan", action="mark_entry", trip_id="T1", entry=uid, mark="confirmed", quote="It is on")) == ["b1:reminder:1"]
    save("user", status="cancelled")
    back = save("user")
    assert named(back) == ["b1:reminder:1"] and "name them and ask" in back["tell_owner"]


def test_a_reminder_with_a_new_time_gets_no_alarm_while_its_booking_is_off(tmp_path):
    from personal_assistant.booking_follow_through import complete
    ledger, call, fly, look = flight_trip(tmp_path)
    put = lambda status, **fields: call("action_upsert", action_id="b1:reminder:1", action_type="commitment", status=status, fields=fields)
    fly()
    fly(status="cancelled")
    with pytest.raises(ValueError, match="nothing was changed.*source user"):
        put("pending", due_at="2099-03-02T10:00:00+07:00")
    put("cancelled")
    # The booking first, then the reminder: it is named as off, and its new time gets an alarm.
    back = call("trip_watch_plan", action="record_facts", trip_id="T1", source="user", segments=[{
        "carrier": "ZZ", "number": "143", "origin": "AAA", "destination": "BBB", "scheduled_departure": FLIGHT_AT, "scheduled_arrival": "2099-03-02T16:00:00+07:00",
        "origin_timezone": "Asia/Bangkok", "destination_timezone": "Asia/Bangkok"}])
    assert [row["action_id"] for row in back["still_off"]] == ["b1:reminder:1"]
    assert put("pending", due_at="2099-03-02T10:00:00+07:00")["wakes"][0]["trigger"]["at"] == "2099-03-02T10:00:00+07:00"
    put("cancelled", due_at="2099-03-02T11:06:00+07:00")
    fly("2099-03-02T10:06:00+07:00", "2099-03-02T14:00:00+07:00")
    with pytest.raises(ValueError, match="with status pending"):
        put("pending")


@pytest.mark.parametrize("label,left_out", [("Head to the airport", False), ("Leave for the airport", True)])
def test_an_old_readback_arms_no_old_time_under_another_name_or_after_it_was_left_out(tmp_path, label, left_out):
    from personal_assistant.booking_follow_through import complete
    ledger, _, fly, look = flight_trip(tmp_path)
    item = {"kind": "flight", "title": "Flight ZZ 143 AAA-BBB", "start": FLIGHT_AT, "timezone": "Asia/Bangkok"}
    fly()
    if left_out:
        complete(ledger, "b1", item, [], "T1")
    fly("2099-03-02T10:06:00+07:00", "2099-03-02T14:00:00+07:00")
    old = complete(ledger, "b1", item, [{"label": label, "due_at": "2099-03-02T11:06:00+07:00"}], "T1")
    assert old["wakes"] == [] and f"{label} (b1:reminder:1): This flight now leaves at 2099-03-02T10:06" in old["next_step"]


@pytest.mark.parametrize("owners", [False, True])
def test_a_reminder_that_went_off_with_its_booking_is_told_apart_from_one_the_owner_took_off(tmp_path, owners):
    ledger, call, fly, look = flight_trip(tmp_path)
    put = lambda status, **fields: call("action_upsert", action_id="b1:reminder:1", action_type="commitment", status=status, fields=fields)
    mark = lambda word: call("trip_watch_plan", action="mark_entry", trip_id="T1", entry="ZZ 143", mark=word, quote="Said so")
    if owners:
        put("cancelled")
    mark("cancelled")
    put("cancelled")
    put("cancelled")  # Said twice: the same.
    [off] = mark("confirmed")["still_off"]
    assert off["went_off_with_booking"] is not owners
    # "Leave it off, even if the flight is back": said while the booking is off, also after it went off by itself.
    mark("cancelled")
    put("cancelled")
    put("cancelled", auto_off=False)
    put("cancelled")
    assert mark("confirmed")["still_off"][0]["went_off_with_booking"] is False
    # On again and then taken off while the booking is on: that is the owner's word, also after the next cancellation.
    put("pending")
    put("cancelled")
    mark("cancelled")
    put("cancelled")
    assert mark("confirmed")["still_off"][0]["went_off_with_booking"] is False


@pytest.mark.parametrize("before", ["pending", "cancelled"])
def test_a_readback_with_a_new_time_sets_no_alarm_while_the_booking_is_off(tmp_path, before):
    from personal_assistant.booking_follow_through import complete
    ledger, call, fly, look = flight_trip(tmp_path)
    call("action_upsert", action_id="b1:reminder:1", action_type="commitment", status=before, fields={})
    fly()
    fly(status="cancelled")
    told = complete(ledger, "b1", {"kind": "flight", "title": "Flight ZZ 143 AAA-BBB", "start": FLIGHT_AT, "timezone": "Asia/Bangkok"},
                    [{"label": "Leave for the airport", "due_at": "2099-03-02T11:00:00+07:00"}], "T1")
    assert told["wakes"] == [] and "The booking for this reminder is off" in told["next_step"] and look()["status"] == before
