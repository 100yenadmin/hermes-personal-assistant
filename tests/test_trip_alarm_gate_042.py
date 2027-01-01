"""What a second reader found in 0.42: a third departure, a lost answer, "no more alarms" in between, and the same wake asked for twice."""
import functools

import pytest

from personal_assistant import booking_follow_through as bft
from personal_assistant.context import _flights
from personal_assistant.entry import dispatch
from personal_assistant.state import ChangedMeanwhile, Ledger
from personal_assistant.trips import _unsettled
from test_trip_alarm_for_the_kept_time import _ringing, clock, finish  # noqa: F401  (fixtures)
from test_trip_late_news import only_to_tell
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
    assert only_to_tell(three) and at(0, "08:00") in problems(three)[0] and at(0, "08:45") in problems(three)[0]
    clock(NOON)
    assert problems(three) == [] and "next_step" not in finish(three)


@pytest.mark.parametrize("right", ["08:00", "08:45", "12:00"])
def test_the_owner_settles_on_one_of_three(three, right):
    move(three, at(0, "05:00")), move(three, at(0, "05:45"))
    record(three, "user", leg(0, right))
    if right == "12:00":
        assert problems(three) == [] and reminder(three)["due_at"] == NOON
    else:  # Nothing has rung for it, so PA doesn't say so, and asks for the owner to be told.
        [text] = problems(three)
        assert "already rung" not in text and "rings too late" in text and at(0, right) in text and "tell the owner now" in text
        finish(three)
        assert problems(three) == []  # Said, and the owner has decided on it themselves.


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
    assert only_to_tell(late) and at(0, "10:00") in problems(late)[0]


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


# What the Codex reader found in the first version of these fixes.

def test_closed_again_it_still_names_what_no_alarm_could_ring_for(root, clock):  # noqa: F811  # 1
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "09:00")), move(root, at(0, "06:00"))
    clock(at(0, "06:40")), record(root, "inbox", leg(0, "09:30")), clock(at(0, "06:45"))
    first, second = finish(root)["next_step"], finish(root)["next_step"]  # Nobody gets the first answer.
    for text in (first, second):
        assert at(0, "09:30") in text and "tell the owner now" in text and at(0, "12:00") in text
    record(root, "user", leg(0, "09:30"))
    assert problems(root) == []  # It rang at 06:45 and the owner says 09:30 themselves, so they know.


def test_the_same_passed_time_again_names_the_first_one_too(three):  # 2
    move(three, at(0, "05:00"))  # Nobody gets this answer.
    told = move(three, at(0, "05:00"))["next_step"]
    assert at(0, "08:00") in told and at(0, "08:45") in told and only_to_tell(three)


def test_closing_is_one_write(root, clock, monkeypatch):  # noqa: F811  # 4
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "09:00")), move(root, at(0, "06:00"))
    clock(at(0, "06:40")), record(root, "inbox", leg(0, "09:30")), clock(at(0, "06:45"))
    real, writes = Ledger.put, []

    @functools.wraps(real)
    def put(self, *args, **kwargs):
        writes.append(args[:2])
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Ledger, "put", put)
    finish(root)
    assert writes == [("action", "fly:reminder:1")]


