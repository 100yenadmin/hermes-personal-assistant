"""The early alarm has rung for a reported departure and is done. If the later one is right after all, or nobody answers, PA says that nothing is set for it."""
import datetime as dt
import types

import pytest

from personal_assistant import booking_follow_through as bft, trip_facts, trip_math
from personal_assistant.context import _flights
from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from test_trip_saved_twice import at, leg, lines, move, problems, record, reminder, root  # noqa: F401  (root is the fixture)


@pytest.fixture
def clock(monkeypatch):
    """Sets the time for the reminders and the flights."""
    def set_to(text):
        moment = dt.datetime.fromisoformat(text)

        class Fixed(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz)

        shim = types.SimpleNamespace(**{**vars(dt), "datetime": Fixed})
        for module in (bft, trip_facts, trip_math):
            monkeypatch.setattr(module, "dt", shim)
        monkeypatch.setattr(bft, "_now", lambda: moment)
    return set_to


@pytest.fixture(autouse=True)
def _ringing(clock):
    clock(at(0, "07:00"))


def finish(root, status="dismissed"):
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    return dispatch(root, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "status": status, "fields": {}}})


@pytest.fixture
def early(root, clock):  # noqa: F811
    """Saved for 12:00, a mail says 10:00, and the reminder was moved to 07:00 for that, the evening before. Now it rings."""
    clock(at(-1, "20:00"))
    record(root, "inbox", leg(0, "10:00"))
    move(root, at(0, "07:00"))
    assert problems(root) == [] and reminder(root)["due_at"] == at(0, "07:00")
    clock(at(0, "07:00"))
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


def test_nothing_is_said_about_an_ordinary_reminder(root, clock):  # noqa: F811
    clock(at(0, "09:00"))
    assert "next_step" not in finish(root) and problems(root) == [] and "booking_reminders" not in status(root)


def test_a_later_report_alone_counts_too(root, clock):  # noqa: F811
    record(root, "inbox", leg(0, "15:00"))
    clock(at(0, "09:00"))
    told = finish(root)["next_step"]
    assert at(0, "15:00") in told and at(0, "12:00") in told


def test_the_other_open_day_counts_too(root, clock):  # noqa: F811
    clock(at(-2, "12:00"))
    record(root, "inbox", leg(-1))
    move(root, at(-1, "09:00"))
    clock(at(-1, "09:00"))
    told = finish(root)["next_step"]
    assert at(0, "12:00") in told and at(0, "09:00") in told
    clock(at(-1, "12:01"))  # The first day has passed, and nobody has answered.
    assert at(0, "12:00") in status(root)["booking_reminders"][0]["problem"]
    assert move(root, at(0, "09:00"))["wakes"] and problems(root) == []
    record(root, "user", leg(0, status="cancelled"))
    assert "is off, so set no alarm" in problems(root)[0]


def test_only_an_alarm_that_rang_leaves_one_missing(early, clock):  # Codex 5
    clock(at(0, "05:30"))
    told = finish(early)["next_step"]  # On purpose, or because it was moved while it was ringing: said once.
    assert "hasn't rung: now nothing rings for it" in told and at(0, "07:00") in told and problems(early) == []


@pytest.mark.parametrize("state", ["completed", "confirmed"])
def test_something_done_isnt_an_alarm(early, state):  # Codex 5
    assert "next_step" not in finish(early, state) and problems(early) == []


def test_each_departure_is_rung_for_once(early, clock):  # Codex 2
    record(early, "inbox", leg(0, "11:00"))
    assert at(0, "08:00") in finish(early)["next_step"]
    move(early, at(0, "08:00")), clock(at(0, "08:00"))
    assert at(0, "09:00") in finish(early)["next_step"]
    move(early, at(0, "09:00")), clock(at(0, "09:00"))
    assert "next_step" not in finish(early) and problems(early) == []


