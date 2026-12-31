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
    record(root, "user", leg(0, status="scheduled"), leg(1, status="scheduled", terminal_departure="2"))
    assert questions(root) == 1  # Rows sent back with something else changed aren't the owner's answer.
    with pytest.raises(ValueError, match="takes_both"):
        record(root, "inbox", leg(1), takes_both=True)
    record(root, "user", leg(1), takes_both=True)
    assert questions(root) == 0
    record(root, "inbox", leg(1, "12:20"))  # Later news about one of them doesn't bring the question back.
    assert questions(root) == 0
    assert "separate" not in str(tf.facts(Ledger(root), "porto"))
    note = _flights(Ledger(root), "porto")["flights_note"]  # The next chat has to know the answer, too.
    assert f"take ZZ 712 on each of these days: {at(0)[:10]}, {at(1)[:10]}. Don't ask again" in note
    record(root, "inbox", leg(3))
    assert questions(root) == 1  # A third one is a new question.


@pytest.mark.parametrize("other", [
    [leg(1, route=("OPO", "LIS"), number="713"), leg(2)],  # Back in between: a commuter.
    [leg(1, number="714")], [leg(1, route=("OPO", "FAO"))], [leg(9)]])
def test_two_flights_that_make_sense_raise_no_question(root, other):
    assert "saved twice" not in str(record(root, "inbox", *other)) and questions(root) == 0


@pytest.mark.parametrize("odd", [{}, {"segment_id": "only-id"}, {"segment_id": 5}, leg(2, segment_id="ZZ712:odd", origin_timezone="bad-zone"), leg(2, segment_id="ZZ712:odd", scheduled_departure="yesterday")])
def test_an_odd_stored_row_neither_breaks_nor_hides_the_question(root, odd):
    record(root, "inbox", leg(1))
    ledger = Ledger(root)
    rows = ledger.get("action", "pa:trip-facts:porto")["fields"]["segments"]
    ledger.put("action", "pa:trip-facts:porto", {"segments": [odd, *rows]})
    shown = tf.facts(ledger, "porto")["segments"]
    assert shown[0] == odd and [("twice" in row) for row in shown] == [False, True, True]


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


def remind(root, day):
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "status": "pending", "fields": {"due_at": at(day, "09:30")}}})


@pytest.mark.parametrize("day", [1, -1, 3, -3, 5, 7])
def test_after_the_choice_the_reminder_and_the_leave_time_belong_to_the_day_taken(root, day):
    record(root, "inbox", leg(day))
    assert trips.session_note(Ledger(root)).count("saved twice") == 1
    if day < 0:
        remind(root, day)
        assert outdated_reminders(Ledger(root), "porto") == []  # Set for the earlier day: in time for both.
    record(root, "user", leg(0, status="cancelled"))
    if day > 0:  # Set for the earlier day already: nothing to ask.
        [doubt] = outdated_reminders(Ledger(root), "porto")
        assert "Don't cancel the reminder" in doubt["problem"]
        remind(root, day)
    assert outdated_reminders(Ledger(root), "porto") == []  # Not asked again.
    assert tw.status(Ledger(root), "porto")["leave_by"]["at"][:10] == at(day)[:10]
    assert [row["departure_at"][:10] for row in tw.departures(Ledger(root))] == [at(day)[:10]] and "saved twice" not in trips.session_note(Ledger(root))


@pytest.mark.parametrize("day", [2, -3])
def test_the_booked_day_stays_if_the_mail_was_wrong(root, day):
    record(root, "inbox", leg(day))
    record(root, "user", leg(day, status="cancelled"))
    assert outdated_reminders(Ledger(root), "porto") == [] and tw.status(Ledger(root), "porto")["leave_by"]["at"][:10] == at(0)[:10]
    told = tw.disruption(Ledger(root), "porto")
    assert told["changed_legs"][0]["also_saved_for"] == at(0) and "they need no other flight" in told["next_step"]


def test_both_taken_and_one_cancelled_calls_its_reminder_off(root):
    record(root, "inbox", leg(1))
    record(root, "user", leg(1), takes_both=True)
    record(root, "user", leg(0, status="cancelled"))
    [doubt] = outdated_reminders(Ledger(root), "porto")
    assert "which one they take" not in doubt["problem"]


