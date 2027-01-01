"""News that comes after the time at which the reminder should have rung (#495)."""
import pytest

from personal_assistant import booking_follow_through as bft
from personal_assistant.context import _flights
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from test_trip_alarm_for_the_kept_time import _ringing, clock, finish, status  # noqa: F401  (fixtures)
from test_trip_saved_twice import at, leg, move, problems, record, reminder, root  # noqa: F401


def only_to_tell(root):  # noqa: F811
    """Nothing is wrong with the alarm. PA only goes on naming the departure that none could ring for, since it can't know whether the owner has heard it."""
    return all(text.startswith("No alarm could ring in time any more for the departure at") for text in problems(root))


@pytest.fixture
def late(root, clock):  # noqa: F811
    """Saved for 12:00, the alarm is set for 09:00. At 08:20 a mail says 10:00, for which it should have rung at 07:00."""
    clock(at(0, "08:20"))
    record(root, "inbox", leg(0, "10:00"))
    return root


def test_a_time_that_has_passed_doesnt_replace_the_alarm(late, clock):  # noqa: F811
    assert "10:00" in problems(late)[0]
    told = move(late, at(0, "07:00"))
    assert reminder(late)["due_at"] == at(0, "09:00") and told["status"] == "pending"
    for word in ("tell the owner now", at(0, "07:00"), at(0, "10:00"), at(0, "09:00"), at(0, "12:00")):
        assert word in told["next_step"]
    assert len(problems(late)) == 1 and only_to_tell(late) and at(0, "10:00") in problems(late)[0]
    note = _flights(Ledger(late), "porto")["flights_note"]
    assert "no alarm is set" not in note and problems(late)[0] in note
    clock(at(0, "09:00"))
    assert "next_step" not in finish(late) and problems(late) == []


@pytest.mark.parametrize("right", ["10:00", "12:00"])
def test_the_owner_decides_after_that(late, clock, right):  # noqa: F811
    move(late, at(0, "07:00")), clock(at(0, "08:30"))
    record(late, "user", leg(0, right))
    # Also for 10:00: whether the warning reached the owner isn't known, so the alarm rings once more.
    assert (problems(late) == [] if right == "12:00" else problems(late) and only_to_tell(late)) and reminder(late)["due_at"] == at(0, "09:00")
    clock(at(0, "09:00"))
    assert "next_step" not in finish(late) and problems(late) == []


def test_the_same_mail_again_doesnt_start_it_all_over(late):
    move(late, at(0, "07:00"))
    record(late, "inbox", leg(0, "10:00"))
    assert only_to_tell(late) and reminder(late)["due_at"] == at(0, "09:00")


def test_a_still_earlier_time_that_has_passed_too(late, clock):  # noqa: F811
    move(late, at(0, "07:00")), clock(at(0, "08:25"))
    record(late, "inbox", leg(0, "09:40"))
    assert "09:40" in " ".join(problems(late))
    move(late, at(0, "06:40"))
    assert reminder(late)["due_at"] == at(0, "09:00") and only_to_tell(late) and at(0, "09:40") in problems(late)[0] and at(0, "10:00") in problems(late)[0]


def test_the_next_days_alarm_stays(root, clock):  # noqa: F811
    record(root, "inbox", leg(1, "14:00"))
    record(root, "user", leg(0, status="cancelled"))
    move(root, at(1, "11:00")), clock(at(0, "20:00"))
    assert problems(root) == []
    record(root, "inbox", leg(0, "22:00"))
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


def test_the_alarm_stays_for_the_departure_it_was_set_for(root, clock):  # noqa: F811  # Review 1
    clock(at(0, "08:00")), record(root, "user", leg(0, "16:00"))
    assert at(0, "16:00") in problems(root)[0]
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00"))
    record(root, "user", leg(0, "16:00"))
    assert at(0, "16:00") in problems(root)[0]  # 09:00 isn't the time for that one.
    clock(at(0, "09:00"))
    assert at(0, "13:00") in finish(root)["next_step"]


def test_three_times_are_open(root, clock):  # noqa: F811  # Review 1
    clock(at(0, "07:30"))
    record(root, "inbox", leg(0, "10:00")), record(root, "inbox", leg(0, "11:00")), move(root, at(0, "07:00"))
    assert reminder(root)["due_at"] == at(0, "09:00") and "11:00" in problems(root)[0]
    assert move(root, at(0, "08:00"))["wakes"]
    clock(at(0, "08:00"))
    assert at(0, "12:00") in finish(root)["next_step"] and at(0, "09:00") in finish(root)["next_step"]


def test_a_wrong_date_doesnt_count_as_told(root, clock):  # noqa: F811  # Review 2a
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "10:00"))
    told = move(root, at(-1, "07:00"))
    assert "nothing can ring" not in told["next_step"]
    assert move(root, at(0, "07:00"))["wakes"] and reminder(root)["for_departure"] == [at(0, "10:00")]
    clock(at(0, "07:00"))
    assert at(0, "09:00") in finish(root)["next_step"]


def test_more_time_to_spare_than_is_left(root, clock):  # noqa: F811  # Review 2b
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "15:00"))
    assert "nothing can ring" not in move(root, at(0, "08:00"))["next_step"]


def test_the_alarm_that_stays_comes_with_its_wake(late):  # Review 3
    told = move(late, at(0, "07:00"))
    assert told["wakes"][0]["trigger"]["at"] == at(0, "09:00") and "if pulse list shows no active wake" in told["next_step"]