def test_a_new_report_close_to_the_one_it_rang_for_counts(early):  # Codex 1
    finish(early), move(early, at(0, "09:55"))
    record(early, "inbox", leg(0, "09:45"))
    [doubt] = problems(early)
    assert "09:45" in doubt


def test_the_same_time_again_keeps_what_it_is_for(early):  # Codex 8
    finish(early), move(early, at(0, "09:00")), move(early, at(0, "09:00"))
    assert problems(early) == [] and reminder(early)["for_departure"] == [at(0, "12:00")]


def test_a_new_pair_of_times_after_it_has_rung(root, clock):  # noqa: F811  # Codex b2
    clock(at(0, "09:00")), finish(root)
    record(root, "user", leg(0, "11:30")), record(root, "inbox", leg(0, "10:30"))
    move(root, at(0, "09:30")), clock(at(0, "09:30"))
    for told in (finish(root)["next_step"], finish(root)["next_step"]):  # With the usual three hours to spare it is late for that one, too.
        assert at(0, "11:30") in told and at(0, "08:30") in told and "tell the owner now" in told
    record(root, "user", leg(0, "11:30"))
    assert at(0, "11:30") in problems(root)[0]


def test_the_last_ring_counts_not_the_latest_departure(root, clock):  # noqa: F811
    clock(at(0, "09:00")), finish(root)
    record(root, "user", leg(0, "11:30")), record(root, "inbox", leg(0, "10:30"))
    move(root, at(0, "09:30")), clock(at(0, "09:30")), finish(root)
    assert reminder(root)["rang_for"] == [at(0, "12:00"), at(0, "10:30")]
    move(root, at(0, "10:30")), record(root, "user", leg(0, "10:30")), finish(root)
    assert problems(root) == []
    record(root, "user", leg(0, "11:30"))
    [doubt] = problems(root)
    assert at(0, "11:30") in doubt


def test_given_up_after_it_was_set_again(early, clock):  # Codex b3
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:30"))
    assert "next_step" not in finish(early, "cancelled") and problems(early) == []


def test_dismissed_before_the_later_alarm_rings_names_it_once_more(early, clock):  # The stories: it may only be about a repeat.
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:30"))
    later_alarm_is_named(finish(early), early)


def test_the_early_one_was_right_after_it_was_set_again(early, clock):  # Codex b4
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:15"))
    record(early, "user", leg(0, "10:00"))
    [doubt] = problems(early)
    assert "already rung" in doubt and "dismissed" in doubt
    assert "wakes" not in move(early, at(0, "09:00"))
    assert "next_step" not in finish(early) and problems(early) == []


@pytest.mark.parametrize("state", ["departed", "landed"])
def test_they_flew_on_the_other_day(root, clock, state):  # noqa: F811  # Codex b5
    clock(at(-2, "12:00")), record(root, "inbox", leg(-1)), move(root, at(-1, "09:00")), clock(at(-1, "09:00"))
    assert finish(root)["next_step"]
    record(root, "user", leg(-1, status=state))
    assert problems(root) == []


