"""Synthetic disruption reads; no provider, model or calendar calls."""
import datetime as dt
import json

import pytest

from personal_assistant import trip_watch
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from personal_assistant.trip_facts import record_facts
from personal_assistant.trips import add_booked_item


TRIP = "synthetic-disruption"
AT = "2026-11-10T08:00:00+00:00"
SEGMENT = {"carrier": "ZZ", "number": "101", "origin": "HND", "destination": "CTS",
           "origin_timezone": "Asia/Tokyo", "destination_timezone": "Asia/Tokyo",
           "scheduled_departure": "2026-11-10T10:00:00+00:00",
           "scheduled_arrival": "2026-11-10T12:00:00+00:00", "status": "scheduled"}
NEXT_STEP = (
    "Prepare 2 or 3 options as one approval packet. Each option names the replacement leg, what happens to each "
    "affected booking (keep, move or cancel, with its cancellation deadline) and the cost and time difference the "
    "provider pages show. Change nothing until the owner picks one option; then prepare each change as its own "
    "exact action and record each confirmed readback with action_result follow_through.")


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.delenv("TRAVEL_LEDGER_DB", raising=False)
    result = Ledger(tmp_path)
    result.put("trip", TRIP, {"events": [], "timezone": "Asia/Tokyo"}, status="active")
    return result


def flight(ledger, **changes):
    return record_facts(ledger, TRIP, [{**SEGMENT, **changes}], source="user")["segments"][0]


def booking(ledger, identity, start, title=None):
    item = {"title": title or identity, "start": start, "end": None, "timezone": "Asia/Tokyo",
            "location": "Synthetic location", "reference": "SYNTHETIC-PRIVATE-REFERENCE"}
    ledger.put("action", identity, {"booked_item": item}, trip_id=TRIP, status="confirmed")
    add_booked_item(ledger, TRIP, item, identity)


def read(ledger, **data):
    return trip_watch.dispatch(ledger, {"action": "disruption", "trip_id": TRIP, "at": AT, **data})


def rows(ledger, *, exempt_settings=False):
    """Compare full raw rows, including timestamps, JSON and StateLoop tables."""
    with ledger.connect() as conn:
        tables = [r[0] for r in conn.execute("select name from sqlite_master where type='table' order by name")]
        snapshot = {}
        for table in tables:
            values = [dict(row) for row in conn.execute(f'SELECT * FROM "{table}"')]
            if table == "actions" and exempt_settings:
                values = [row for row in values if row["action_id"] != "pa:observe-settings"]
            snapshot[table] = sorted(values, key=lambda row: json.dumps(row, sort_keys=True))
    return snapshot


@pytest.mark.parametrize("status", ["cancelled", "diverted"])
def test_cancelled_or_diverted_booking_window_and_no_references(ledger, status):
    first = flight(ledger, status=status)
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "origin": "CTS", "destination": "HND",
        "scheduled_departure": "2026-11-11T10:00:00Z", "scheduled_arrival": "2026-11-11T12:00:00Z"}], source="user")
    for identity, start in [("before", "2026-11-10T09:00:00Z"), ("at-departure", "2026-11-10T10:00:00Z"),
                            ("hotel", "2026-11-10T15:00:00Z"), ("dinner", "2026-11-10T18:00:00Z"),
                            ("at-next", "2026-11-11T10:00:00Z"), ("after-next", "2026-11-11T15:00:00Z")]:
        booking(ledger, identity, start)
    result = read(ledger)
    assert [item["booking_action_id"] for item in result["affected"]] == ["hotel", "dinner"]
    assert result["changed_legs"] == [{k: first[k] for k in ("segment_id", "origin", "destination",
        "scheduled_departure", "scheduled_arrival", "destination_timezone")} | {"reason": status}]
    for affected in result["affected"]:
        assert affected["leg"] == first["segment_id"]
        assert affected["reason"] == f"after_{status}_leg" and affected["feasibility"] is None
        assert set(affected) == {"booking_action_id", "title", "start", "end", "timezone", "location", "leg", "reason", "feasibility"}
    assert "reference" not in json.dumps(result).lower()
    assert "SYNTHETIC-PRIVATE" not in json.dumps(result)
    assert result["next_step"] == NEXT_STEP


