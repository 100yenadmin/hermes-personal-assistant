"""The early alarm has rung for a reported departure and is done. If the later one is right after all, or nobody answers, PA says that nothing is set for it."""
import datetime as dt

import pytest

from personal_assistant.context import _flights
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from test_trip_saved_twice import at, leg, lines, move, problems, record, reminder, root  # noqa: F401  (root is the fixture)


def finish(root, status="dismissed"):
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    return dispatch(root, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "status": status, "fields": {}}})


@pytest.fixture
def early(root):  # noqa: F811
    """Saved for 12:00, a mail says 10:00, and the reminder was moved to 07:00 for that."""
    record(root, "inbox", leg(0, "10:00"))
    move(root, at(0, "07:00"))
    assert problems(root) == []
    return root


def status(root):  # noqa: F811
    return dispatch(root, {"operation": "trip_watch_plan", "data": {"action": "status", "trip_id": "porto"}})


def test_when_it_is_done_the_answer_names_the_later_departure(early):
    told = finish(early)["next_step"]
    assert at(0, "12:00") in told and at(0, "09:00") in told and "no alarm is set for that" in told


@pytest.mark.parametrize("answers", [True, False])
def test_it_is_said_until_it_is_set_again(early, answers):
    finish(early)
    if answers:
        told = record(early, "user", leg(0))
        assert at(0, "09:00") in told["outdated_reminders"][0]["problem"]
    [row] = status(early)["booking_reminders"]
    assert row["done"] is True and at(0, "12:00") in row["problem"]
    assert "no alarm is set for that" in _flights(Ledger(early), "porto")["flights_note"]
    told = move(early, at(0, "09:00"))
    assert told["wakes"][0]["trigger"]["at"] == at(0, "09:00")  # Also while 10:00 is still open: it has rung for that.
    assert problems(early) == [] and "no alarm is set" not in _flights(Ledger(early), "porto")["flights_note"]


def test_a_still_earlier_report_doubts_it_again(early):
    finish(early), move(early, at(0, "09:00"))
    record(early, "inbox", leg(0, "08:30"))
    [doubt] = problems(early)
    assert "08:30" in doubt


def test_nothing_is_said_if_the_early_departure_was_right(early):
    record(early, "user", leg(0, "10:00"))
    assert "next_step" not in finish(early) and problems(early) == []


def test_nothing_is_said_about_an_ordinary_reminder(root):  # noqa: F811
    assert "next_step" not in finish(root) and problems(root) == [] and "booking_reminders" not in status(root)


def test_a_later_report_alone_counts_too(root):  # noqa: F811
    record(root, "inbox", leg(0, "15:00"))
    told = finish(root)["next_step"]
    assert at(0, "15:00") in told and at(0, "12:00") in told


def test_the_other_open_day_counts_too(root):  # noqa: F811
    record(root, "inbox", leg(-1))
    move(root, at(-1, "09:00"))
    told = finish(root)["next_step"]
    assert at(0, "12:00") in told and at(0, "09:00") in told
    record(root, "user", leg(0, status="cancelled"))
    assert problems(root) == []


def test_a_cancelled_reminder_stays_off(early):
    assert "next_step" not in finish(early, "cancelled") and problems(early) == []


def test_abroad_the_leave_line_shows_the_airports_clock(root):  # noqa: F811
    from personal_assistant.daily_ops.trip_context import leave_by_alerts
    row = {"trip_id": "porto", "departure_at": at(0), "reported_departure_at": at(0, "10:00"), "leave_by_at": at(0, "07:30"), "carrier": "ZZ", "number": "712", "timezone": "Europe/London"}
    event = {"id": "e", "summary": "Flight ZZ 712", "start": {"dateTime": at(0)}, "end": {"dateTime": at(0, "13:00")}}
    now = dt.datetime.fromisoformat(at(0, "07:10"))
    told = lambda zone: leave_by_alerts({"timezone": zone, "travel": {"leave_by": True}}, [event], now, lambda *a: None, departures=[row])[0]["line"]
    assert "saved 12:00, newer report 10:00" in told("Asia/Bangkok") and "leave-by 07:30" in told("Asia/Bangkok") and told("Asia/Bangkok").endswith("London time")
    assert "London time" not in told("Europe/London")


def test_the_plan_passes_the_airports_zone(root):  # noqa: F811
    from personal_assistant import trip_watch as tw
    assert tw.departures(Ledger(root))[0]["timezone"] == "Atlantic/Reykjavik" and lines(root, at(0, "09:00"), ("Flight ZZ 712", at(0)))