@pytest.fixture
def two(root, clock):  # noqa: F811
    """A check-in reminder the day before, and one to leave."""
    clock(at(-3, "12:00"))
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    bft.complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "09:00")}, {"label": "Check in", "due_at": at(-1, "12:00")}], "porto")
    rows = {row["fields"]["title"]: row["action_id"] for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"}
    return lambda name, **data: dispatch(root, {"operation": "action_upsert", "data": {"action_id": rows[name], "action_type": "commitment", "fields": data.pop("fields", {}), **data}})


def test_a_check_in_reminder_leaves_it_to_the_one_that_is_still_to_ring(root, two, clock):  # noqa: F811  # Review 1
    record(root, "inbox", leg(0, "10:00"))
    two("Check in", fields={"due_at": at(-1, "10:00")}), two("Leave for the airport", fields={"due_at": at(0, "07:00")})
    clock(at(-1, "10:00"))
    assert "next_step" not in two("Check in", status="dismissed") and problems(root) == []
    record(root, "user", leg(0))
    two("Leave for the airport", fields={"due_at": at(0, "09:00")})
    assert problems(root) == [] and "no alarm is set" not in _flights(Ledger(root), "porto")["flights_note"]
    clock(at(0, "09:00")), two("Leave for the airport", status="dismissed")
    assert problems(root) == []


def test_with_two_reminders_the_one_to_leave_is_missed(root, two, clock):  # noqa: F811  # Review 1 and 5
    record(root, "inbox", leg(0, "10:00"))
    two("Check in", fields={"due_at": at(-1, "10:00")}), two("Leave for the airport", fields={"due_at": at(0, "07:00")})
    clock(at(-1, "10:00")), two("Check in", status="dismissed"), clock(at(0, "07:00"))
    told = two("Leave for the airport", status="dismissed")["next_step"]
    assert '"Leave for the airport" (fly:reminder:' in told and at(0, "09:00") in told
    assert [text for text in problems(root) if "Check in" in text] == []


def test_again_in_a_quarter_of_an_hour(root, clock):  # noqa: F811  # Review b1
    clock(at(0, "09:00")), finish(root)
    told = move(root, at(0, "09:15"))
    assert told["wakes"][0]["trigger"]["at"] == at(0, "09:15") and problems(root) == []
    clock(at(0, "09:15"))
    assert "next_step" not in finish(root) and problems(root) == []


def test_put_off_a_little_while_two_times_are_open(early, clock):  # Review c1
    finish(early)
    assert move(early, at(0, "07:15"))["wakes"] and reminder(early)["for_departure"] == [at(0, "10:00")]
    clock(at(0, "07:15"))
    told = finish(early)["next_step"]
    assert at(0, "12:00") in told
    move(early, at(0, "09:00")), clock(at(0, "09:00"))
    assert "next_step" not in finish(early) and problems(early) == []


def later_alarm_is_named(told, root):  # noqa: F811
    """Closing it says that nothing is set for 12:00, with 09:00 as the time; once that is set it rings, and nothing is left."""
    assert at(0, "12:00") in told["next_step"] and at(0, "09:00") in told["next_step"] and "no alarm is set for that" in told["next_step"]
    assert at(0, "12:00") in problems(root)[0]
    assert move(root, at(0, "09:00"))["wakes"][0]["trigger"]["at"] == at(0, "09:00") and problems(root) == []


@pytest.mark.parametrize("decided", [None, "before", "between", "after"])
@pytest.mark.parametrize("again", [["07:15"], ["07:15", "07:30"]])
def test_put_off_after_the_later_alarm_was_set(early, clock, decided, again):  # The gate for 0.41, finding 1
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:01"))
    if decided == "before":
        record(early, "user", leg(0))
    for time in again:
        assert move(early, at(0, time))["wakes"][0]["trigger"]["at"] == at(0, time) and problems(early) == []
        if decided == "between":
            record(early, "user", leg(0))
            assert at(0, "12:00") in " ".join(problems(early)) or time != again[0]  # The first time it is news, and PA says so.
        clock(at(0, time))
        told = finish(early)
    if decided == "after":
        record(early, "user", leg(0))
    later_alarm_is_named(told, early)
    clock(at(0, "09:00"))
    assert "next_step" not in finish(early) and problems(early) == []


@pytest.mark.parametrize("later_set", [True, False])
def test_put_off_and_then_not_wanted_any_more(early, clock, later_set):
    finish(early), clock(at(0, "07:01"))
    if later_set:
        move(early, at(0, "09:00"))
    move(early, at(0, "07:15")), clock(at(0, "07:05"))
    later_alarm_is_named(finish(early), early)  # "Forget the fifteen minutes" is about the repeat, not about 12:00.


@pytest.mark.parametrize("later_set", [True, False])
def test_put_off_again_and_again_when_the_times_are_close(root, clock, later_set):  # noqa: F811  # Review 1
    record(root, "inbox", leg(0, "11:00")), move(root, at(0, "08:00")), clock(at(0, "08:00")), finish(root)
    if later_set:
        move(root, at(0, "09:00"))
    for time in ("08:15", "08:30", "08:45"):
        assert move(root, at(0, time))["wakes"] and reminder(root)["snoozed"] == at(0, "11:00")
        clock(at(0, time))
        told = finish(root)
    later_alarm_is_named(told, root)


@pytest.mark.parametrize("state", ["cancelled", "completed", "confirmed"])
@pytest.mark.parametrize("later_set", [True, False])
def test_taken_off_while_put_off_and_then_set_after_all(early, clock, state, later_set):  # Review 2
    finish(early), clock(at(0, "07:01"))
    if later_set:
        move(early, at(0, "09:00"))
    move(early, at(0, "07:15")), finish(early, state)
    assert problems(early) == []
    dispatch(early, {"operation": "action_upsert", "data": {"action_id": "fly:reminder:1", "action_type": "commitment", "status": "pending", "fields": {"due_at": at(0, "09:00")}}})
    assert reminder(early)["for_departure"] == [at(0, "12:00")] and problems(early) == []
    clock(at(0, "09:00"))
    assert "next_step" not in finish(early) and problems(early) == []


@pytest.mark.parametrize("closed", ["07:05", "07:15"])
def test_closing_the_repeat_twice_changes_nothing(early, clock, closed):  # Review 3
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:01")), move(early, at(0, "07:15")), clock(at(0, closed))
    close = lambda: dispatch(early, {"operation": "action_upsert", "data": {"action_id": "fly:reminder:1", "action_type": "commitment", "status": "dismissed", "fields": {"due_at": at(0, "07:15")}}})
    first, second = close(), close()
    assert first["next_step"] == second["next_step"] and first["fields"] == second["fields"]
    later_alarm_is_named(second, early)


@pytest.mark.parametrize("time", ["07:50", "08:01", "08:45"])
def test_a_time_before_the_later_alarm_counts_as_a_repeat(early, clock, time):  # Review 4: at worst the later departure is named once more.
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:01"))
    move(early, at(0, time)), clock(at(0, time))
    later_alarm_is_named(finish(early), early)


def test_again_in_an_hour_then_forget_it(early, clock):  # The stories, miss 3
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:01"))
    move(early, at(0, "08:01")), clock(at(0, "07:04"))
    later_alarm_is_named(finish(early), early)


def test_a_repeat_after_the_later_alarms_time_isnt_wanted_any_more(root, clock):  # noqa: F811  # Stories 328 and 564
    record(root, "inbox", leg(0, "11:30")), move(root, at(0, "08:30")), clock(at(0, "08:30")), finish(root), move(root, at(0, "09:00"))
    clock(at(0, "08:35")), move(root, at(0, "09:05")), clock(at(0, "08:36"))
    later_alarm_is_named(finish(root), root)


@pytest.mark.parametrize("again", [None, "07:31"])
def test_get_up_doesnt_speak_for_leaving(root, clock, again):  # noqa: F811  # Stories 114 and 414
    clock(at(-3, "12:00"))
    ledger = Ledger(root)
    bft.complete(ledger, "fly", ledger.get("action", "fly")["fields"]["booked_item"], [{"label": "Leave for the airport", "due_at": at(0, "09:00")}, {"label": "Get up", "due_at": at(0, "07:00")}], "porto")
    rows = {row["fields"]["title"]: row["action_id"] for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"}
    save = lambda name, **data: dispatch(root, {"operation": "action_upsert", "data": {"action_id": rows[name], "action_type": "commitment", "fields": data.pop("fields", {}), **data}})
    record(root, "inbox", leg(0, "09:30"))
    save("Leave for the airport", fields={"due_at": at(0, "06:30")}), save("Get up", fields={"due_at": at(0, "04:30")})
    clock(at(0, "04:30"))
    assert at(0, "07:00") in save("Get up", status="dismissed")["next_step"]
    save("Get up", status="pending", fields={"due_at": at(0, "07:00")}), clock(at(0, "06:30"))
    told = save("Leave for the airport", status="dismissed")
    if again:
        save("Leave for the airport", status="pending", fields={"due_at": at(0, again)})
    clock(at(0, "07:00")), save("Get up", status="dismissed")
    if again:
        clock(at(0, again))
        told = save("Leave for the airport", status="dismissed")
    assert at(0, "12:00") in told["next_step"] and at(0, "09:00") in told["next_step"]
    assert [text for text in problems(root) if "Leave for the airport" in text and at(0, "09:00") in text]


def test_again_in_an_hour_and_the_early_flight_is_right(early, clock):  # The stories, miss 4
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:01")), move(early, at(0, "08:01"))
    record(early, "user", leg(0, "10:00"))
    assert problems(early) == [] and reminder(early)["due_at"] == at(0, "08:01")


@pytest.mark.parametrize("odd", [{"rang_due": "junk"}, {"snoozed": "junk"}, {"rang_due": None}, {"snoozed": 7}])
def test_a_damaged_note_about_a_repeat_breaks_nothing(early, clock, odd):  # Review 5
    finish(early), clock(at(0, "07:01")), move(early, at(0, "07:15"))
    Ledger(early).put("action", "fly:reminder:1", odd), clock(at(0, "07:15"))
    finish(early)
    assert reminder(early)["due_at"] == at(0, "07:15") and problems(early)


@pytest.mark.parametrize("decided", [None, "before", "between", "after"])
@pytest.mark.parametrize("later_set", [True, False])
@pytest.mark.parametrize("again", [["10:00"], ["10:05"], ["10:05", "10:30"], ["09:55", "10:10"]])
def test_put_off_to_or_past_the_first_departure(root, clock, decided, later_set, again):  # noqa: F811  # The reader of the 0.42 notes
    clock(at(-1, "20:00")), record(root, "user", leg(0, "15:00")), move(root, at(0, "12:00"))
    record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    if later_set:
        move(root, at(0, "12:00"))
    clock(at(0, "09:50"))
    if decided == "before":
        record(root, "user", leg(0, "15:00"))
    for time in again:
        assert move(root, at(0, time))["wakes"][0]["trigger"]["at"] == at(0, time) and problems(root) == []
        if decided == "between":
            record(root, "user", leg(0, "15:00"))
            assert all(at(0, "15:00") in problem for problem in problems(root))  # Before 10:00 it is news for the repeat, and PA says so.
        clock(at(0, time))
        told = finish(root)
    if decided == "after":
        record(root, "user", leg(0, "15:00"))
    assert at(0, "15:00") in told["next_step"] and at(0, "12:00") in told["next_step"] and at(0, "12:00") in problems(root)[0]
    assert move(root, at(0, "12:00"))["wakes"] and problems(root) == []
    clock(at(0, "12:00"))
    assert "next_step" not in finish(root) and problems(root) == []


def test_an_alarm_for_the_later_flight_isnt_a_repeat(root, clock):  # noqa: F811  # Review 14
    clock(at(-1, "20:00")), record(root, "user", leg(0, "15:00")), move(root, at(0, "12:00"))
    record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    clock(at(0, "07:05")), record(root, "user", leg(0, "15:00")), move(root, at(0, "11:00"))  # Four hours, because the owner wants that.
    assert problems(root) == [] and "snoozed" not in reminder(root)
    clock(at(0, "11:00"))
    assert "next_step" not in finish(root) and problems(root) == []


@pytest.mark.parametrize("again", [["09:15"], ["10:00", "11:00"], ["10:00", "11:00", "11:30"]])
@pytest.mark.parametrize("new, rings", [("16:00", "13:00"), ("15:30", "12:30")])
def test_news_after_the_last_repeat_counts_from_the_first_ring(root, clock, again, new, rings):  # noqa: F811  # Review 13 and 15
    clock(at(0, "09:00")), finish(root)
    for time in again:
        move(root, at(0, time)), clock(at(0, time))
        assert "next_step" not in finish(root) and problems(root) == []
    record(root, "user", leg(0, new))
    [doubt] = problems(root)
    assert at(0, new) in doubt and at(0, rings) in doubt


def test_put_off_past_the_only_departure(root, clock):  # noqa: F811  # Review 15
    clock(at(0, "09:00")), finish(root), clock(at(0, "11:50")), move(root, at(0, "12:05")), move(root, at(0, "12:05"))
    clock(at(0, "12:05")), finish(root)
    record(root, "user", leg(0, "16:00"))
    [doubt] = problems(root)
    assert at(0, "13:00") in doubt


def test_past_the_first_departure_and_not_wanted_any_more(root, clock):  # noqa: F811
    clock(at(-1, "20:00")), record(root, "user", leg(0, "15:00")), move(root, at(0, "12:00"))
    record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    clock(at(0, "09:50")), move(root, at(0, "10:05")), clock(at(0, "09:52"))
    assert at(0, "12:00") in finish(root)["next_step"]


def test_put_off_with_no_later_flight_left(early, clock):
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:01"))
    record(early, "user", leg(0, "10:00"))
    assert move(early, at(0, "07:15"))["wakes"] and problems(early) == []
    clock(at(0, "07:15"))
    assert "next_step" not in finish(early) and problems(early) == []


@pytest.mark.parametrize("time", ["08:50", "09:30"])
def test_the_later_alarm_itself_can_be_moved(early, clock, time):
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:01"))
    assert move(early, at(0, time))["wakes"] and reminder(early)["for_departure"] == [at(0, "12:00")]
    clock(at(0, time))
    assert "next_step" not in finish(early) and problems(early) == []


@pytest.mark.parametrize("closed", ["07:15", "09:00"])  # Before its time, or when it rings.
def test_the_flight_moves_again_after_the_later_alarm_was_taken_off(early, clock, closed):  # Codex c1
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:10"))
    record(early, "user", leg(0, "10:00")), clock(at(0, closed)), finish(early)
    assert problems(early) == [] and reminder(early)["rang_for"] == [at(0, "10:00")]
    record(early, "user", leg(0, "11:30"))
    [doubt] = problems(early)
    assert at(0, "11:30") in doubt and at(0, "08:30") in doubt


@pytest.mark.parametrize("closed", [False, True])
def test_the_owner_wants_it_again_at_another_time(early, clock, closed):  # Codex c2
    finish(early), move(early, at(0, "09:00")), clock(at(0, "07:15"))
    record(early, "user", leg(0, "10:00"))
    if closed:
        finish(early)
    assert move(early, at(0, "08:00"))["wakes"][0]["trigger"]["at"] == at(0, "08:00") and problems(early) == []
    clock(at(0, "08:00"))
    assert "next_step" not in finish(early) and problems(early) == []


def test_two_reports_a_few_minutes_apart_are_one(early, clock):  # Codex c3
    record(early, "inbox", leg(0, "10:10"))
    assert at(0, "09:00") in finish(early)["next_step"]
    assert move(early, at(0, "09:00"))["wakes"] and reminder(early)["for_departure"] == [at(0, "12:00")]
    clock(at(0, "09:00"))
    assert "next_step" not in finish(early) and problems(early) == []


def test_a_change_of_mind_while_it_is_put_off(root, clock):  # noqa: F811  # Codex d1
    record(root, "inbox", leg(0, "08:45")), clock(at(0, "05:00")), move(root, at(0, "05:45")), clock(at(0, "05:45"))
    assert at(0, "09:00") in finish(root)["next_step"]
    assert move(root, at(0, "06:00"))["wakes"] and move(root, at(0, "06:10"))["wakes"]
    assert reminder(root)["for_departure"] == [at(0, "08:45")]  # Put off twice: still for the first one.
    assert move(root, at(0, "09:00"))["wakes"] and reminder(root)["for_departure"] == [at(0, "12:00")] and problems(root) == []
    clock(at(0, "09:00"))
    assert "next_step" not in finish(root) and problems(root) == []


def test_check_in_put_off_to_the_evening(root, two, clock):  # noqa: F811  # Review b1
    clock(at(-1, "12:00")), two("Check in", status="dismissed")
    told = two("Check in", status="pending", fields={"due_at": at(-1, "20:00")})
    assert told["wakes"] and problems(root) == []


def test_a_check_in_that_rang_for_noon_doesnt_silence_the_alarm_to_leave(root, two, clock):  # noqa: F811  # Review b2
    clock(at(-1, "12:00")), two("Check in", status="dismissed")
    record(root, "inbox", leg(0, "10:00"))
    two("Leave for the airport", fields={"due_at": at(0, "07:00")}), clock(at(0, "07:00"))
    assert at(0, "09:00") in two("Leave for the airport", status="dismissed")["next_step"]
    record(root, "user", leg(0))
    [doubt] = problems(root)
    assert "Leave for the airport" in doubt


def test_a_later_reminder_about_something_else_doesnt_speak_for_leaving(root, clock):  # noqa: F811  # Review b3
    clock(at(-3, "12:00"))
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    bft.complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "09:00")}, {"label": "Be at the gate", "due_at": at(0, "11:15")}], "porto")
    rows = {row["fields"]["title"]: row["action_id"] for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"}
    save = lambda name, **data: dispatch(root, {"operation": "action_upsert", "data": {"action_id": rows[name], "action_type": "commitment", "fields": data.pop("fields", {}), **data}})
    record(root, "inbox", leg(0, "10:00"))
    save("Leave for the airport", fields={"due_at": at(0, "07:00")}), save("Be at the gate", fields={"due_at": at(0, "09:15")})
    clock(at(0, "07:00")), save("Leave for the airport", status="dismissed")
    record(root, "user", leg(0))
    save("Be at the gate", fields={"due_at": at(0, "11:15")})
    [doubt] = problems(root)
    assert "Leave for the airport" in doubt and at(0, "09:00") in doubt


def test_a_few_minutes_later_needs_no_second_alarm(root, clock):  # noqa: F811  # Review 2
    clock(at(0, "09:00"))
    record(root, "inbox", leg(0, "12:06"))
    assert "next_step" not in finish(root)
    record(root, "user", leg(0, "12:03"))
    assert problems(root) == []


def test_it_can_be_ended(early):  # Review 3
    assert "set this reminder to cancelled" in finish(early)["next_step"]
    finish(early, "cancelled")
    assert problems(early) == [] and "booking_reminders" not in status(early)


def test_closing_it_with_its_time_keeps_what_it_was_for(root, clock):  # noqa: F811  # Review 6
    clock(at(-2, "12:00")), record(root, "inbox", leg(-1)), move(root, at(-1, "09:00")), clock(at(-1, "12:30"))
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    told = dispatch(root, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "status": "dismissed", "fields": {"due_at": at(-1, "09:00")}}})
    assert f"due_at {at(0, '09:00')}" in told["next_step"]


