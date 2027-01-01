"""A flight that was moved to another day is delayed by hours, or cancelled and on again: its alarm rings, or PA says that none is set (#501)."""
import pytest

from personal_assistant import booking_follow_through as bft, trips
from personal_assistant.context import _flights
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from test_trip_alarm_for_the_kept_time import _ringing, clock, finish, status  # noqa: F401  (fixtures)
from test_trip_late_news import only_to_tell
from test_trip_saved_twice import at, leg, move, problems, record, reminder, root  # noqa: F401


@pytest.fixture
def moved(root, clock):  # noqa: F811
    """Booked for day 0 at 12:00. The airline moved it to day 2, the owner took that day, and the alarm is set for 09:00 then."""
    clock(at(-3))
    record(root, "inbox", leg(2))
    record(root, "user", leg(0, status="cancelled"), leg(2))
    move(root, at(2, "09:00"))
    assert problems(root) == [] and reminder(root)["for_departure"] == [at(2)]
    return root


@pytest.mark.parametrize("source", ["inbox", "user"])
@pytest.mark.parametrize("now", [(-1, "12:00"), (2, "09:30")])
def test_a_cancelled_and_on_again(moved, clock, source, now):  # noqa: F811
    clock(at(-2)), record(moved, source, leg(2, status="cancelled")), finish(moved, "cancelled")
    clock(at(*now))
    told = record(moved, "user", leg(2, "16:00") if now[0] == 2 else leg(2))
    [off] = told["still_off"]
    assert off["action_id"] == "fly:reminder:1" and off["went_off_with_booking"] is True
    assert off["fits_now"] == (at(2, "13:00") if now[0] == 2 else at(2, "09:00"))
    assert move(moved, off["fits_now"])["wakes"] and problems(moved) == []


@pytest.mark.parametrize("later", ["14:00", "14:30", "15:00", "16:00", "20:00"])
@pytest.mark.parametrize("decided", [False, True])
def test_b_delayed_by_hours(moved, clock, later, decided):  # noqa: F811
    clock(at(2, "06:00")), record(moved, "inbox", leg(2, later))
    clock(at(2, "09:00"))
    told = finish(moved)
    hour = f"{int(later[:2]) - 3:02}{later[2:]}"
    assert at(2, later) in told["next_step"] and at(2, hour) in told["next_step"]
    assert move(moved, at(2, hour))["wakes"] and problems(moved) == []
    if decided:
        record(moved, "user", leg(2, later))
    clock(at(2, hour))
    assert problems(moved) == [] and Ledger(moved).get("action", "fly:reminder:1")["status"] == "pending"
    assert "next_step" not in finish(moved) and problems(moved) == []


@pytest.mark.parametrize("gap", ["12:00", "12:10", "11:50"])
def test_c_on_again_close_to_a_time_it_has_rung_for(root, clock, gap):  # noqa: F811
    clock(at(0, "09:00")), finish(root)
    clock(at(0, "09:10")), record(root, "inbox", leg(0, status="cancelled"))
    clock(at(0, "09:20")), record(root, "user", leg(0, gap))
    clock(at(0, "09:30")), record(root, "inbox", leg(0, "17:00"))
    assert [text for text in problems(root) if at(0, "17:00") in text and at(0, "14:00") in text]


@pytest.mark.parametrize("before", ["later alarm", "repeat", "neither"])
@pytest.mark.parametrize("wanted", [True, False])
def test_c_the_reminder_went_off_with_the_flight(root, clock, before, wanted):  # noqa: F811  # Story 248
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "13:00")), record(root, "inbox", leg(0, "11:50")), move(root, at(0, "08:50"))
    clock(at(0, "08:50")), finish(root)
    if before != "neither":
        move(root, at(0, "10:00") if before == "later alarm" else at(0, "09:11"))
    clock(at(0, "08:55")), record(root, "user", leg(0, status="cancelled"))
    if before != "neither":
        finish(root, "cancelled")
    if not wanted:
        dispatch(root, {"operation": "action_upsert", "data": {"action_id": "fly:reminder:1", "action_type": "commitment", "status": "cancelled", "fields": {"auto_off": False}}})
    assert problems(root) == []
    clock(at(0, "10:05")), record(root, "user", leg(0))
    clock(at(0, "10:07")), record(root, "inbox", leg(0, "13:30"))
    named = [text for text in problems(root) if at(0, "13:30") in text and at(0, "10:30") in text]
    assert bool(named) is wanted  # Only what the owner wanted off stays off.
    if wanted:
        assert move(root, at(0, "10:30"))["wakes"] and problems(root) == []


