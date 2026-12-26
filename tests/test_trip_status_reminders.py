"""The trip's status names the booking reminders, so that nobody tells the owner that none is set."""
import datetime as dt

import pytest

from personal_assistant import trip_watch as tw
from personal_assistant.booking_follow_through import complete
from personal_assistant.context import ALARM
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger

at = lambda days, clock: f"{(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).date().isoformat()}T{clock}:00+00:00"


@pytest.fixture
def root(tmp_path):
    ledger = Ledger(tmp_path)
    item = {"kind": "flight", "title": "Flight ZZ 712 Lisbon-Porto", "start": at(20, "12:00"), "end": at(20, "13:00"), "timezone": "UTC", "location": "LIS", "reference": "MADE-UP-7"}
    ledger.put("trip", "porto", {"events": [], "timezone": "UTC"}, title="Porto", status="active")
    ledger.put("action", "fly", {"title": item["title"], "booked_item": item}, status="confirmed", action_type="commitment", trip_id="porto")
    complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(20, "09:30")}, {"label": "Check in", "due_at": at(19, "12:00")}], "porto")
    return tmp_path


def status(root, **data):
    return dispatch(root, {"operation": "trip_watch_plan", "data": {"action": "status", "trip_id": "porto", **data}})


def test_the_status_names_the_reminders_that_are_still_to_ring(root):
    told = status(root)
    assert told["planned"] is False and [row["due_at"] for row in told["booking_reminders"]] == [at(19, "12:00"), at(20, "09:30")]
    assert ALARM in told["booking_reminders_note"] and not any("problem" in row or "already_due" in row for row in told["booking_reminders"])
    tw.plan(Ledger(root), "porto", departure_at=at(20, "12:00"), arrival_at=at(20, "13:00"), airport_lead_minutes=120, hb2_timezone="UTC")
    assert status(root)["status"] == "planned"
    assert len(status(root)["booking_reminders"]) == 2


def test_past_and_cancelled_ones_are_left_out(root):
    [first, second] = status(root)["booking_reminders"]
    assert [row["action_id"] for row in status(root, at=at(20, "08:00"))["booking_reminders"]] == [second["action_id"]]
    [due] = status(root, at=at(20, "10:00"))["booking_reminders"]  # A held wake may still be to come.
    assert due["already_due"] is True and "booking_reminders" not in status(root, at=at(20, "12:40"))
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": second["action_id"], "action_type": "commitment", "status": "cancelled", "fields": {}}})
    assert [row["action_id"] for row in status(root)["booking_reminders"]] == [first["action_id"]]


@pytest.mark.parametrize("news", [{"scheduled_departure": at(20, "09:00"), "scheduled_arrival": at(20, "10:00")}, {"status": "cancelled"}])
def test_one_whose_flight_moved_or_is_off_carries_its_problem(root, news):
    flight = {"carrier": "ZZ", "number": "712", "origin": "LIS", "destination": "OPO", "origin_timezone": "UTC", "destination_timezone": "UTC", "scheduled_departure": at(20, "12:00"), "scheduled_arrival": at(20, "13:00")}
    for segment in (flight, {**flight, **news}):
        told = dispatch(root, {"operation": "trip_watch_plan", "data": {"action": "record_facts", "trip_id": "porto", "source": "user", "segments": [segment]}})
    assert {row["action_id"]: row["problem"] for row in told["outdated_reminders"]} == {row["action_id"]: row["problem"] for row in status(root)["booking_reminders"]}


def test_a_booking_that_came_back_through_the_calendar_keeps_its_reminders(root):
    ledger = Ledger(root)
    events = [{k: v for k, v in event.items() if k != "booking_action_id"} for event in ledger.get("trip", "porto")["fields"]["events"]]
    ledger.put("trip", "porto", {"events": events}, title="Porto", status="active")
    ledger.put("trip", "rome", {"events": []}, title="Rome", status="active")
    assert len(status(root)["booking_reminders"]) == 2 and "booking_reminders" not in status(root, trip_id="rome")


def test_a_damaged_row_elsewhere_doesnt_stop_the_status(root):
    ledger = Ledger(root)
    ledger.put("action", "odd", {"title": "x"}, status="pending", action_type="note")
    with ledger.connect() as conn:
        conn.execute("update actions set fields_json='[]' where action_id='odd'")
    assert len(status(root)["booking_reminders"]) == 2


def test_a_trip_without_any_stays_as_it_was(tmp_path):
    Ledger(tmp_path).put("trip", "porto", {"events": []}, title="Porto", status="active")
    assert "booking_reminders" not in status(tmp_path)
