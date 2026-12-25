"""The trip's status names the booking reminders, so that nobody tells the owner that none is set."""
import datetime as dt

import pytest

from personal_assistant import trip_watch as tw
from personal_assistant.booking_follow_through import complete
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
    assert "pulse list" in told["booking_reminders_note"]
    tw.plan(Ledger(root), "porto", departure_at=at(20, "12:00"), arrival_at=at(20, "13:00"), airport_lead_minutes=120, hb2_timezone="UTC")
    assert status(root)["status"] == "planned"
    assert len(status(root)["booking_reminders"]) == 2


def test_past_and_cancelled_ones_are_left_out(root):
    [first, second] = status(root)["booking_reminders"]
    assert [row["action_id"] for row in status(root, at=at(20, "08:00"))["booking_reminders"]] == [second["action_id"]]
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": second["action_id"], "action_type": "commitment", "status": "cancelled", "fields": {}}})
    assert [row["action_id"] for row in status(root)["booking_reminders"]] == [first["action_id"]]


def test_a_trip_without_any_stays_as_it_was(tmp_path):
    Ledger(tmp_path).put("trip", "porto", {"events": []}, title="Porto", status="active")
    assert "booking_reminders" not in status(tmp_path)