@pytest.mark.parametrize("auto_off", [True, False])
def test_no_more_alarms_while_it_is_set_again(root, clock, monkeypatch, auto_off):  # noqa: F811  # 5
    clock(at(0, "06:30")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    if auto_off:
        Ledger(root).put("action", "fly:reminder:1", {"auto_off": True}, status="cancelled")
    off = lambda: dispatch(root, {"operation": "action_upsert", "data": {"action_id": "fly:reminder:1", "action_type": "commitment", "status": "cancelled", "fields": {"auto_off": False}}})
    between(monkeypatch, root, off)
    with pytest.raises(ValueError, match="nothing was changed.*cancelled"):
        move(root, NOON)
    assert Ledger(root).get("action", "fly:reminder:1")["status"] == "cancelled"


def test_moved_while_it_is_closed(root, clock, monkeypatch):  # noqa: F811  # 6
    clock(NOON)
    between(monkeypatch, root, lambda: move(root, at(0, "10:00")))
    with pytest.raises(ValueError, match="nothing was changed.*ring at"):
        finish(root)
    row = Ledger(root).get("action", "fly:reminder:1")
    assert row["status"] == "pending" and row["fields"]["due_at"] == at(0, "10:00")


def test_moved_just_before_it_is_closed_is_said(root, clock):  # noqa: F811  # 6, one after the other
    clock(NOON), move(root, at(0, "10:00"))
    assert "hasn't rung: now nothing rings for it" in finish(root)["next_step"]


@pytest.mark.parametrize("left_out", [False, True])
def test_no_more_alarms_while_the_booking_is_read_back(root, clock, monkeypatch, left_out):  # noqa: F811  # 7
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    clock(at(0, "06:00"))
    real, done = Ledger.put, []

    @functools.wraps(real)
    def put(self, *args, **kwargs):
        if args[:2] == ("action", "fly:reminder:1") and not done:
            done.append(True), finish(root, "cancelled")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Ledger, "put", put)
    told = bft.complete(ledger, "fly", item, [] if left_out else [{"label": "Leave for the airport", "due_at": NOON}], "porto")
    row = ledger.get("action", "fly:reminder:1")
    assert done and row["status"] == "cancelled" and not row["fields"].get("auto_off") and not told["wakes"]


def test_only_a_real_ring_is_noted_as_one(three, clock):  # 8: what an older version reads after going back
    move(three, at(0, "05:00")), move(three, at(0, "05:45"))
    assert "rang_for" not in reminder(three)
    clock(NOON), finish(three)
    assert bft._instant(reminder(three)["rang_for"][-1]) == bft._instant(at(0, "12:00"))


def test_a_ring_of_an_older_row_is_noted_too(root, clock):  # noqa: F811  # 9
    Ledger(root).put("action", "fly:reminder:1", {}, remove=["for_departure", "readback"])
    clock(NOON), finish(root)
    clock(at(0, "09:10")), record(root, "user", leg(0, "16:00"))
    assert at(0, "16:00") in problems(root)[0] and at(0, "13:00") in problems(root)[0]


def test_the_same_time_again_gives_its_wake_again(root, clock):  # noqa: F811  # Story 4: the answer with the wake was lost
    clock(at(-1, "20:00")), record(root, "inbox", leg(0, "10:00"))
    first = move(root, at(0, "07:00"))
    again = move(root, at(0, "07:00"))
    assert again["wakes"] == first["wakes"] and "if pulse list shows no active wake" in again["next_step"]


def test_a_row_that_keeps_changing_is_refused_in_the_end(root, monkeypatch):  # noqa: F811
    tries = []

    def put(self, kind, identity, fields, seen=None, /, *, remove=(), status=None, action_type=None):
        tries.append(seen)
        raise ChangedMeanwhile(identity, seen)

    monkeypatch.setattr(Ledger, "put", put)
    with pytest.raises(ValueError, match="nothing was changed"):
        move(root, at(0, "08:00"))
    assert len(tries) == 4


# What the second round found: the net under all the notes.

def test_closing_a_useless_alarm_isnt_a_ring(three, clock):  # Round 2, 3
    move(three, at(0, "05:00")), move(three, at(0, "05:45")), clock(at(0, "07:31"))
    record(three, "user", leg(0, "08:00")), finish(three)
    clock(at(0, "07:35")), record(three, "user", leg(0, "09:30"))
    assert at(0, "09:30") in problems(three)[0] and "tell the owner now" in problems(three)[0]