def test_90_minute_delay_affects_dinner_but_not_later_check_in(ledger):
    flight(ledger, status="delayed", estimated_arrival="2026-11-10T13:30:00Z")
    booking(ledger, "dinner", "2026-11-10T13:00:00Z", "Synthetic dinner")
    booking(ledger, "check-in", "2026-11-10T18:00:00Z")
    result = read(ledger)
    assert result["changed_legs"][0]["delay_minutes"] == 90
    assert result["changed_legs"][0]["estimated_arrival"] == "2026-11-10T13:30:00+00:00"
    assert len(result["affected"]) == 1
    item = result["affected"][0]
    assert item["title"] == "Synthetic dinner" and item["reason"] == "unreachable"
    assert item["feasibility"]["reachable"] is False
    assert item["feasibility"]["slack_minutes"] == -135
    assert item["feasibility"]["timezone"] == "Asia/Tokyo"
    assert item["feasibility"]["basis"] == "estimated"


@pytest.mark.parametrize("minutes,changed", [(30, False), (44, False), (45, True), (90, True)])
def test_estimate_delay_threshold_without_delayed_status(ledger, minutes, changed):
    estimated = dt.datetime.fromisoformat(SEGMENT["scheduled_arrival"]) + dt.timedelta(minutes=minutes)
    flight(ledger, estimated_arrival=estimated.isoformat())
    result = read(ledger)
    assert bool(result["changed_legs"]) is changed
    if changed:
        assert result["changed_legs"][0]["reason"] == "delayed"
        assert result["changed_legs"][0]["delay_minutes"] == minutes
    else:
        assert result["next_step"] == ""


def test_delayed_status_without_estimate_preserves_unknown_delay(ledger):
    flight(ledger, status="delayed")
    assert read(ledger)["changed_legs"][0]["delay_minutes"] is None


def test_delayed_status_with_short_estimate_is_not_changed(ledger):
    flight(ledger, status="delayed", estimated_arrival="2026-11-10T12:10:00Z")
    result = read(ledger)
    assert result["changed_legs"] == [] and result["next_step"] == ""


@pytest.mark.parametrize("reason", ["delayed", "rescheduled"])
@pytest.mark.parametrize("arrival", ["13:00", "13:30"])
@pytest.mark.parametrize("following_live_leg", [False, True])
def test_missed_connection_extends_booking_window(ledger, reason, arrival, following_live_leg):
    first = flight(ledger, destination="ITM")
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "origin": "ITM",
        "scheduled_departure": "2026-11-10T13:00:00Z", "scheduled_arrival": "2026-11-10T15:00:00Z"},
        {**SEGMENT, "number": "103", "status": "cancelled",
        "scheduled_departure": "2026-11-10T17:00:00Z", "scheduled_arrival": "2026-11-10T18:00:00Z"}], source="user")
    if following_live_leg:
        record_facts(ledger, TRIP, [{**SEGMENT, "number": "104", "origin": "CTS", "destination": "HND",
            "scheduled_departure": "2026-11-11T10:00:00Z", "scheduled_arrival": "2026-11-11T12:00:00Z"}], source="user")
    trip_watch.plan(ledger, TRIP, at=AT)
    changes = ({"status": "delayed", "estimated_arrival": f"2026-11-10T{arrival}:00Z"}
               if reason == "delayed" else {"scheduled_arrival": f"2026-11-10T{arrival}:00Z"})
    flight(ledger, destination="ITM", **changes)
    booking(ledger, "before-connection", "2026-11-10T12:30:00Z")
    booking(ledger, "at-connection", "2026-11-10T13:00:00Z")
    booking(ledger, "dinner", "2026-11-10T16:00:00Z")
    booking(ledger, "late-booking", "2026-11-11T10:00:00Z")
    result = read(ledger)
    assert result["changed_legs"][0]["segment_id"] == first["segment_id"]
    assert result["changed_legs"][0]["reason"] == reason
    assert result["changed_legs"][0]["connection_at_risk"] is True
    affected = {item["booking_action_id"]: item for item in result["affected"] if item["leg"] == first["segment_id"]}
    assert affected["before-connection"]["reason"] == "unreachable"
    assert set(affected) == {"before-connection", "at-connection", "dinner"} | (
        set() if following_live_leg else {"late-booking"})
    for identity in set(affected) - {"before-connection"}:
        assert affected[identity]["reason"] == "after_missed_connection"
        assert affected[identity]["feasibility"] is None


