"""News that comes after the time at which the reminder should have rung (#495)."""
import pytest

from personal_assistant.context import _flights
from personal_assistant.state import Ledger
from test_trip_alarm_for_the_kept_time import _ringing, clock, finish, status  # noqa: F401  (fixtures)
from test_trip_saved_twice import at, leg, move, problems, record, reminder, root  # noqa: F401


@pytest.fixture
def late(root, clock):  # noqa: F811
    """Saved for 12:00, the alarm is set for 09:00. At 08:20 a mail says 10:00, for which it should have rung at 07:00."""
    clock(at(0, "08:20"))
    record(root, "inbox", leg(0, "10:00"))
    return root


def test_a_time_that_has_passed_doesnt_replace_the_alarm(late, clock):  # noqa: F811
    assert "10:00" in problems(late)[0]
    told = move(late, at(0, "07:00"))
    assert reminder(late)["due_at"] == at(0, "09:00") and told["status"] == "pending" and "wakes" not in told
    for word in ("tell the owner now", at(0, "07:00"), at(0, "10:00"), at(0, "09:00"), at(0, "12:00")):
        assert word in told["next_step"]
    assert problems(late) == [] and "no alarm is set" not in _flights(Ledger(late), "porto")["flights_note"]
    clock(at(0, "09:00"))
    assert "next_step" not in finish(late) and problems(late) == []


@pytest.mark.parametrize("right", ["10:00", "12:00"])
def test_the_owner_decides_after_that(late, clock, right):  # noqa: F811
    move(late, at(0, "07:00")), clock(at(0, "08:30"))
    record(late, "user", leg(0, right))
    if right == "12:00":
        assert problems(late) == [] and reminder(late)["due_at"] == at(0, "09:00")
    else:  # The owner has been told; the alarm for 12:00 has nothing left to say.
        assert "already rung" in problems(late)[0]


def test_the_same_mail_again_doesnt_start_it_all_over(late):
    move(late, at(0, "07:00"))
    assert "tell_owner" not in record(late, "inbox", leg(0, "10:00")) or problems(late) == []
    assert problems(late) == [] and reminder(late)["due_at"] == at(0, "09:00")


def test_a_still_earlier_time_that_has_passed_too(late, clock):  # noqa: F811
    move(late, at(0, "07:00")), clock(at(0, "08:25"))
    record(late, "inbox", leg(0, "09:40"))
    assert "09:40" in " ".join(problems(late))
    move(late, at(0, "06:40"))
    assert reminder(late)["due_at"] == at(0, "09:00") and problems(late) == []


def test_the_next_days_alarm_stays(root, clock):  # noqa: F811
    record(root, "inbox", leg(1, "14:00"))
    record(root, "user", leg(0, status="cancelled"))
    move(root, at(1, "11:00")), clock(at(0, "20:00"))
    assert problems(root) == []
    record(root, "inbox", leg(0, "22:00"))
    if problems(root):
        move(root, at(0, "19:00"))
    assert reminder(root)["due_at"] == at(1, "11:00")


def test_the_owner_has_settled_on_the_early_one(root, clock):  # noqa: F811
    clock(at(0, "08:20"))
    record(root, "user", leg(0, "10:00"))
    told = move(root, at(0, "07:00"))
    assert "tell the owner now" in told["next_step"] and "stays" not in told["next_step"]  # Nothing else is left to ring for.
    assert reminder(root)["due_at"] == at(0, "07:00")


@pytest.mark.parametrize("now", ["08:00", "09:30", "13:30"])
def test_a_flight_that_is_on_again_after_the_old_alarm_time(root, clock, now):  # noqa: F811
    clock(at(-1, "18:00"))
    record(root, "inbox", leg(0, status="cancelled")), finish(root, "cancelled")
    clock(at(0, now))
    [off] = record(root, "user", leg(0, "16:00"))["still_off"]
    assert off["due_at"] == at(0, "09:00") and off["went_off_with_booking"] is True
    assert off["fits_now"] == at(0, "13:00")
    if now != "13:30":
        assert move(root, off["fits_now"])["wakes"][0]["trigger"]["at"] == at(0, "13:00") and problems(root) == []


def test_a_flight_that_has_left_names_no_reminder(root, clock):  # noqa: F811
    clock(at(-1, "18:00"))
    record(root, "inbox", leg(0, status="cancelled")), finish(root, "cancelled")
    clock(at(0, "12:30"))
    assert "still_off" not in record(root, "user", leg(0))
