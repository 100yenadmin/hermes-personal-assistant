"""An airline moves a flight by a day or more: PA saves a second one, and asks which of the two the owner takes."""
import datetime as dt

import pytest

from personal_assistant import trip_facts as tf, trip_watch as tw, trips
from personal_assistant.booking_follow_through import complete, outdated_reminders
from personal_assistant.context import _flights
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger

NOW = dt.datetime.now(dt.timezone.utc)
at = lambda day, clock="12:00": f"{(NOW + dt.timedelta(days=20 + day)).date().isoformat()}T{clock}:00+00:00"
AGO = (NOW - dt.timedelta(days=5)).isoformat()


def leg(day, clock="12:00", number="712", route=("LIS", "OPO"), **extra):
    lands = (dt.datetime.fromisoformat(at(day, clock)) + dt.timedelta(hours=1)).isoformat()
    return {"carrier": "ZZ", "number": number, "origin": route[0], "destination": route[1], "origin_timezone": "Atlantic/Reykjavik", "destination_timezone": "Atlantic/Reykjavik",
            "scheduled_departure": at(day, clock), "scheduled_arrival": lands, **extra}


def record(root, source, *segments, **extra):
    return dispatch(root, {"operation": "trip_watch_plan", "data": {"action": "record_facts", "trip_id": "porto", "source": source, "segments": list(segments), **extra}})


@pytest.fixture
def root(tmp_path):
    ledger = Ledger(tmp_path)
    item = {"kind": "flight", "title": "Flight ZZ 712 Lisbon-Porto", "start": at(0), "end": at(0, "13:00"), "timezone": "Atlantic/Reykjavik", "location": "LIS", "reference": "MADE-UP-7"}
    ledger.put("trip", "porto", {"events": [], "timezone": "Atlantic/Reykjavik"}, title="Porto", status="active")
    ledger.put("action", "fly", {"title": item["title"], "booked_item": item}, status="confirmed", action_type="commitment", trip_id="porto")
    complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "09:00")}], "porto")
    tf.record_facts(ledger, "porto", [leg(0)], "user", observed_at=AGO)
    tw.plan(ledger, "porto", airport_lead_minutes=120, airport_transfer_minutes=30, hb2_timezone="UTC")
    return tmp_path


def questions(root):
    return _flights(Ledger(root), "porto")["flights_note"].count("is saved twice")


@pytest.mark.parametrize("day", [1, -1, 3])
def test_a_flight_moved_by_days_is_asked_about_everywhere(root, day):
    answer = record(root, "inbox", leg(day))
    first, second = sorted((0, day))
    for text in (answer["tell_owner"], tw.status(Ledger(root), "porto")["not_settled"][0], tw.departures(Ledger(root))[0]["not_settled"]):
        assert text.count("is saved twice") == 1 and text.index(at(first)[:10]) < text.index(at(second)[:10]) and "which one they take" in text
    assert questions(root) == 1 and "LIS to OPO" in _flights(Ledger(root), "porto")["flights_note"]
    assert "tell_owner" not in record(root, "inbox", leg(day))  # The same mail again: PA has said it, and goes on showing it.


def test_until_the_owner_decides_the_earlier_day_counts(root):
    record(root, "inbox", leg(-1))
    assert tw.status(Ledger(root), "porto")["leave_by"]["at"][:10] == at(-1)[:10]
    [late] = outdated_reminders(Ledger(root), "porto")
    assert "is saved twice" in late["problem"] and "too late" in late["problem"]


def test_a_later_day_leaves_the_reminder_alone_until_then(root):
    record(root, "inbox", leg(1))
    assert outdated_reminders(Ledger(root), "porto") == [] and tw.status(Ledger(root), "porto")["leave_by"]["at"][:10] == at(0)[:10]


def test_the_owner_takes_one_of_them(root):
    record(root, "inbox", leg(1))
    record(root, "user", leg(0, status="cancelled"))
    assert questions(root) == 0 and "not_settled" not in tw.status(Ledger(root), "porto")
    assert tw.status(Ledger(root), "porto")["leave_by"]["at"][:10] == at(1)[:10]
    assert [row["status"] for row in tf.facts(Ledger(root), "porto")["segments"]] == ["cancelled", "scheduled"]


def test_the_owner_takes_both(root):
    record(root, "inbox", leg(1))
    record(root, "user", leg(0, status="scheduled"), leg(1, status="scheduled"))
    assert questions(root) == 0
    record(root, "inbox", leg(1, "12:20"))  # Later news about one of them doesn't bring the question back.
    assert questions(root) == 0
    assert "separate" not in str(tf.facts(Ledger(root), "porto"))
    record(root, "inbox", leg(3))
    assert questions(root) == 1  # A third one is a new question.


@pytest.mark.parametrize("other", [
    [leg(1, route=("OPO", "LIS"), number="713"), leg(2)],  # Back in between: a commuter.
    [leg(1, number="714")], [leg(1, route=("OPO", "FAO"))], [leg(9)]])
def test_two_flights_that_make_sense_raise_no_question(root, other):
    assert "saved twice" not in str(record(root, "inbox", *other)) and questions(root) == 0


def test_a_flight_back_that_is_off_doesnt_count(root):
    record(root, "inbox", leg(1, route=("OPO", "LIS"), number="713"), leg(2))
    record(root, "user", leg(1, route=("OPO", "LIS"), number="713", status="cancelled"))
    assert questions(root) == 1


def test_a_stored_row_can_be_sent_back_as_it_is_shown(root):
    record(root, "inbox", leg(1))
    first, second = tf.facts(Ledger(root), "porto")["segments"]
    assert first["twice"]["scheduled_departure"] == second["scheduled_departure"]
    record(root, "user", {**{k: v for k, v in first.items() if k not in ("segment_id", "source", "observed_at")}, "status": "cancelled"})
    assert questions(root) == 0


def test_an_open_time_and_a_second_day_are_both_told(root):
    record(root, "inbox", leg(0, "10:00"))
    record(root, "inbox", leg(1))
    note = _flights(Ledger(root), "porto")["flights_note"]
    assert note.count("is saved twice") >= 1 and "but a newer report" in note
    assert "CANCELLED" not in trips.session_note(Ledger(root))