def test_the_same_instant_written_differently_is_no_new_time(early):
    zulu = at(0, "07:00").replace("+00:00", "Z")
    [row] = [row for row in Ledger(early).list("action") if row["fields"].get("reminder_kind") == "booking"]
    told = dispatch(early, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "status": "dismissed", "fields": {"due_at": zulu}}})
    assert at(0, "09:00") in told["next_step"] and reminder(early)["due_at"] == at(0, "07:00")


def test_a_newer_readback_settles_it(root):  # noqa: F811  # Codex 3
    from test_trip_saved_twice import readback
    readback(root, 0, "10:00", at(0, "07:00"))
    assert "next_step" not in finish(root) and problems(root) == []


def test_another_booking_time_starts_afresh(early):  # Codex 6
    from test_trip_saved_twice import readback
    finish(early)
    readback(early, 0, "13:00", at(0, "10:00"))
    assert "rang_for" not in reminder(early)


def test_a_booking_that_is_off_asks_for_nothing(early):  # Codex 7
    finish(early)
    Ledger(early).put("action", "fly", {}, status="cancelled")
    assert problems(early) == [] and "booking_reminders" not in status(early)


def test_an_odd_row_doesnt_stop_a_new_chat(early):  # Codex 9
    Ledger(early).put("action", "odd", {"booking_action_id": ["fly"]}, status="pending", action_type="note")
    assert _flights(Ledger(early), "porto")["flights_note"]