@pytest.mark.parametrize("day", [1, 3, -1])
def test_a_new_time_for_the_day_taken_still_reaches_its_reminder(root, day):
    record(root, "inbox", leg(day))
    record(root, "user", leg(0, status="cancelled"))
    remind(root, day)
    assert outdated_reminders(Ledger(root), "porto") == []
    record(root, "inbox", leg(day, "10:00"))
    [doubt] = outdated_reminders(Ledger(root), "porto")
    assert f"now leaves at {at(day, '10:00')}" in doubt["problem"]
    remind(root, day)
    assert outdated_reminders(Ledger(root), "porto") == []


def test_an_open_time_for_the_day_taken_is_told_at_its_reminder(root):
    from personal_assistant.booking_follow_through import open_question
    record(root, "inbox", leg(1))
    record(root, "user", leg(0, status="cancelled"))
    record(root, "user", leg(1))
    remind(root, 1)
    record(root, "inbox", leg(1, "10:00"))
    [doubt] = outdated_reminders(Ledger(root), "porto")
    assert "NOT SETTLED" in doubt["problem"] and "work out its time for the departure at" in doubt["problem"]
    remind(root, 1)
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    assert outdated_reminders(Ledger(root), "porto") == [] and "NOT SETTLED" in open_question(Ledger(root), row)


def test_a_reminder_saved_again_for_another_reason_is_still_checked(root):
    record(root, "inbox", leg(-1))
    record(root, "user", leg(0, status="cancelled"))
    remind(root, 0)  # Saved after the answer, but for the wrong day.
    [doubt] = outdated_reminders(Ledger(root), "porto")
    assert at(-1) in doubt["problem"] and "too late to leave" in doubt["problem"]


def retitle(root):
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "fields": {"title": "Leave home", "for_departure": [at(9)]}}})


def problems(root):
    return [row["problem"] for row in outdated_reminders(Ledger(root), "porto")]


def take(root, *days, off):
    """The owner takes one of the days, and the reminder is set for it."""
    record(root, "user", leg(off, status="cancelled"))
    remind(root, days[0])
    assert problems(root) == []


def test_another_title_doesnt_confirm_the_time(root):  # Codex 3
    record(root, "inbox", leg(3))
    take(root, 3, off=0)
    record(root, "inbox", leg(3, "10:00"))
    retitle(root)
    [doubt] = problems(root)
    assert f"now leaves at {at(3, '10:00')}" in doubt


def test_the_day_taken_is_cancelled_for_yet_another_one(root):  # Codex 2
    record(root, "inbox", leg(3))
    take(root, 3, off=0)
    record(root, "inbox", leg(5))
    record(root, "inbox", leg(3, status="cancelled"))
    [doubt] = problems(root)
    assert at(5)[:10] in doubt
    remind(root, 5)
    assert problems(root) == []


def test_the_owner_goes_back_to_the_booked_day(root):  # Codex 8
    record(root, "inbox", leg(3))
    take(root, 3, off=0)
    record(root, "user", leg(0, status="scheduled"))
    record(root, "user", leg(3, status="cancelled"))
    [doubt] = problems(root)
    assert f"now leaves at {at(0)}" in doubt


def test_an_earlier_day_is_rejected_after_the_reminder_was_set_for_it(root):  # Codex 8, in reverse
    record(root, "inbox", leg(-3))
    remind(root, -3)
    record(root, "user", leg(-3, status="cancelled"))
    [doubt] = problems(root)
    assert f"now leaves at {at(0)}" in doubt


def test_a_new_open_day_names_the_pair_that_is_live(root):  # Codex 6
    record(root, "inbox", leg(4))
    take(root, 4, off=0)
    record(root, "inbox", leg(3))
    [doubt] = problems(root)
    assert at(3)[:10] in doubt and at(4)[:10] in doubt and at(0)[:10] not in doubt


def test_every_reminder_of_the_booking_is_judged(root):  # Codex 10
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "09:00")}, {"label": "Check in", "due_at": at(-1, "12:00")}], "porto")
    assert problems(root) == []
    record(root, "inbox", leg(-1))
    assert len(problems(root)) == 2
    record(root, "user", leg(-1, status="cancelled"))
    assert problems(root) == []