def test_the_lead_of_a_repeat_stays(root, clock):  # noqa: F811  # Round 2, 4
    clock(at(0, "06:30")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    clock(at(0, "07:05")), move(root, at(0, "08:45")), clock(at(0, "07:40")), record(root, "inbox", leg(0, "09:30")), move(root, at(0, "06:30"))
    clock(at(0, "08:45"))
    told = finish(root)["next_step"]
    assert at(0, "12:00") in told and NOON in told and at(0, "08:30") not in told


@pytest.mark.parametrize("right", ["10:10", "09:50"])
def test_a_small_correction_of_what_was_only_told(late, clock, right):  # noqa: F811  # Round 2, 5
    move(late, at(0, "07:00")), clock(at(0, "08:25")), record(late, "user", leg(0, right))
    if right == "10:10":
        assert problems(late) == []  # The owner has just said so, and the alarm at 09:00 still rings.
    else:  # Earlier than what they were told: that is news.
        assert at(0, right) in problems(late)[0] and "already rung" not in problems(late)[0]
    clock(NOON)
    assert "next_step" not in finish(late) and problems(late) == []


@pytest.mark.parametrize("right", ["10:10", "09:50"])
def test_a_small_correction_by_another_mail(late, right):  # Round 2, 5
    move(late, at(0, "07:00")), record(late, "inbox", leg(0, right))
    assert at(0, right) in " ".join(problems(late)) and "already rung" not in " ".join(problems(late))


def test_the_warning_ends_when_the_owner_has_decided(late, clock):  # Claude reviewer, 3
    move(late, at(0, "07:00"))
    assert at(0, "10:00") in problems(late)[0]
    clock(at(0, "08:40")), record(late, "user", leg(0, "10:00"))
    assert problems(late) == [] and "No alarm could ring" not in _flights(Ledger(late), "porto")["flights_note"]
    finish(late, "cancelled")
    assert problems(late) == []


def test_switched_off_while_it_is_closed_again(root, clock, monkeypatch):  # noqa: F811  # Round 2, 6
    clock(at(0, "06:30")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    between(monkeypatch, root, lambda: finish(root, "cancelled"))
    assert "stays off" in finish(root)["next_step"]
    assert Ledger(root).get("action", "fly:reminder:1")["status"] == "cancelled" and problems(root) == []


def test_the_old_readback_doesnt_switch_a_corrected_one_on(root, clock):  # noqa: F811  # Round 2, 7
    clock(at(0, "06:00"))
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    move(root, at(0, "08:30")), finish(root, "cancelled")
    told = bft.complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": NOON}], "porto")
    assert ledger.get("action", "fly:reminder:1")["status"] == "cancelled" and not told["wakes"] and "stays off" in str(told)


def test_off_and_on_again_after_it_was_only_told(late, clock):  # noqa: F811  # Round 2, 8
    move(late, at(0, "07:00")), clock(at(0, "08:25")), record(late, "user", leg(0, "10:00")), clock(at(0, "08:26"))
    record(late, "user", leg(0, "10:00", status="cancelled")), finish(late, "cancelled")
    assert problems(late) == []
    clock(at(0, "09:10"))
    told = record(late, "user", leg(0, "10:00", status="scheduled"))
    assert told["still_off"][0]["fits_now"] == at(0, "07:00")  # "If that has passed, tell the owner now."


def test_a_new_chat_hears_of_it(late, root):  # noqa: F811  # Round 2, 9, and round 3, 5
    move(late, at(0, "07:00"))
    assert "NO ALARM SET" not in _unsettled(Ledger(late), "porto")  # The one at 09:00 still rings before 10:00.
    record(root, "inbox", leg(0, "08:55")), move(root, at(0, "05:55"))
    assert f"NO ALARM SET for the departure at {at(0)[:10]} 08:55:" in _unsettled(Ledger(late), "porto")


def test_a_repeat_that_rings_ends_the_warning_too(root, clock):  # noqa: F811  # Round 2, 10
    clock(at(0, "06:30")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00")), clock(at(0, "07:00")), finish(root)
    clock(at(0, "07:05")), move(root, at(0, "08:45")), clock(at(0, "07:40")), record(root, "inbox", leg(0, "09:30")), move(root, at(0, "06:30"))
    assert at(0, "09:30") in " ".join(problems(root))
    clock(at(0, "08:45")), finish(root)
    assert at(0, "09:30") not in " ".join(problems(root))


def test_the_net_speaks_when_every_note_is_wrong(root, clock):  # noqa: F811
    """Whatever the notes claim: a departure without a ring and without an alarm is named."""
    clock(at(0, "06:00")), record(root, "user", leg(0, "16:00"))
    Ledger(root).put("action", "fly:reminder:1", {"for_departure": [at(0, "08:00")], "rang_for": [at(0, "08:00")], "rang_due": at(0, "05:00"), "due_at": at(0, "05:00"), "rings": [at(0, "05:00")]}, status="dismissed")
    assert at(0, "16:00") in problems(root)[0] and at(0, "13:00") in problems(root)[0]


@pytest.mark.parametrize("odd", ["x", ["x"], [None], {"a": 1}, 5, [5]])
@pytest.mark.parametrize("note", ["told_for", "rings", "lead", "waived", "was_due", "rang_for", "rang_due", "for_departure", "readback"])
def test_a_damaged_note_neither_breaks_nor_silences(root, clock, note, odd):  # noqa: F811
    clock(at(0, "06:30")), record(root, "inbox", leg(0, "10:00")), move(root, at(0, "07:00"))
    Ledger(root).put("action", "fly:reminder:1", {note: odd})
    problems(root), clock(at(0, "07:00")), finish(root), problems(root), _flights(Ledger(root), "porto")
    move(root, NOON), move(root, at(0, "06:00")), clock(NOON), finish(root)
    record(root, "user", leg(0, "16:00"))
    if note != "readback":
        assert at(0, "16:00") in " ".join(problems(root))


# Round 3: attacks on the net itself.

@pytest.mark.parametrize("when", ["08:58", "09:01"])
def test_a_time_that_has_passed_is_no_ring(root, clock, when):  # noqa: F811  # Round 3, 1
    clock(at(0, "08:20")), record(root, "inbox", leg(0, "09:00")), move(root, at(0, "06:00"))
    clock(at(0, "08:25")), record(root, "user", leg(0, "09:00")), finish(root)
    clock(at(0, when)), record(root, "user", leg(0, "12:45"))
    for now in (when, "09:01", "09:30"):
        clock(at(0, now))
        assert at(0, "12:45") in " ".join(problems(root)) and at(0, "09:45") in " ".join(problems(root))


def test_the_usual_time_to_spare_counts_after_late_news(late, clock):  # Round 3, 2
    move(late, at(0, "07:00")), clock(at(0, "08:25")), record(late, "user", leg(0, "10:00")), move(late, NOON)
    clock(NOON), finish(late), clock(at(0, "09:10")), record(late, "user", leg(0, "16:00"))
    assert at(0, "13:00") in problems(late)[0] and at(0, "15:00") not in problems(late)[0]


def test_the_owners_time_to_spare_counts_after_late_news(root, clock):  # noqa: F811  # Round 3, 2
    clock(at(0, "06:00")), move(root, at(0, "08:00"))
    clock(at(0, "07:30")), record(root, "inbox", leg(0, "09:00")), move(root, at(0, "05:00"))
    clock(at(0, "07:40")), record(root, "user", leg(0, "09:00")), clock(at(0, "08:00")), finish(root)
    clock(at(0, "08:10")), record(root, "user", leg(0, "14:00"))
    assert at(0, "10:00") in problems(root)[0]


def test_a_readback_with_a_time_that_has_passed(root, clock):  # noqa: F811  # Round 3, 3
    clock(at(0, "08:00"))
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    told = bft.complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "07:30")}], "porto")
    assert reminder(root)["due_at"] == NOON and "has already passed, so its alarm at" in str(told) and "Tell the owner now" in str(told)
    item = {**item, "start": at(0, "10:00"), "end": at(0, "11:00")}
    told = bft.complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "07:00")}], "porto")
    assert reminder(root)["due_at"] == NOON and bft.meant_for(reminder(root)) == bft._instant(at(0, "10:00")) and told["wakes"][0]["trigger"]["at"] == NOON