@pytest.mark.parametrize("typed", ["06:30", "07:00"])
def test_another_reminder_doesnt_stand_in_for_an_alarm_that_is_set(root, clock, typed):  # noqa: F811  # Review 4
    clock(at(-3, "12:00"))
    ledger = Ledger(root)
    bft.complete(ledger, "fly", ledger.get("action", "fly")["fields"]["booked_item"], [{"label": "Leave for the airport", "due_at": at(0, "09:00")}, {"label": "Be at the gate", "due_at": at(0, "11:15")}], "porto")
    [name] = [row["action_id"] for row in ledger.list("action") if row["fields"].get("title") == "Leave for the airport"]
    clock(at(0, "08:35")), record(root, "inbox", leg(0, "10:00"))
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": name, "action_type": "commitment", "status": "pending", "fields": {"due_at": at(0, typed)}}})
    assert Ledger(root).get("action", name)["fields"]["due_at"] == at(0, "09:00")


@pytest.mark.parametrize("again", ["07:00", "06:30"])
def test_the_same_passed_time_once_more_changes_nothing(late, clock, again):  # noqa: F811  # Review 6
    move(late, at(0, "07:00"))
    before, told = reminder(late), move(late, at(0, again))
    assert reminder(late) == before and "nothing was changed" in told["next_step"] and at(0, "09:00") in told["next_step"]
    record(late, "user", leg(0))
    clock(at(0, "09:00"))
    assert reminder(late)["due_at"] == at(0, "09:00") and "next_step" not in finish(late) and problems(late) == []


def test_the_answer_names_the_departure_that_still_needs_a_time(root, clock):  # noqa: F811  # Review 6 and 7
    clock(at(0, "08:00")), record(root, "user", leg(0, "16:00"))
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "10:00"))
    told = move(root, at(0, "07:00"))
    assert f"work out its time for the departure at {at(0, '16:00')}" in told["next_step"] and "earliest departure, save" not in told["next_step"]
    move(root, at(0, "07:00")), record(root, "user", leg(0, "16:00"))
    assert reminder(root)["due_at"] == at(0, "09:00") and at(0, "16:00") in problems(root)[0]
    assert move(root, at(0, "13:00"))["wakes"] and problems(root) == []


def test_a_wrong_date_leaves_the_alarm_alone(root, clock):  # noqa: F811
    clock(at(-1, "20:00"))
    told = move(root, at(-1, "09:00"))
    assert "nothing was changed" in told["next_step"] and reminder(root)["due_at"] == at(0, "09:00") and problems(root) == []


def test_less_time_to_spare_than_usual_gets_a_time_that_works(root, clock):  # noqa: F811  # Review 8
    clock(at(-1, "18:00")), move(root, at(0, "11:00"))
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "10:00"))
    told = move(root, at(0, "07:00"))
    assert reminder(root)["due_at"] == at(0, "11:00") and "tell them now" in told["next_step"]
    assert f"For the one at {at(0, '10:00')} it would have to ring at {at(0, '09:00')}" in told["next_step"] and "wakes" not in told
    assert move(root, at(0, "09:00"))["wakes"] and problems(root) == []


def test_what_pa_asks_for_never_goes_round_in_a_circle(root, clock):  # noqa: F811  # Stories 40 and 139
    clock(at(-3)), record(root, "inbox", leg(-1, "13:00"))
    move(root, at(-1, "10:00")), clock(at(-1, "10:00")), finish(root), move(root, at(0, "09:00"))
    clock(at(-1, "10:16")), record(root, "inbox", leg(0, "10:30"))
    [doubt] = problems(root)
    assert f"work out its time for the departure at {at(0, '10:30')}" in doubt  # The day before is the earliest, but it has rung for that.
    assert move(root, at(0, "07:30"))["wakes"] and problems(root) == []


def test_a_repeat_doesnt_shorten_the_time_to_spare(root, clock):  # noqa: F811  # Review 9
    clock(at(-1, "18:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00"))
    clock(at(0, "07:00")), finish(root), move(root, at(0, "08:45"))
    clock(at(0, "07:40")), record(root, "inbox", leg(0, "09:30"))
    told = move(root, at(0, "06:30"))
    assert "08:15" not in told["next_step"] and "tell the owner now" in told["next_step"]  # Three hours before 09:30 has passed.


def test_an_alarm_that_was_too_late_already_isnt_kept(root, clock):  # noqa: F811  # Review 9
    clock(at(0, "06:00")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "10:30"))
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "09:30"))
    told = move(root, at(0, "06:30"))
    assert "have to ring at" not in told["next_step"] and "stays" not in told["next_step"] and "tell the owner now" in told["next_step"]


def test_a_departure_a_few_minutes_earlier_gets_its_time(root, clock):  # noqa: F811  # Review 10
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "11:50"))
    assert "11:50" in problems(root)[0]
    assert at(0, "08:50") in move(root, at(0, "07:50"))["next_step"]
    assert move(root, at(0, "08:50"))["wakes"] and problems(root) == []


def test_no_time_is_asked_for_a_departure_that_has_passed(root, clock):  # noqa: F811  # Review 11
    clock(at(0, "09:00")), finish(root), move(root, at(0, "10:30"))
    clock(at(0, "10:15")), record(root, "inbox", leg(0, "10:00"))
    assert problems(root) == [] and reminder(root)["due_at"] == at(0, "10:30")