def test_taking_both_settles_only_the_day(root):  # Codex 1
    record(root, "inbox", leg(0, "08:00"), leg(3))
    record(root, "user", leg(0), takes_both=True)
    note = _flights(Ledger(root), "porto")["flights_note"]
    assert "is saved twice" not in note and "08:00" in note and "NOT SETTLED" in note
    assert tw.status(Ledger(root), "porto")["leave_by"]["at"][11:16] == "05:30"


def test_taking_both_answers_only_for_the_two_that_were_asked_about(root):  # Codex 7
    record(root, "inbox", leg(1), leg(4))
    record(root, "user", leg(0), leg(1), takes_both=True)
    note = _flights(Ledger(root), "porto")["flights_note"]
    assert note.count("is saved twice") == 1 and at(4)[:10] in note.split("is saved twice")[1]


def test_no_replacement_is_claimed_for_flights_that_are_two(root):  # Codex 4
    record(root, "inbox", leg(4))
    record(root, "user", leg(0), takes_both=True)
    record(root, "user", leg(0, status="cancelled"))
    [lost] = tw.disruption(Ledger(root), "porto")["changed_legs"]
    assert lost["reason"] == "cancelled" and "also_saved_for" not in lost


def test_a_report_on_the_other_day_counts_too(root):  # Codex b1
    record(root, "inbox", leg(-2))
    remind(root, -2)
    record(root, "user", leg(-2))
    remind(root, -2)
    record(root, "inbox", leg(-2, "08:00"))
    [doubt] = problems(root)
    assert "08:00" in doubt and "is saved twice" in doubt


def readback(root, day, clock, due, label="Leave for the airport"):
    ledger = Ledger(root)
    item = {**ledger.get("action", "fly")["fields"]["booked_item"], "start": at(day, clock), "end": at(day, f"{int(clock[:2]) + 1}:00")}
    ledger.put("action", "fly", {"booked_item": item})
    return complete(ledger, "fly", item, [{"label": label, "due_at": due}], "porto")


def reminder(root):
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    return row["fields"]


def test_the_old_readback_once_more_doesnt_undo_a_correction(root):  # Codex b2
    record(root, "inbox", leg(2))
    take(root, 2, off=0)
    told = readback(root, 0, "12:00", at(0, "09:00"))
    assert reminder(root)["due_at"] == at(2, "09:30") and "was corrected" in told["next_step"] and problems(root) == []


def test_a_rebooking_is_ahead_of_the_stored_flight_until_that_catches_up(root):  # Codex b3 and b6
    for _ in range(2):  # The same readback twice changes nothing.
        readback(root, 0, "15:00", at(0, "11:30"))
        assert problems(root) == []
    record(root, "user", leg(0, "15:00"))
    assert problems(root) == []
    record(root, "user", leg(0))
    [doubt] = problems(root)
    assert f"now leaves at {at(0)}" in doubt


def test_the_owners_word_for_the_stored_time_beats_an_earlier_readback(root):  # Codex c1
    readback(root, 0, "16:00", at(0, "13:30"))
    assert problems(root) == []
    record(root, "user", leg(0, status="scheduled"))
    [doubt] = problems(root)
    assert f"now leaves at {at(0)}" in doubt


def test_the_old_readback_finds_a_reminder_that_was_moved_and_renamed(root):  # Codex c2
    record(root, "inbox", leg(0, "08:30"))
    record(root, "user", leg(0, "08:30"))
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "fields": {"title": "Taxi to LIS", "due_at": at(0, "06:00")}}})
    readback(root, 0, "12:00", at(0, "09:00"))
    assert (reminder(root)["due_at"], reminder(root)["title"]) == (at(0, "06:00"), "Taxi to LIS") and problems(root) == []


def test_a_correction_after_a_rebooking_and_a_report_holds(root):  # Codex c3
    readback(root, 0, "14:00", at(0, "11:30"))
    record(root, "inbox", leg(0, "13:00"))
    assert len(problems(root)) == 1
    remind(root, 0)
    assert problems(root) == []