@pytest.mark.parametrize("cancel_first", [False, True])
def test_rescheduled_baseline_matches_segment_id(ledger, cancel_first):
    first = flight(ledger, destination="ITM")
    second = {**SEGMENT, "number": "102", "origin": "ITM",
              "scheduled_departure": "2026-11-10T13:00:00Z", "scheduled_arrival": "2026-11-10T15:00:00Z"}
    record_facts(ledger, TRIP, [second], source="user")
    trip_watch.plan(ledger, TRIP, at=AT)
    if cancel_first:
        flight(ledger, destination="ITM", status="cancelled")
        record_facts(ledger, TRIP, [{**second, "scheduled_departure": "2026-11-10T16:00:00Z",
            "scheduled_arrival": "2026-11-10T18:00:00Z"}], source="user")
        identity, minutes = "ZZ102:2026-11-10", 180
    else:
        flight(ledger, destination="ITM", scheduled_departure="2026-11-10T14:00:00Z",
               scheduled_arrival="2026-11-10T16:00:00Z")
        identity, minutes = first["segment_id"], 240
    changed = {leg["segment_id"]: leg for leg in read(ledger)["changed_legs"]}
    assert changed[identity]["reason"] == "rescheduled"
    assert changed[identity]["shift_minutes"] == minutes


@pytest.mark.parametrize("field", ["facts_signature", "facts_schedule"])
def test_null_saved_baseline_is_read_cleanly(ledger, field):
    flight(ledger)
    trip_watch.plan(ledger, TRIP, at=AT)
    with ledger.connect() as conn:
        payload = json.loads(conn.execute("select payload_json from pa_events").fetchone()[0])
        payload["inputs"][field] = None
        conn.execute("update pa_events set payload_json=?", (json.dumps(payload),))
    before = rows(ledger)
    result = read(ledger)
    assert result["changed_legs"] == [] and result["next_step"] == ""
    assert rows(ledger) == before


@pytest.mark.parametrize("minutes,reason", [(30, None), (45, "rescheduled"), (50, "rescheduled"), (-50, "rescheduled")])
@pytest.mark.parametrize("field", ["scheduled_departure", "scheduled_arrival"])
def test_schedule_shift_against_saved_baseline(ledger, minutes, reason, field):
    flight(ledger)
    trip_watch.plan(ledger, TRIP, at=AT)
    shifted = dt.datetime.fromisoformat(SEGMENT[field]) + dt.timedelta(minutes=minutes)
    flight(ledger, **{field: shifted.isoformat()})
    result = read(ledger)
    if reason:
        assert result["changed_legs"][0]["reason"] == reason
        assert result["changed_legs"][0]["shift_minutes"] == abs(minutes)
    else:
        assert result["changed_legs"] == [] and result["next_step"] == ""


def test_rescheduled_leg_uses_new_arrival_for_feasibility(ledger):
    flight(ledger)
    trip_watch.plan(ledger, TRIP, at=AT)
    flight(ledger, scheduled_arrival="2026-11-10T12:50:00Z")
    booking(ledger, "dinner", "2026-11-10T14:30:00Z")
    result = read(ledger)
    assert result["changed_legs"][0]["reason"] == "rescheduled"
    assert result["affected"][0]["reason"] == "unreachable"
    assert result["affected"][0]["feasibility"]["landing_at"] == "2026-11-10T12:50:00+00:00"
    assert result["affected"][0]["feasibility"]["basis"] == "scheduled"


def test_delayed_without_estimate_uses_scheduled_feasibility_basis(ledger):
    flight(ledger, status="delayed")
    booking(ledger, "dinner", "2026-11-10T13:00:00Z")
    assert read(ledger)["affected"][0]["feasibility"]["basis"] == "scheduled"