def test_one_that_is_past_and_not_closed(root, clock):  # noqa: F811  # Round 3, 3, and the Claude reviewer's 1
    clock(at(0, "09:10"))
    assert problems(root) == []
    for now in ("09:20", "10:45"):
        clock(at(0, now))
        [text] = problems(root)
        assert "isn't closed, so PA can't know whether it rang" in text and NOON in text and "No alarm could ring" not in text and "cancelled" not in text
        assert "NO ALARM SET" not in _unsettled(Ledger(root), "porto")
    finish(root)
    assert problems(root) == []
    record(root, "user", leg(0, "16:00"))
    assert at(0, "13:00") in problems(root)[0]  # Closed that way, the next news still counts.


def test_the_owner_says_the_new_time_themselves(root, clock):  # noqa: F811  # Claude reviewer, 3
    clock(at(0, "08:20")), record(root, "user", leg(0, "10:00"))
    told = move(root, at(0, "07:00"))["next_step"]
    assert told.count("tell the owner now") == 1
    for now in ("08:21", "09:30"):
        clock(at(0, now))
        assert problems(root) == [] and _unsettled(Ledger(root), "porto") == ""
    record(root, "user", leg(0, "16:00"))
    assert at(0, "13:00") in " ".join(problems(root)) or "16:00" in " ".join(problems(root))


