"""A flight that was moved to another day is delayed by hours, or cancelled and on again: its alarm rings, or PA says that none is set (#501)."""
import pytest

from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from test_trip_alarm_for_the_kept_time import _ringing, clock, finish, status  # noqa: F401  (fixtures)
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
    assert at(0, "12:00") in doubt and at(0, "09:00") in doubt and at(0, "09:30") not in doubt  # Said once; the owner has been told.
    assert move(root, at(0, "09:00"))["wakes"] and problems(root) == []
    if right:
        record(root, "user", leg(0, right))
        assert ("already rung" in problems(root)[0]) if right == "09:30" else problems(root) == []
    if right != "09:30":
        clock(at(0, "09:00"))
        assert "next_step" not in finish(root) and problems(root) == []