def test_changed_signature_does_not_compare_unrelated_schedule(ledger):
    flight(ledger)
    trip_watch.plan(ledger, TRIP, at=AT)
    flight(ledger, destination="KIX", scheduled_arrival="2026-11-10T12:50:00Z")
    assert read(ledger)["changed_legs"] == []


@pytest.mark.parametrize("start,reason", [("15:29", "tight"), ("15:30", None)])
def test_tight_slack_boundary(ledger, start, reason):
    flight(ledger, estimated_arrival="2026-11-10T13:00:00Z")
    booking(ledger, "dinner", f"2026-11-10T{start}:00Z")
    result = read(ledger)
    if reason:
        assert result["affected"][0]["reason"] == reason
        assert result["affected"][0]["feasibility"]["reachable"] is True
    else:
        assert result["affected"] == []


def test_reminders_are_only_pending_booking_reminders_for_affected_items(ledger):
    flight(ledger, status="cancelled")
    booking(ledger, "hotel", "2026-11-10T15:00:00Z")
    for identity, parent, status, kind in [("hotel:reminder:1", "hotel", "pending", "booking"),
            ("hotel:reminder:2", "hotel", "completed", "booking"),
            ("other:reminder:1", "other", "pending", "booking"),
            ("ordinary", "hotel", "pending", "other")]:
        ledger.put("action", identity, {"title": "Synthetic deadline", "due_at": AT,
            "reminder_kind": kind, "booking_action_id": parent}, action_type="commitment", status=status)
    assert read(ledger)["reminders"] == [{"action_id": "hotel:reminder:1", "title": "Synthetic deadline", "due_at": AT}]


@pytest.mark.parametrize("through_entry", [False, True])
def test_full_rows_unchanged_except_wrapper_settings_snapshot(ledger, through_entry):
    flight(ledger)
    trip_watch.plan(ledger, TRIP, at=AT)
    flight(ledger, status="cancelled")
    booking(ledger, "hotel", "2026-11-10T15:00:00Z")
    ledger.put("action", "hotel:reminder:1", {"title": "Cancel by", "due_at": AT,
        "reminder_kind": "booking", "booking_action_id": "hotel"}, status="pending")
    ledger.put("action", "hotel:loop", {"loop_kind": "waiting_on_them", "next_step": "Wait"}, status="open")
    trip_watch.snapshot_settings(ledger, {"delay_minutes": 60})
    before = rows(ledger, exempt_settings=through_entry)
    if through_entry:
        result = dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {
            "action": "disruption", "trip_id": TRIP, "at": AT}}, runtime_scope={
                "session_id": "synthetic-session", "observe_settings": {"delay_minutes": 45}})
        assert ledger.get("action", "pa:observe-settings")["fields"] == {"delay_minutes": 45}
    else:
        result = read(Ledger(ledger.root, read_only=True))
    assert result["affected"] and result["reminders"]
    assert rows(ledger, exempt_settings=through_entry) == before


def test_no_facts_hint_and_default_at(ledger):
    before = rows(ledger)
    result = trip_watch.dispatch(ledger, {"action": "disruption", "trip_id": TRIP})
    assert result["changed_legs"] == result["affected"] == result["reminders"] == []
    assert "record_facts" in result["next_step"]
    assert dt.datetime.fromisoformat(result["at"]).utcoffset() is not None
    assert rows(ledger) == before


@pytest.mark.parametrize("elapsed,changed", [(360, True), (361, False)])
def test_old_landed_legs_are_ignored(ledger, elapsed, changed):
    flight(ledger, status="landed", estimated_arrival="2026-11-10T13:00:00Z")
    at = dt.datetime.fromisoformat("2026-11-10T13:00:00+00:00") + dt.timedelta(minutes=elapsed)
    assert bool(read(ledger, at=at.isoformat())["changed_legs"]) is changed