def test_an_older_row_keeps_the_owners_time_to_spare(root, clock):  # noqa: F811  # Claude reviewer, 2
    clock(at(0, "06:00")), move(root, at(0, "08:00"))
    Ledger(root).put("action", "fly:reminder:1", {}, remove=["lead", "rings", "was_due"])  # As 0.42 saves it.
    clock(at(0, "08:00")), finish(root)
    Ledger(root).put("action", "fly:reminder:1", {}, remove=["lead", "rings"])
    clock(at(0, "08:10")), record(root, "user", leg(0, "15:00"))
    assert at(0, "11:00") in problems(root)[0]


def test_a_wake_that_was_held_back_isnt_forgotten(root, clock):  # noqa: F811  # Round 3, 4
    clock(at(0, "06:10")), record(root, "user", leg(0, "09:00"))
    assert not move(root, at(0, "09:05")).get("wakes")
    clock(at(0, "06:20")), record(root, "user", leg(0, "09:15"))
    assert "No alarm was set" in problems(root)[0] and at(0, "09:05") in problems(root)[0]
    again = move(root, at(0, "09:05"))
    assert again["wakes"] and "No alarm was set" not in " ".join(problems(root))


# Round 4

def test_closing_doesnt_undo_the_owners_no(root, clock):  # noqa: F811  # Round 4, 1
    clock(at(0, "08:50")), record(root, "user", leg(0, "16:00")), clock(NOON), finish(root, "cancelled")
    clock(at(0, "09:02"))
    assert "stays off" in finish(root)["next_step"]
    assert Ledger(root).get("action", "fly:reminder:1")["status"] == "cancelled" and problems(root) == []


def test_ten_minutes_earlier_are_the_owners_own_time(root, clock):  # noqa: F811  # Round 4, 2
    clock(at(0, "06:15")), move(root, at(0, "08:50")), clock(at(0, "08:50")), finish(root)
    clock(at(0, "09:30")), record(root, "user", leg(0, "13:00"))
    assert at(0, "09:50") in problems(root)[0] and at(0, "10:00") not in problems(root)[0]


def test_on_again_names_one_time_only(root, clock):  # noqa: F811  # Round 4, 3
    clock(at(0, "06:00")), move(root, at(0, "08:00"))
    clock(at(0, "07:30")), record(root, "user", leg(0, "09:00")), move(root, at(0, "07:55"))
    clock(at(0, "07:40")), record(root, "user", leg(0, "09:00", status="cancelled")), finish(root, "cancelled")
    clock(at(0, "07:45"))
    [off] = record(root, "user", leg(0, "14:00", status="scheduled"))["still_off"]
    assert off["fits_now"] == at(0, "10:00") and all(at(0, "10:00") in text for text in problems(root))