@pytest.mark.parametrize("now, again, leaves, rings", [("09:50", "12:30", "18:00", "15:00"), ("08:00", "11:00", "18:00", "15:00"), ("07:05", "14:00", "22:00", "19:00")])
def test_d_put_off_for_hours(root, clock, now, again, leaves, rings):  # noqa: F811
    clock(at(-1, "20:00")), record(root, "user", leg(0, leaves)), move(root, at(0, rings))
    record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    clock(at(0, now)), move(root, at(0, again)), clock(at(0, again))
    assert at(0, leaves) in (finish(root).get("next_step") or "") and at(0, rings) in problems(root)[0]


@pytest.mark.parametrize("again", ["07:12", None])
@pytest.mark.parametrize("right", [None, "09:30", "12:00"])
def test_e_told_now_for_one_departure_and_an_alarm_for_the_next(root, clock, again, right):  # noqa: F811  # Story 46
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "09:00")), move(root, at(0, "06:00")), clock(at(0, "06:00"))
    if again:
        finish(root), move(root, at(0, again)), clock(at(0, "06:39"))
    record(root, "inbox", leg(0, "09:30"))
    clock(at(0, again or "06:45"))
    told = finish(root)["next_step"]
    assert at(0, "09:30") in told and "tell the owner now" in told and at(0, "12:00") in told and at(0, "09:00") in told
    [doubt] = problems(root)
    assert at(0, "12:00") in doubt and at(0, "09:00") in doubt and at(0, "09:30") in doubt  # Said until it is settled: nobody knows whether the owner has heard it.
    assert move(root, at(0, "09:00"))["wakes"] and only_to_tell(root) and at(0, "09:30") in problems(root)[0]
    if right:
        record(root, "user", leg(0, right))
        assert problems(root) == []  # The owner has said so, and the alarm at 09:00 still rings before it.
    clock(at(0, "09:00"))  # Also for 09:30: PA only asked for the owner to be told of that one, so the alarm rings once more.
    assert only_to_tell(root) and "next_step" not in finish(root) and problems(root) == []


def test_the_alarm_that_went_off_gives_the_time_to_spare(root, clock):  # noqa: F811  # Review 1
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "06:00")), clock(at(0, "06:00")), finish(root)
    move(root, at(0, "10:30")), clock(at(0, "07:30")), record(root, "user", leg(0, status="cancelled")), finish(root, "cancelled")
    clock(at(0, "08:30"))
    [off] = record(root, "user", leg(0))["still_off"]
    assert off["fits_now"] == at(0, "10:30")
    assert all(at(0, "10:30") in text and "tell the owner now" not in text for text in problems(root))
    assert move(root, at(0, "10:30"))["wakes"] and problems(root) == []


def test_an_alarm_for_the_new_day_isnt_a_repeat(root, clock):  # noqa: F811  # Review 2
    clock(at(-3)), record(root, "inbox", leg(-1)), move(root, at(-1, "09:00")), clock(at(-1, "09:00")), finish(root)
    clock(at(-1, "09:05")), record(root, "user", leg(-1, status="cancelled"), leg(0))
    move(root, at(0, "06:00"))
    assert "snoozed" not in reminder(root) and problems(root) == []
    clock(at(0, "06:00"))
    assert "next_step" not in finish(root) and problems(root) == []


def test_a_decided_flight_gets_the_alarm_the_owner_wants(root, clock):  # noqa: F811  # Review 2
    clock(at(-1, "20:00")), record(root, "user", leg(0, "18:00")), move(root, at(0, "15:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00"))
    clock(at(0, "07:00")), finish(root), clock(at(0, "07:05")), record(root, "user", leg(0, "18:00")), move(root, at(0, "12:30"))
    clock(at(0, "12:30"))
    assert "next_step" not in finish(root) and problems(root) == []


def test_a_reminder_that_a_readback_left_out_stays_out(root, clock):  # noqa: F811  # Review 3
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root), move(root, at(0, "09:00"))
    ledger = Ledger(root)
    bft.complete(ledger, "fly", ledger.get("action", "fly")["fields"]["booked_item"], [], "porto")
    assert problems(root) == [] and not status(root).get("booking_reminders")


def test_c_is_named_in_the_status_and_in_a_new_chat(root, clock):  # noqa: F811  # Review 5
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "11:50")), move(root, at(0, "08:50")), clock(at(0, "08:50")), finish(root), move(root, at(0, "09:11"))
    clock(at(0, "08:55")), record(root, "user", leg(0, status="cancelled")), finish(root, "cancelled")
    clock(at(0, "10:05")), record(root, "user", leg(0)), record(root, "inbox", leg(0, "13:30"))
    [row] = status(root)["booking_reminders"]
    assert at(0, "13:30") in row["problem"] and "NO ALARM SET" in trips.session_note(Ledger(root))