def test_later_departure_keeps_bookings_in_baseline_window(ledger):
    flight(ledger, scheduled_arrival="2026-11-10T11:00:00Z")
    trip_watch.plan(ledger, TRIP, at=AT)
    flight(ledger, scheduled_departure="2026-11-10T15:00:00Z",
           scheduled_arrival="2026-11-10T16:00:00Z")
    booking(ledger, "lunch", "2026-11-10T12:00:00Z")
    before = rows(ledger)
    result = read(ledger)
    assert result["changed_legs"][0]["reason"] == "rescheduled"
    assert [item["booking_action_id"] for item in result["affected"]] == ["lunch"]
    assert result["affected"][0]["reason"] == "unreachable"
    assert rows(ledger) == before


@pytest.mark.parametrize("estimated", [False, True])
def test_long_flight_landed_one_hour_ago_is_still_evaluated(ledger, estimated):
    # Saved baseline provides a changed schedule even without an arrival estimate.
    flight(ledger, scheduled_departure="2026-11-10T00:00:00Z",
           scheduled_arrival="2026-11-10T06:00:00Z")
    trip_watch.plan(ledger, TRIP, at="2026-11-09T20:00:00Z")
    flight(ledger, scheduled_departure="2026-11-10T00:00:00Z",
           scheduled_arrival="2026-11-10T07:00:00Z", status="landed",
           **({"estimated_arrival": "2026-11-10T07:00:00Z"} if estimated else {}))
    booking(ledger, "lunch", "2026-11-10T08:00:00Z")
    result = read(ledger)
    assert result["changed_legs"][0]["reason"] == "rescheduled"
    assert [item["booking_action_id"] for item in result["affected"]] == ["lunch"]


def test_cancelled_leg_is_not_the_next_live_boundary(ledger):
    flight(ledger, status="cancelled")
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "status": "cancelled",
        "scheduled_departure": "2026-11-10T14:00:00Z", "scheduled_arrival": "2026-11-10T16:00:00Z"}], source="user")
    booking(ledger, "hotel", "2026-11-10T18:00:00Z")
    result = read(ledger)
    assert len(result["changed_legs"]) == 2
    assert len(result["affected"]) == 2
    assert {item["leg"] for item in result["affected"]} == {leg["segment_id"] for leg in result["changed_legs"]}


def test_naive_at_is_rejected_without_writes(ledger):
    before = rows(ledger)
    with pytest.raises(ValueError, match="timezone"):
        read(ledger, at="2026-11-10T08:00:00")
    assert rows(ledger) == before


@pytest.mark.parametrize("status", ["cancelled", "diverted"])
@pytest.mark.parametrize("following_live_leg", [False, True])
def test_cancelled_or_diverted_connection_includes_downstream_dinner(ledger, status, following_live_leg):
    first = flight(ledger, destination="ITM", status=status)
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "origin": "ITM",
        "scheduled_departure": "2026-11-10T13:00:00Z",
        "scheduled_arrival": "2026-11-10T15:00:00Z"}], source="user")
    if following_live_leg:
        record_facts(ledger, TRIP, [{**SEGMENT, "number": "103", "origin": "CTS", "destination": "HND",
            "scheduled_departure": "2026-11-11T10:00:00Z",
            "scheduled_arrival": "2026-11-11T12:00:00Z"}], source="user")
    booking(ledger, "dinner", "2026-11-10T18:00:00Z")
    booking(ledger, "at-following-leg", "2026-11-11T10:00:00Z")
    before = rows(ledger)
    result = read(ledger)
    affected = {item["booking_action_id"]: item for item in result["affected"]
                if item["leg"] == first["segment_id"]}
    assert "dinner" in affected
    assert result["changed_legs"][0]["connection_at_risk"] is True
    assert affected["dinner"]["reason"] == "after_missed_connection"
    assert set(affected) == {"dinner"} | (set() if following_live_leg else {"at-following-leg"})
    assert rows(ledger) == before


def test_onward_estimated_departure_prevents_false_missed_connection(ledger):
    first = flight(ledger, destination="ITM", estimated_arrival="2026-11-10T14:00:00Z")
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "origin": "ITM",
        "scheduled_departure": "2026-11-10T13:00:00Z", "estimated_departure": "2026-11-10T15:00:00Z",
        "scheduled_arrival": "2026-11-10T16:00:00Z"}], source="user")
    booking(ledger, "dinner", "2026-11-10T18:00:00Z")
    result = read(ledger)
    assert result["changed_legs"][0]["segment_id"] == first["segment_id"]
    assert not result["changed_legs"][0].get("connection_at_risk", False)
    assert result["affected"] == []