def move(root, due, **fields):
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    return dispatch(root, {"operation": "action_upsert", "data": {"action_id": row["action_id"], "action_type": "commitment", "status": "pending", "fields": {"due_at": due, **fields}}})


def test_a_reminder_moved_before_the_flight_says_what_to_save(root):  # Review 1
    told = move(root, at(0, "13:00"))
    assert "record_facts" in told["next_step"] and "wakes" not in told and "now leaves at" not in told["next_step"]
    record(root, "user", leg(0, "15:00"))
    assert len(problems(root)) == 1
    told = move(root, at(0, "13:00"))
    assert problems(root) == [] and told["wakes"][0]["trigger"]["at"] == at(0, "13:00")  # Only now it can be armed.


def test_a_reminder_for_after_the_departure_is_kept_once_it_is_saved_again(root):  # Review 1
    assert "wakes" not in move(root, at(0, "14:00")) and len(problems(root)) == 1
    assert move(root, at(0, "14:00"))["wakes"] and problems(root) == []
    record(root, "inbox", leg(0))
    retitle(root)
    assert problems(root) == []
    move(root, at(0, "14:30"))
    assert len(problems(root)) == 1  # Another time is another decision.


def test_the_same_time_again_isnt_meant_for_after_the_departure_unless_pa_asked(root):  # Review, second look
    record(root, "user", leg(0, "08:00"))
    told = move(root, at(0, "09:00"))  # "The same one if it still fits": it doesn't.
    assert "too late to leave" in told["next_step"] and "wakes" not in told