def test_a_flight_back_that_has_left_still_counts(root, clock):  # noqa: F811  # Review 4
    clock(at(0, "09:30")), record(root, "inbox", leg(0, "20:00")), record(root, "user", leg(0, "15:00", number="713", route=("OPO", "LIS")), leg(3))
    clock(at(0, "16:00"))
    assert "is saved twice" not in _flights(Ledger(root), "porto").get("flights_note", "")


@pytest.mark.parametrize("decided", [True, False])
@pytest.mark.parametrize("again", [(0, "20:00"), (1, "09:00")])
def test_again_tonight_isnt_the_alarm_for_a_flight_days_later(root, clock, decided, again):  # noqa: F811  # Review 6
    clock(at(-1, "20:00")), record(root, "inbox", leg(3)), clock(at(0, "09:00")), finish(root)
    clock(at(0, "09:05"))
    if decided:
        record(root, "user", leg(0, status="cancelled"), leg(3))
    move(root, at(*again)), clock(at(*again))
    assert at(3) in finish(root)["next_step"] and at(3, "09:00") in problems(root)[0]


def test_again_soon_after_the_owner_has_decided(root, clock):  # noqa: F811  # Review 6
    clock(at(-1, "20:00")), record(root, "user", leg(0, "18:00")), move(root, at(0, "15:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00"))
    clock(at(0, "07:00")), finish(root), clock(at(0, "07:30")), record(root, "user", leg(0, "18:00")), move(root, at(0, "11:00"))
    clock(at(0, "11:00"))
    assert at(0, "15:00") in finish(root)["next_step"]


def test_a_reminder_left_out_by_mistake_comes_back(root, clock):  # noqa: F811  # Review 7
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root), move(root, at(0, "09:00"))
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    bft.complete(ledger, "fly", item, [], "porto")
    assert problems(root) == []
    told = bft.complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "09:00")}], "porto")
    row = ledger.get("action", "fly:reminder:1")
    assert row["status"] == "pending" and told["wakes"] and problems(root) == [] and not {"auto_off", "left_out"} & set(row["fields"])


def test_left_out_once_doesnt_silence_it_for_good(root, clock):  # noqa: F811  # Review 7
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root), move(root, at(0, "09:00"))
    ledger = Ledger(root)
    bft.complete(ledger, "fly", ledger.get("action", "fly")["fields"]["booked_item"], [], "porto")
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": "fly:reminder:1", "action_type": "commitment", "status": "pending", "fields": {"due_at": at(0, "09:00")}}})
    clock(at(0, "07:30")), record(root, "user", leg(0, status="cancelled")), finish(root, "cancelled"), clock(at(0, "08:00")), record(root, "user", leg(0))
    assert at(0, "09:00") in problems(root)[0]


@pytest.mark.parametrize("decided", [True, False])
@pytest.mark.parametrize("time", ["07:00", "09:00", "20:00"])
def test_again_on_the_day_before_isnt_the_alarm_itself(root, clock, decided, time):  # noqa: F811  # Review 9
    clock(at(-1, "20:00")), record(root, "inbox", leg(3)), clock(at(0, "09:00")), finish(root)
    clock(at(0, "09:05"))
    if decided:
        record(root, "user", leg(0, status="cancelled"), leg(3))
    move(root, at(2, time)), clock(at(2, time))
    assert at(3) in finish(root)["next_step"] and at(3, "09:00") in problems(root)[0]


@pytest.mark.parametrize("auto_off", [None, True, False])
def test_the_mark_for_left_out_goes_when_it_is_set_again(root, clock, auto_off):  # noqa: F811  # Review 10
    ledger = Ledger(root)
    bft.complete(ledger, "fly", ledger.get("action", "fly")["fields"]["booked_item"], [], "porto")
    assert reminder(root)["left_out"] is True
    fields = {"due_at": at(0, "09:00"), **({} if auto_off is None else {"auto_off": auto_off})}
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": "fly:reminder:1", "action_type": "commitment", "status": "pending", "fields": fields}})
    assert "left_out" not in reminder(root)


@pytest.mark.parametrize("decided", [True, False])
@pytest.mark.parametrize("day", [1, 3])
@pytest.mark.parametrize("time", ["21:30", "22:00", "23:00"])
def test_again_late_the_evening_before_isnt_the_alarm_itself(root, clock, decided, day, time):  # noqa: F811  # Review 12
    clock(at(-1, "20:00")), record(root, "inbox", leg(day)), clock(at(0, "09:00")), finish(root)
    clock(at(0, "09:05"))
    if decided:
        record(root, "user", leg(0, status="cancelled"), leg(day))
    move(root, at(day - 1, time)), clock(at(day - 1, time))
    assert at(day) in finish(root)["next_step"] and at(day, "09:00") in problems(root)[0]