def test_a_new_chat_names_the_one_that_is_missing(root, clock):  # noqa: F811  # Round 4, 4
    clock(at(-1, "12:00"))
    ledger = Ledger(root)
    bft.complete(ledger, "fly", ledger.get("action", "fly")["fields"]["booked_item"], [{"label": "Leave for the airport", "due_at": NOON}, {"label": "Go to the gate", "due_at": at(0, "11:15")}], "porto")
    rows = {row["fields"]["title"]: row["action_id"] for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"}
    save = lambda name, **data: dispatch(root, {"operation": "action_upsert", "data": {"action_id": rows[name], "action_type": "commitment", "fields": data.pop("fields", {}), **data}})
    clock(NOON), save("Leave for the airport", status="dismissed")
    clock(at(0, "09:10")), record(root, "user", leg(0, "15:00")), save("Go to the gate", status="pending", fields={"due_at": at(0, "14:15")})
    note = _unsettled(ledger, "porto")
    assert "NO ALARM SET" not in note and f'ONE ALARM IS MISSING: "Leave for the airport" for the departure at {at(0)[:10]} 15:00' in note


def test_a_wake_held_back_counts_for_nothing(root, clock):  # noqa: F811  # Round 4, 6
    clock(at(0, "06:10")), record(root, "user", leg(0, "09:00")), move(root, at(0, "09:05"))
    clock(at(0, "09:06")), record(root, "user", leg(0, "09:15"))
    assert at(0, "09:15") in " ".join(problems(root)) and "tell the owner now" in " ".join(problems(root))


def test_a_readback_with_its_wake_ends_the_reminder_of_it(root, clock):  # noqa: F811  # Round 4, 7
    clock(at(0, "06:10")), record(root, "user", leg(0, "09:00")), move(root, at(0, "09:05"))
    clock(at(0, "06:20")), record(root, "user", leg(0, "09:15"))
    ledger = Ledger(root)
    item = {**ledger.get("action", "fly")["fields"]["booked_item"], "start": at(0, "09:15"), "end": at(0, "10:15")}
    assert bft.complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "09:05")}], "porto")["wakes"]
    assert "No alarm was set" not in " ".join(problems(root))


# Round 5

def test_off_with_its_booking_isnt_a_no(root, clock):  # noqa: F811  # Round 5, 2
    clock(at(0, "08:50")), record(root, "user", leg(0, status="cancelled")), finish(root, "cancelled")
    clock(at(0, "08:55")), record(root, "user", leg(0, status="scheduled"))
    clock(at(0, "08:56"))
    told = finish(root)["next_step"]
    assert "went off with its booking" in told and "unless the owner asks" not in told and NOON in told


def test_set_after_it_was_told_it_can_be_left_open_too(root, clock):  # noqa: F811  # Round 5, 3
    clock(at(0, "08:20")), record(root, "user", leg(0, "10:00")), move(root, at(0, "07:00"))
    clock(at(0, "08:25"))
    assert move(root, NOON)["wakes"] and not reminder(root)["told_for"]
    clock(at(0, "09:25"))
    assert "isn't closed" in problems(root)[0]


def test_two_that_arent_closed_dont_vouch_for_each_other(root, clock):  # noqa: F811  # Round 5, 4
    clock(at(-1, "12:00"))
    ledger = Ledger(root)
    bft.complete(ledger, "fly", ledger.get("action", "fly")["fields"]["booked_item"], [{"label": "Leave for the airport", "due_at": NOON}, {"label": "Go to the gate", "due_at": at(0, "11:15")}], "porto")
    clock(at(0, "11:31"))
    assert len([text for text in problems(root) if "isn't closed" in text]) == 2


def test_one_that_isnt_closed_is_no_alarm_for_the_next_day(root, clock):  # noqa: F811  # Claude reviewer, 5
    clock(at(-1, "20:00")), record(root, "inbox", leg(1, "09:00"))
    clock(at(0, "10:00"))
    assert at(1, "09:00") in " ".join(problems(root)) and at(1, "06:00") in " ".join(problems(root))