def test_a_renamed_reminder_is_found_before_another_one_at_that_time(root):
    ledger = Ledger(root)
    item = ledger.get("action", "fly")["fields"]["booked_item"]
    both = [{"label": "Leave for the airport", "due_at": at(0, "09:00")}, {"label": "Pack", "due_at": at(0, "07:00")}]
    complete(ledger, "fly", item, both, "porto")
    rows = {row["fields"]["title"]: row["action_id"] for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"}
    save = lambda name, **fields: dispatch(root, {"operation": "action_upsert", "data": {"action_id": rows[name], "action_type": "commitment", "fields": fields}})
    save("Leave for the airport", title="Taxi", due_at=at(0, "06:00")), save("Pack", title="Bags", due_at=at(0, "09:00"))
    complete(Ledger(root), "fly", item, both, "porto")
    assert {row["fields"]["title"]: row["fields"]["due_at"] for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking" and row["status"] == "pending"} == {
        "Taxi": at(0, "06:00"), "Bags": at(0, "09:00")}


def test_an_odd_readback_doesnt_stop_a_booking(root):
    ledger = Ledger(root)
    [row] = [row for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"]
    ledger.put("action", row["action_id"], {"readback": "mail"})
    readback(root, 0, "12:00", at(0, "08:45"))
    assert reminder(root)["due_at"] == at(0, "08:45")


def test_the_old_readback_leaves_a_handled_reminder_alone(root):
    move(root, at(0, "09:15"))
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    Ledger(root).put("action", row["action_id"], {}, status="dismissed")
    readback(root, 0, "12:00", at(0, "09:00"))
    after = Ledger(root).get("action", row["action_id"])
    assert (after["status"], after["fields"]["due_at"]) == ("dismissed", at(0, "09:15"))


def test_a_new_readback_time_drops_the_owners_exception(root):
    move(root, at(0, "14:00")), move(root, at(0, "14:00"))
    assert reminder(root)["after_departure"] is True
    readback(root, 0, "12:00", at(0, "08:30"))
    assert "after_departure" not in reminder(root)


def test_a_dismissed_reminder_comes_back_with_the_same_check(root):
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    Ledger(root).put("action", row["action_id"], {}, status="dismissed")
    record(root, "user", leg(0, "08:00"))
    told = move(root, at(0, "09:00"))
    assert "wakes" not in told and "too late to leave" in told["next_step"]


def test_the_earliest_of_three_open_days_counts_for_the_reminder(root):
    record(root, "inbox", leg(-2), leg(-4))
    remind(root, -2)
    [doubt] = problems(root)
    assert at(-4)[:10] in doubt
    remind(root, -4)
    assert problems(root) == []


def test_what_is_open_on_the_other_day_is_said_when_it_rings(root):
    from personal_assistant.booking_follow_through import open_question
    record(root, "user", leg(-2))
    record(root, "inbox", leg(-2, "10:00", status="cancelled"))
    remind(root, -2)
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking"]
    said = open_question(Ledger(root), row)
    assert said.count("is saved twice") == 1 and "CANCELLED" in said


def ringing(root, action_id=None):
    from personal_assistant.booking_follow_through import open_question
    [row] = [row for row in Ledger(root).list("action") if row["fields"].get("reminder_kind") == "booking" and (action_id is None or row["action_id"].startswith(action_id))]
    return open_question(Ledger(root), row)


def test_all_three_open_days_are_said_also_from_the_first_one(root):
    record(root, "inbox", leg(2))
    record(root, "user", leg(4))
    record(root, "inbox", leg(4, "10:00", status="cancelled"))
    said = ringing(root)
    assert all(at(day)[:10] in said for day in (0, 2, 4)) and "CANCELLED" in said


def test_a_day_in_between_doesnt_mix_two_bookings(root):
    ledger = Ledger(root)
    item = {"kind": "flight", "title": "Flight ZZ 712 Lisbon-Porto", "start": at(4), "end": at(4, "13:00"), "timezone": "Atlantic/Reykjavik", "location": "LIS", "reference": "MADE-UP-8"}
    ledger.put("action", "fly2", {"title": item["title"], "booked_item": item}, status="confirmed", action_type="commitment", trip_id="porto")
    complete(ledger, "fly2", item, [{"label": "Leave for the airport", "due_at": at(4, "09:00")}], "porto")
    record(root, "user", leg(4))
    record(root, "inbox", leg(2))
    record(root, "inbox", leg(0, "10:00", status="cancelled"))
    assert "CANCELLED" in ringing(root, "fly:") and "CANCELLED" not in ringing(root, "fly2:")
    assert at(0)[:10] not in ringing(root, "fly2:") and at(2)[:10] in ringing(root, "fly2:")  # Nobody is asked to give up the other booking's flight.
    assert not any(at(0)[:10] in row["problem"] for row in outdated_reminders(Ledger(root), "porto") if row["action_id"].startswith("fly2:"))


def test_a_reminder_from_before_says_everything_that_is_open(root):
    ledger = Ledger(root)
    [row] = [row for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"]
    ledger.put("action", row["action_id"], {}, remove=["for_departure", "readback"])
    record(root, "user", leg(2))
    record(root, "inbox", leg(2, "10:00", status="cancelled"))
    record(root, "inbox", leg(0, "08:00"))
    [doubt] = problems(root)
    assert "08:00" in doubt and "CANCELLED" in doubt


def test_with_three_days_both_have_to_be_named(root):
    record(root, "inbox", leg(1), leg(4))
    with pytest.raises(ValueError, match="more than two days"):
        record(root, "user", leg(1), takes_both=True)


def test_two_trips_that_leave_at_the_same_time_both_get_their_line(root):
    from personal_assistant.daily_ops.trip_context import leave_by_alerts
    rows = [{"trip_id": name, "departure_at": at(0, clock), "other_day_at": at(2, clock), "leave_by_at": at(0, "09:30"), "carrier": "ZZ", "number": number} for name, clock, number in (("a", "12:00", "712"), ("b", "13:00", "99"))]
    told = leave_by_alerts({"timezone": "UTC", "travel": {"leave_by": True}}, [], dt.datetime.fromisoformat(at(0, "09:00")), lambda *a: None, departures=rows)
    assert len(told) == 2 and len({row["key"] for row in told}) == 2


def test_other_records_keep_a_field_named_readback(root):
    dispatch(root, {"operation": "action_upsert", "data": {"action_id": "note-1", "action_type": "note", "status": "pending", "fields": {"title": "Entry", "readback": {"id": "e1"}}}})
    assert Ledger(root).get("action", "note-1")["fields"]["readback"] == {"id": "e1"}


@pytest.mark.parametrize("start", ["12:00", "13:00+01:00"])
def test_the_old_mail_doesnt_beat_the_move(root, start):  # Review 2
    record(root, "user", leg(0, "08:00"))
    ledger = Ledger(root)
    item = {**ledger.get("action", "fly")["fields"]["booked_item"], "start": at(0) if start == "12:00" else at(0, "13:00").replace("+00:00", "+01:00")}
    complete(ledger, "fly", item, [{"label": "Leave for the airport", "due_at": at(0, "09:30")}], "porto")
    [doubt] = problems(root)
    assert at(0, "08:00") in doubt


def test_the_owners_word_counts_after_a_move_too(root):  # Review 3
    record(root, "user", leg(0, "10:00"))
    readback(root, 0, "16:00", at(0, "13:00"))
    assert problems(root) == []
    record(root, "user", leg(0, "10:00"))
    [doubt] = problems(root)
    assert at(0, "10:00") in doubt


@pytest.mark.parametrize("notes", [{"for_departure": ["soon"]}, {"readback": {"start": 5}}, {"for_departure": "x", "readback": "y"}])
def test_a_damaged_note_breaks_nothing(root, notes):  # Review 4
    ledger = Ledger(root)
    [row] = [row for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"]
    ledger.put("action", row["action_id"], notes)
    dispatch(root, {"operation": "next_action", "data": {}})
    problems(root)
    move(root, at(0, "09:15"))
    assert reminder(root)["due_at"] == at(0, "09:15")


def test_a_new_reminder_isnt_taken_for_a_moved_one(root):  # Review 5
    move(root, at(0, "10:00"), title="Taxi")
    readback(root, 0, "12:00", at(0, "09:00"), label="Check in")
    assert "Check in" in {row["fields"]["title"] for row in Ledger(root).list("action") if row["status"] == "pending" and row["fields"].get("reminder_kind") == "booking"}


def test_a_reported_time_with_takes_both_settles_only_the_day(root):  # Codex b4
    record(root, "inbox", leg(0, "16:00"), leg(3))
    record(root, "user", leg(0, "16:00"), takes_both=True)
    note = _flights(Ledger(root), "porto")["flights_note"]
    assert "is saved twice" not in note and "but a newer report" in note
    assert tw.status(Ledger(root), "porto")["leave_by"]["at"][11:16] == "09:30"


def test_a_slightly_earlier_report_is_told_at_the_reminder(root):  # Codex b5
    remind(root, 0)
    record(root, "inbox", leg(0, "11:50"))
    [doubt] = problems(root)
    assert "11:50" in doubt


def test_a_check_in_reminder_from_before_this_version_isnt_too_late_unnoticed(root):  # Codex b7
    ledger = Ledger(root)
    [row] = [row for row in ledger.list("action") if row["fields"].get("reminder_kind") == "booking"]
    ledger.put("action", row["action_id"], {"due_at": at(-1)}, remove=["for_departure", "readback"])
    record(root, "inbox", leg(-1))
    assert len(problems(root)) == 1


def test_the_one_line_is_the_flights_own(root):  # Codex b8
    record(root, "inbox", leg(3))
    record(root, "user", leg(0, status="cancelled"))
    [line] = lines(root, at(3, "09:00"), ("Planning meeting", at(3, "11:30")), ("Flight ZZ 712", at(3)))
    assert "Flight ZZ 712" in line


@pytest.mark.parametrize("others", [[leg(1, route=("OPO", "LIS"), number="713"), leg(4)], [leg(4, route=("LIS", "FAO"))]])
def test_a_flight_that_isnt_the_same_one_keeps_no_reminder(root, others):  # Codex 5
    record(root, "inbox", *others)
    record(root, "user", leg(0, status="cancelled"))
    [doubt] = problems(root)
    assert "Don't cancel the reminder" not in doubt and "which one they take" not in doubt


def test_a_real_cancellation_is_never_hidden_from_a_weekly_traveller(root):
    record(root, "inbox", leg(7))
    record(root, "inbox", leg(0, status="cancelled"), leg(7))
    told = tw.disruption(Ledger(root), "porto")
    assert [row["reason"] for row in told["changed_legs"]] == ["cancelled"] and told["changed_legs"][0]["also_saved_for"] == at(7)


def test_two_flights_with_their_own_bookings_are_two(root):
    ledger = Ledger(root)
    item = {"kind": "flight", "title": "Flight ZZ 712 Lisbon-Porto", "start": at(7), "end": at(7, "13:00"), "timezone": "Atlantic/Reykjavik", "location": "LIS", "reference": "MADE-UP-8"}
    ledger.put("action", "fly2", {"title": item["title"], "booked_item": item}, status="confirmed", action_type="commitment", trip_id="porto")
    complete(ledger, "fly2", item, [{"label": "Leave for the airport", "due_at": at(7, "09:00")}], "porto")
    record(root, "inbox", leg(7))
    assert questions(root) == 0 and outdated_reminders(Ledger(root), "porto") == []
    record(root, "user", leg(0, "13:00"))  # One of them moves: its booking still shows the old time.
    assert questions(root) == 0
    [doubt] = outdated_reminders(Ledger(root), "porto")
    assert f"now leaves at {at(0, '13:00')}" in doubt["problem"]
    record(root, "user", leg(0, "13:00", status="cancelled"))
    assert ["booking" in row["problem"] and "which one" not in row["problem"] for row in outdated_reminders(Ledger(root), "porto")] == [True]


def lines(root, clock, *events):
    from personal_assistant.daily_ops.trip_context import leave_by_alerts
    now = dt.datetime.fromisoformat(clock)
    events = [{"id": str(n), "summary": title, "start": {"dateTime": start}, "end": {"dateTime": start}} for n, (title, start) in enumerate(events)]
    return [row["line"] for row in leave_by_alerts({"timezone": "UTC", "travel": {"leave_by": True}}, events, now, lambda *a: None, departures=tw.departures(Ledger(root), now.isoformat()))]


def test_the_day_plan_speaks_up_without_a_calendar_entry_for_the_earlier_day(root):
    record(root, "inbox", leg(-3))
    [line] = lines(root, at(-3, "09:00"))
    assert "flight ZZ 712" in line and "09:30" in line and "day not settled" in line
    assert lines(root, at(-3, "08:00")) == [] == lines(root, at(-3, "12:30"))


def test_the_day_plan_still_speaks_up_once_the_earlier_day_is_taken(root):  # Codex 9
    record(root, "inbox", leg(-3))
    record(root, "user", leg(0, status="cancelled"))
    [line] = lines(root, at(-3, "09:00"))
    assert "flight ZZ 712" in line and "09:30" in line and "not settled" not in line
    [line] = lines(root, at(-3, "09:00"), ("Flight ZZ 712", at(-3)))  # Moved in the calendar, too: one line.
    assert "Flight ZZ 712" in line


def test_the_line_without_an_entry_names_everything_that_is_open(root):  # Codex 13
    record(root, "inbox", leg(-3))
    record(root, "user", leg(-3))
    record(root, "inbox", leg(-3, "10:00", status="cancelled"))
    [line] = lines(root, at(-3, "09:00"))
    assert "says cancelled" in line and "day not settled" in line


def test_the_day_plan_doesnt_take_another_entry_for_the_flight(root):
    record(root, "inbox", leg(1))
    [line] = lines(root, at(0, "09:00"), ("Team meeting", at(1, "12:30")))
    assert "Team" not in line
    [line] = lines(root, at(0, "09:00"), ("Flight ZZ 712", at(0)), ("Flight ZZ 712", at(1)))
    assert "day not settled" in line


@pytest.mark.parametrize("day", [1, -1])
def test_the_day_plan_names_both_days(root, day):
    from personal_assistant.daily_ops.trip_context import leave_by_alerts
    record(root, "inbox", leg(day))
    first = min(0, day)
    event = {"id": "e", "summary": "Flight ZZ 712", "start": {"dateTime": at(0)}, "end": {"dateTime": at(0, "13:00")}}
    now = dt.datetime.fromisoformat(at(first, "09:00"))
    rows = [{**row} for row in tw.departures(Ledger(root), now.isoformat())]
    [alert] = leave_by_alerts({"timezone": "UTC", "travel": {"leave_by": True}}, [event], now, lambda *a: None, departures=rows)
    days = [dt.datetime.fromisoformat(at(d)).strftime("%d %b") for d in (0, day)]
    assert all(name in alert["line"] for name in days) and "09:30" in alert["line"]