def test_booking_before_a_late_onward_estimate_is_still_checked(ledger):
    flight(ledger, destination="ITM", estimated_arrival="2026-11-10T14:00:00Z")
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "origin": "ITM",
        "scheduled_departure": "2026-11-10T13:00:00Z", "estimated_departure": "2026-11-10T15:00:00Z",
        "scheduled_arrival": "2026-11-10T16:00:00Z"}], source="user")
    booking(ledger, "transfer", "2026-11-10T14:00:00Z")
    booking(ledger, "dinner", "2026-11-10T18:00:00Z")
    affected = {item["booking_action_id"]: item["reason"] for item in read(ledger)["affected"]}
    assert set(affected) == {"transfer"} and affected["transfer"] in {"unreachable", "tight"}

def test_concierge_disruption_trigger_includes_reschedules():
    from pathlib import Path
    skill = (Path(__file__).resolve().parents[1] / "skills/trip-concierge/SKILL.md").read_text()
    sentence = skill.split("For a flight_change whose leg ", 1)[1].split("before offering;", 1)[0]
    assert "or rescheduled by at least 45 minutes" in sentence
    assert "call `pa trip_watch_plan action=disruption trip_id=…`" in sentence


@pytest.mark.parametrize("onward", [
    {"origin": "ITM", "destination": "HND", "scheduled_departure": "2026-11-10T13:00:00Z", "scheduled_arrival": "2026-11-10T15:00:00Z"},
    {"origin": "ITM", "destination": "CTS", "scheduled_departure": "2026-11-13T13:00:00Z", "scheduled_arrival": "2026-11-13T15:00:00Z"},
])
def test_return_or_later_flight_from_the_same_airport_is_not_a_connection(ledger, onward):
    flight(ledger, destination="ITM", status="cancelled")
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", **onward}], source="user")
    booking(ledger, "home-dinner", "2026-11-14T18:00:00Z")
    result = read(ledger)
    assert "connection_at_risk" not in result["changed_legs"][0]
    assert "home-dinner" not in {item["booking_action_id"] for item in result["affected"]}


def imported(ledger, *entries):
    """Import a made-up calendar, the way an itinerary arrives. Entries are (uid, start, end, extra lines)."""
    def moment(name, value):
        return f"{name};VALUE=DATE:{value}" if len(value) == 8 else f"{name};TZID=Asia/Tokyo:{value}"
    text = "\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", *(line for uid, start, end, *extra in entries for line in (
        "BEGIN:VEVENT", f"UID:{uid}", moment("DTSTART", start), *([moment("DTEND", end)] if end else []), f"SUMMARY:{uid}", *extra,
        "END:VEVENT")), "END:VCALENDAR", ""])
    dispatch(ledger.root, {"operation": "trip_import", "data": {
        "trip_id": TRIP, "ics_text": text, "timezone": "Asia/Tokyo", "complete": True}})


@pytest.mark.parametrize("status", ["cancelled", "diverted"])
def test_an_imported_hotel_is_never_left_out(ledger, status):
    """A hotel from an itinerary has no PA booking. It used to be skipped without a word."""
    first = flight(ledger, status=status)  # 19:00 to 21:00 in Tokyo.
    booking(ledger, "dinner", "2026-11-10T13:00:00Z")
    imported(ledger, ("flight", "20261110T190000", "20261110T210000"), ("hotel", "20261110T220000", "20261112T110000"),
             ("all-day-stay", "20261110", "20261112"),
             ("early-check-in", "20261110T150000", "20261112T110000"), ("tour", "20261111T100000", "20261111T120000"),
             ("lunch-before", "20261110T120000", "20261110T130000"), ("earlier-stay", "20261108", "20261110"),
             ("called-off", "20261111T140000", "20261111T150000", "STATUS:Cancelled"))
    result = read(ledger)
    assert [item["booking_action_id"] for item in result["affected"]] == ["dinner"]
    assert {item["title"] for item in result["unlinked"]} == {"hotel", "all-day-stay", "early-check-in", "tour"}
    for item in result["unlinked"]:
        assert "booking_action_id" not in item
        assert item["leg"] == first["segment_id"] and item["reason"] == f"after_{status}_leg"
    assert result["next_step"].startswith(NEXT_STEP) and "unlinked lists trip entries PA did not book" in result["next_step"]


