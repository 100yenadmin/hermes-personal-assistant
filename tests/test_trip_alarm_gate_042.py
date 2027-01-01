"""What a second reader found in 0.42: a third departure, a lost answer, "no more alarms" in between, and the same wake asked for twice."""
import functools

import pytest

from personal_assistant import booking_follow_through as bft
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from test_trip_alarm_for_the_kept_time import _ringing, clock, finish  # noqa: F401  (fixtures)
from test_trip_saved_twice import at, leg, move, problems, record, reminder, root  # noqa: F401

NOON = at(0, "09:00")  # The alarm for the departure at 12:00.


@pytest.fixture
def three(root, clock):  # noqa: F811
    """Saved for 12:00 with an alarm at 09:00. At 07:30 two mails say 08:00 and 08:45."""
    clock(at(0, "07:30"))
    record(root, "inbox", leg(0, "08:00")), record(root, "inbox", leg(0, "08:45"))
    return root


def test_a_third_departure_keeps_its_alarm(three, clock):  # noqa: F811
    told = move(three, at(0, "05:00"))
    assert reminder(three)["due_at"] == NOON and told["status"] == "pending"
    for word in ("tell the owner now", at(0, "08:00"), NOON, at(0, "12:00")):
        assert word in told["next_step"]
    assert at(0, "08:45") in problems(three)[0]  # The second one is asked about by itself.
    told = move(three, at(0, "05:45"))
    assert "tell the owner now" in told["next_step"] and at(0, "08:45") in told["next_step"] and reminder(three)["due_at"] == NOON
    assert problems(three) == []
    clock(NOON)
    assert problems(three) == [] and "next_step" not in finish(three)


@pytest.mark.parametrize("right", ["08:00", "08:45", "12:00"])
def test_the_owner_settles_on_one_of_three(three, right):
    move(three, at(0, "05:00")), move(three, at(0, "05:45"))
    record(three, "user", leg(0, right))
    if right == "12:00":
        assert problems(three) == [] and reminder(three)["due_at"] == NOON
    else:  # Gone before the alarm rings: it mustn't.
        assert problems(three) != []


def test_an_alarm_that_rings_after_all_of_them_isnt_kept(three):
    record(three, "user", leg(0, "08:45"))
    told = move(three, at(0, "05:45"))
    assert "tell the owner now" in told["next_step"] and "stays" not in told["next_step"] and reminder(three)["due_at"] == at(0, "05:45")


def test_a_reminder_without_a_departure_note_is_kept_for_the_one_it_rings_before(three):
    Ledger(three).put("action", "fly:reminder:1", {}, remove=["for_departure"])
    move(three, at(0, "05:00"))
    assert reminder(three)["due_at"] == NOON and bft._instant(reminder(three)["for_departure"][0]) == bft._instant(at(0, "12:00"))


@pytest.fixture
def late(root, clock):  # noqa: F811
    """Saved for 12:00 with an alarm at 09:00. At 08:20 a mail says 10:00."""
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "10:00"))
    return root


def test_a_lost_answer_is_given_again(late):
    move(late, at(0, "07:00"))  # Nobody gets this answer.
    told = move(late, at(0, "07:00"))["next_step"]
    assert at(0, "10:00") in told and "tell the owner now" in told and reminder(late)["due_at"] == NOON
    assert move(late, at(0, "07:00"))["next_step"] == told


@pytest.mark.parametrize("source", ["user", "observer"])
def test_told_isnt_rung(late, clock, source):  # noqa: F811
    move(late, at(0, "07:00")), clock(at(0, "08:30"))
    record(late, source, leg(0, "10:00"))
    clock(NOON)
    assert not any("already rung" in text for text in problems(late))  # Nobody knows whether the warning got there, so the alarm rings.
    assert "next_step" not in finish(late) and problems(late) == []


def test_told_is_over_once_it_has_left(late, clock):  # noqa: F811
    move(late, at(0, "07:00")), clock(at(0, "10:30"))
    record(late, "user", leg(0, "10:00"))
    assert at(0, "10:00") not in move(late, at(0, "07:00")).get("next_step", "")


def between(monkeypatch, root, step):  # noqa: F811
    """Runs `step` once, right before the next write."""
    real, done = Ledger.put, []

    @functools.wraps(real)
    def put(self, *args, **kwargs):
        if not done:
            done.append(True), step()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Ledger, "put", put)


@pytest.mark.parametrize("now,time", [("08:20", "07:00"), ("06:00", "07:00")])
def test_no_more_alarms_in_between_stays(root, clock, monkeypatch, now, time):  # noqa: F811
    clock(at(0, now)), record(root, "inbox", leg(0, "10:00"))
    between(monkeypatch, root, lambda: finish(root, "cancelled"))
    with pytest.raises(ValueError, match="nothing was changed.*cancelled"):
        move(root, at(0, time))
    assert Ledger(root).get("action", "fly:reminder:1")["status"] == "cancelled" and reminder(root)["due_at"] == NOON


def test_no_more_alarms_wins_over_a_new_time_in_between(root, clock, monkeypatch):  # noqa: F811
    clock(at(0, "06:00")), record(root, "inbox", leg(0, "10:00"))
    between(monkeypatch, root, lambda: move(root, at(0, "07:00")))
    finish(root, "cancelled")
    assert Ledger(root).get("action", "fly:reminder:1")["status"] == "cancelled"


def test_another_time_in_between_is_looked_at_anew(root, clock, monkeypatch):  # noqa: F811
    clock(at(0, "06:00")), record(root, "inbox", leg(0, "10:00"))
    between(monkeypatch, root, lambda: move(root, at(0, "06:30")))
    told = move(root, at(0, "07:00"))
    assert reminder(root)["due_at"] == at(0, "07:00") and told["wakes"][0]["trigger"]["at"] == at(0, "07:00")


def test_a_caller_cant_pass_what_was_seen(root):  # noqa: F811
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": "fly:reminder:1", "action_type": "commitment", "seen": {"status": "odd"}, "fields": {"told_for": ["x"], "was_due": ["y"], "note": "z"}}})
    assert reminder(root)["note"] == "z" and "told_for" not in reminder(root) and "was_due" not in reminder(root)


def test_a_wake_for_a_time_it_was_set_for_before(root, clock):  # noqa: F811
    clock(at(0, "06:30")), record(root, "inbox", leg(0, "10:00"))
    assert "Nothing rings at the new time yet" in move(root, at(0, "07:00"))["next_step"]
    clock(at(0, "07:00")), finish(root)
    for again in ("07:15", "07:30"):  # The wake of the saved alarm at 09:00 was never taken away.
        back = move(root, NOON)
        assert back["wakes"][0]["trigger"]["at"] == NOON  # Asked for all the same: a second one does no harm, a missing one does.
        assert "An older wake for the new time may still be there" in back["next_step"] and "Nothing rings" not in back["next_step"]
        assert "Nothing rings at the new time yet" in move(root, at(0, again))["next_step"]
        clock(at(0, again)), finish(root)