def test_the_first_note_of_a_new_chat_says_it(early):
    from personal_assistant.trips import session_note
    assert "NO ALARM SET" not in session_note(Ledger(early))
    finish(early)
    assert f"NO ALARM SET for the departure at {at(0)[:10]} 12:00" in session_note(Ledger(early))


def test_the_hour_that_comes_twice_shows_which_one(root):  # noqa: F811  # Codex 10
    from personal_assistant.daily_ops.trip_context import leave_by_alerts
    row = {"trip_id": "porto", "departure_at": "2027-10-31T00:30:00+00:00", "reported_departure_at": "2027-10-31T01:30:00+00:00", "leave_by_at": "2027-10-30T22:00:00+00:00", "carrier": "ZZ", "number": "712", "timezone": "Europe/London"}
    event = {"id": "e", "summary": "Flight ZZ 712", "start": {"dateTime": "2027-10-31T00:30:00+00:00"}, "end": {"dateTime": "2027-10-31T01:30:00+00:00"}}
    [told] = leave_by_alerts({"timezone": "UTC", "travel": {"leave_by": True}}, [event], dt.datetime.fromisoformat("2027-10-30T21:40:00+00:00"), lambda *a: None, departures=[row])
    assert "saved 01:30 BST, newer report 01:30 GMT" in told["line"]