def test_an_imported_entry_after_the_next_flight_is_not_listed(ledger):
    flight(ledger, status="cancelled")
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "origin": "CTS", "destination": "HND",
        "scheduled_departure": "2026-11-11T10:00:00Z", "scheduled_arrival": "2026-11-11T12:00:00Z"}], source="user")
    imported(ledger, ("hotel", "20261110T220000", "20261111T110000"), ("home-dinner", "20261112T190000", "20261112T210000"),
             ("home-day", "20261112", "20261113"))
    assert [item["title"] for item in read(ledger)["unlinked"]] == ["hotel"]


def test_a_delay_lists_only_the_imported_entries_it_breaks(ledger):
    flight(ledger, status="delayed", estimated_arrival="2026-11-10T14:00:00Z")  # Lands at 23:00 in Tokyo.
    imported(ledger, ("late-dinner", "20261110T220000", "20261110T233000"), ("stay", "20261110", "20261112"),
             ("tour", "20261111T100000", "20261111T120000"))
    result = read(ledger)
    assert [(item["title"], item["reason"]) for item in result["unlinked"]] == [("late-dinner", "unreachable")]


def test_a_delay_past_midnight_breaks_the_first_night(ledger):
    flight(ledger, status="delayed", estimated_arrival="2026-11-11T11:00:00Z")  # Lands at 20:00 the next day.
    imported(ledger, ("stay", "20261110", "20261112"), ("early-check-in", "20261110T150000", "20261112T110000"),
             ("day-pass", "20261111", "20261112"), ("later-pass", "20261112", "20261113"))
    result = read(ledger)
    assert {(item["title"], item["reason"], item["feasibility"]) for item in result["unlinked"]} == {
        (title, "unreachable", None) for title in ("stay", "early-check-in", "day-pass")}


def test_a_short_delay_leaves_an_early_check_in_alone(ledger):
    flight(ledger, status="delayed", estimated_arrival="2026-11-10T13:00:00Z")
    imported(ledger, ("early-check-in", "20261110T150000", "20261112T110000"))
    assert read(ledger)["unlinked"] == []


def test_a_flight_just_after_midnight_breaks_the_stay_from_the_day_before(ledger):
    flight(ledger, status="cancelled", scheduled_departure="2026-11-10T15:30:00Z", scheduled_arrival="2026-11-10T17:00:00Z")
    imported(ledger, ("stay", "20261110", "20261112"))
    assert [item["title"] for item in read(ledger)["unlinked"]] == ["stay"]


def test_a_hotel_missing_from_a_later_import_is_listed_and_marked(ledger):
    """Importing the flight after the hotel marks the hotel as missing. That is a gap in the source, not a cancellation."""
    flight(ledger, status="cancelled")
    imported(ledger, ("hotel", "20261110T220000", "20261112T110000"))
    imported(ledger, ("tour", "20261111T100000", "20261111T120000"))
    assert {item["title"]: item.get("missing_from_latest_import") for item in read(ledger)["unlinked"]} == {"hotel": True, "tour": None}


def test_an_all_day_entry_without_an_end_lasts_one_day(ledger):
    flight(ledger, status="cancelled")
    imported(ledger, ("festival", "20261110", None))
    assert [item["title"] for item in read(ledger)["unlinked"]] == ["festival"]


def test_a_flight_moved_to_land_the_next_day_breaks_the_first_night(ledger):
    flight(ledger)
    trip_watch.dispatch(ledger, {"action": "plan", "trip_id": TRIP, "at": AT})
    flight(ledger, scheduled_departure="2026-11-10T14:30:00Z", scheduled_arrival="2026-11-10T16:30:00Z")
    imported(ledger, ("stay", "20261110", "20261112"))
    result = read(ledger)
    assert result["changed_legs"][0]["reason"] == "rescheduled"
    assert [(item["title"], item["reason"]) for item in result["unlinked"]] == [("stay", "unreachable")]