def test_a_cancelled_reminder_stays_off(early):
    assert "next_step" not in finish(early, "cancelled") and problems(early) == []


def test_abroad_the_leave_line_shows_the_airports_clock(root):  # noqa: F811
    from personal_assistant.daily_ops.trip_context import leave_by_alerts
    row = {"trip_id": "porto", "departure_at": "2027-01-14T12:00:00+00:00", "reported_departure_at": "2027-01-14T10:00:00+00:00", "leave_by_at": "2027-01-14T07:30:00+00:00", "carrier": "ZZ", "number": "712", "timezone": "Europe/London"}
    event = {"id": "e", "summary": "Flight ZZ 712", "start": {"dateTime": "2027-01-14T12:00:00+00:00"}, "end": {"dateTime": "2027-01-14T13:00:00+00:00"}}
    now = dt.datetime.fromisoformat("2027-01-14T07:10:00+00:00")
    told = lambda zone: leave_by_alerts({"timezone": zone, "travel": {"leave_by": True}}, [event], now, lambda *a: None, departures=[row])[0]["line"]
    assert "saved 12:00, newer report 10:00" in told("Asia/Bangkok") and "leave-by 07:30" in told("Asia/Bangkok") and told("Asia/Bangkok").endswith("London time")
    assert "London time" not in told("Europe/London")


def test_the_plan_passes_the_airports_zone(root):  # noqa: F811
    from personal_assistant import trip_watch as tw
    assert tw.departures(Ledger(root))[0]["timezone"] == "Atlantic/Reykjavik" and lines(root, at(0, "09:00"), ("Flight ZZ 712", at(0)))