def test_a_missed_connection_breaks_the_stay_behind_it(ledger):
    flight(ledger, status="delayed", estimated_arrival="2026-11-10T14:00:00Z")
    record_facts(ledger, TRIP, [{**SEGMENT, "number": "102", "origin": "CTS", "destination": "OKA",
        "scheduled_departure": "2026-11-10T13:00:00Z", "scheduled_arrival": "2026-11-10T16:00:00Z"}], source="user")
    imported(ledger, ("stay", "20261110", "20261112"))
    assert [(item["title"], item["reason"]) for item in read(ledger)["unlinked"]] == [("stay", "after_missed_connection")]


@pytest.mark.parametrize("title", ["ZZ 101 to Sapporo", "Flight to Sapporo (ZZ101)"])
@pytest.mark.parametrize("start", ["20261110T190000", "20261110T220000"])  # As first planned, and moved by the airline.
def test_the_flights_own_calendar_entry_is_not_something_it_breaks(ledger, title, start):
    flight(ledger, status="delayed", estimated_departure="2026-11-10T13:00:00Z", estimated_arrival="2026-11-10T15:00:00Z")
    imported(ledger, (title, start, "20261111T000500"), ("ZZ 101 airport pickup", "20261110T211500", "20261110T220000"))
    assert [item["title"] for item in read(ledger)["unlinked"]] == ["ZZ 101 airport pickup"]


def test_a_booked_hotel_with_an_early_check_in_is_affected(ledger):
    """The same gap existed for hotels PA booked itself."""
    flight(ledger, status="cancelled")
    item = {"title": "hotel", "start": "2026-11-10T15:00:00+09:00", "end": "2026-11-12T11:00:00+09:00", "timezone": "Asia/Tokyo",
            "location": "Synthetic location", "reference": "SYNTHETIC-PRIVATE-REFERENCE"}
    ledger.put("action", "hotel", {"booked_item": item}, trip_id=TRIP, status="confirmed")
    add_booked_item(ledger, TRIP, item, "hotel")
    assert [entry["booking_action_id"] for entry in read(ledger)["affected"]] == ["hotel"]


def test_no_imported_entries_changes_nothing_in_the_instructions(ledger):
    flight(ledger, status="cancelled")
    booking(ledger, "dinner", "2026-11-10T13:00:00Z")
    result = read(ledger)
    assert result["unlinked"] == [] and result["next_step"] == NEXT_STEP


@pytest.mark.parametrize("hour", ["09", "11"])
def test_a_moved_flight_then_cancelled_does_not_list_its_own_old_entry(ledger, hour):
    """The calendar can still show the time from before the airline moved it."""
    flight(ledger)
    trip_watch.plan(ledger, TRIP, at=AT)
    flight(ledger, scheduled_departure=f"2026-11-10T{hour}:00:00Z", status="cancelled")
    imported(ledger, ("ZZ 101 to Sapporo", "20261110T190000", "20261110T210000"), ("hotel", "20261110T220000", "20261112T110000"))
    assert [item["title"] for item in read(ledger)["unlinked"]] == ["hotel"]


def test_an_all_day_entry_for_the_cancelled_flight_is_not_listed_as_affected(ledger):
    flight(ledger, status="cancelled")
    imported(ledger, ("ZZ 101 to Sapporo", "20261110", "20261111"), ("Fly home (ZZ 101 ZZ 45)", "20261110", "20261111"), ("hotel", "20261110T220000", "20261112T110000"))
    assert {item["title"] for item in read(ledger)["unlinked"]} == {"Fly home (ZZ 101 ZZ 45)", "hotel"}


def test_only_the_flight_itself_is_left_out_at_its_departure(ledger):
    flight(ledger, status="cancelled")  # 19:00 in Tokyo.
    imported(ledger, ("ZZ101便", "20261110T190000", "20261110T210000"), ("Hotel for ZZ 101", "20261110T190000", "20261111T110000"))
    assert [item["title"] for item in read(ledger)["unlinked"]] == ["Hotel for ZZ 101"]
