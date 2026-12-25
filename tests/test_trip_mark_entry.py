"""An owner says a saved flight is cancelled: the trip has to know it in every later chat (#434)."""
import datetime as dt
import re

import pytest

from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from personal_assistant.trips import import_trip, session_note

DAY = dt.datetime.now(dt.timezone.utc).date()


def ics(flight_day=2, flight_status="CONFIRMED", number="ZZ 712", hour=18):
    def event(uid, summary, start, end, status=""):
        return f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20260101T000000Z\r\nSUMMARY:{summary}\r\nDTSTART:{start}\r\nDTEND:{end}\r\n{status}END:VEVENT\r\n"
    at = lambda days, hour: f"{DAY + dt.timedelta(days=days):%Y%m%d}T{hour:02d}0000Z"
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n"
            + event("early", "Museum", at(1, 9), at(1, 10))
            + event("fly", f"Flight {number} to Lakeside", at(flight_day, hour), at(flight_day, 21), f"STATUS:{flight_status}\r\n" if flight_status else "")
            + event("stay", "Hotel Papillon", at(2, 15), at(4, 11)) + event("tour", "Lantern tour", at(3, 10), at(3, 12))
            + "END:VCALENDAR\r\n").encode()


@pytest.fixture
def ledger(tmp_path):
    result = Ledger(tmp_path)
    import_trip(result, "lake", ics(), title="Lake", timezone="UTC")
    return result


def mark(ledger, entry="ZZ 712", mark="cancelled", quote="ZZ 712 has just been cancelled.", **data):
    return dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {
        "action": "mark_entry", "trip_id": "lake", "entry": entry, "mark": mark, "quote": quote, **data}})


def flight(ledger):
    return next(e for e in ledger.get("trip", "lake")["fields"]["events"] if e["uid"] == "fly")


@pytest.mark.parametrize("entry", ["ZZ 712", "ZZ712", "zz  712", "fly", "Flight ZZ 712 to Lakeside"])
def test_a_reported_cancellation_is_saved_and_named_in_the_next_chat(ledger, entry):
    before = [e for e in ledger.get("trip", "lake")["fields"]["events"] if e["uid"] != "fly"]
    result = mark(ledger, entry)
    assert (result["entry"], result["status"]) == ("Flight ZZ 712 to Lakeside", "CANCELLED")
    assert [item["summary"] for item in result["still_planned"]] == ["Hotel Papillon", "Lantern tour"]
    assert "nothing was changed with a provider" in result["next_step"] and "record_facts" not in result["next_step"]
    stored = flight(ledger)
    assert stored["status"] == "CANCELLED" and stored["said"]["quote"] == "ZZ 712 has just been cancelled." and stored["said"]["at"]
    assert [e for e in ledger.get("trip", "lake")["fields"]["events"] if e["uid"] != "fly"] == before
    assert session_note(ledger).endswith(f"(trip_id lake); CANCELLED: Flight ZZ 712 to Lakeside ({DAY + dt.timedelta(days=2)})")


def test_it_can_be_undone(ledger):
    assert "CANCELLED" not in session_note(ledger)
    mark(ledger)
    assert "still_planned" not in mark(ledger, mark="confirmed", quote="They reinstated it.")
    assert flight(ledger)["status"] == "CONFIRMED" and "CANCELLED" not in session_note(ledger)


@pytest.mark.parametrize(("change", "message"), [
    ({"entry": "ZZ 999"}, "no entry fits"), ({"entry": ""}, "no entry fits"), ({"entry": "ZZ 71"}, "no entry fits"), ({"entry": "1"}, "no entry fits"),
    ({"mark": "moved"}, "mark must be"), ({"quote": " "}, "quote needs"), ({"quote": "x" * 501}, "quote needs"), ({"trip_id": "none"}, "trip not found")])
def test_an_unclear_report_changes_nothing(ledger, change, message):
    before = ledger.get("trip", "lake")["fields"]
    with pytest.raises(ValueError, match=message):
        mark(ledger, **change)
    assert ledger.get("trip", "lake")["fields"] == before


@pytest.mark.parametrize("original", ["CONFIRMED", ""])
def test_the_same_old_calendar_file_does_not_bring_it_back(tmp_path, original):
    ledger = Ledger(tmp_path)
    import_trip(ledger, "lake", ics(flight_status=original), title="Lake", timezone="UTC")
    mark(ledger)
    for _ in range(2):
        import_trip(ledger, "lake", ics(flight_status=original), title="Lake", timezone="UTC")
        assert flight(ledger)["status"] == "CANCELLED" and flight(ledger)["said"]


@pytest.mark.parametrize("change", [{"flight_day": 3}, {"flight_day": 3, "flight_status": ""}, {"hour": 19}, {"flight_status": "TENTATIVE"}, {"number": "ZZ 718"}])
def test_news_from_the_source_replaces_what_the_owner_said(ledger, change):
    mark(ledger)
    for _ in range(2):
        import_trip(ledger, "lake", ics(**change), title="Lake", timezone="UTC")
        assert flight(ledger)["status"] == (change.get("flight_status") or "CONFIRMED") and "said" not in flight(ledger)


@pytest.mark.parametrize(("said", "agrees"), [("confirmed", "CONFIRMED"), ("cancelled", "CANCELLED")])
def test_once_the_source_agrees_its_next_change_counts(tmp_path, said, agrees):
    first = "CANCELLED" if agrees == "CONFIRMED" else "CONFIRMED"
    ledger = Ledger(tmp_path)
    for status in (first, None, agrees, first):
        if status is None:
            mark(ledger, mark=said)
        else:
            import_trip(ledger, "lake", ics(flight_status=status), title="Lake", timezone="UTC")
    assert flight(ledger)["status"] == first


def test_the_same_file_read_in_another_time_zone_is_no_news(ledger):
    mark(ledger)
    import_trip(ledger, "lake", ics(), title="Lake")  # Defaults to another zone.
    assert flight(ledger)["status"] == "CANCELLED"
    days = ics().replace(b"DTSTART:", b"DTSTART;VALUE=DATE:").replace(b"DTEND:", b"DTEND;VALUE=DATE:")
    days = re.sub(rb"(VALUE=DATE:\d{8})T\d{6}Z", rb"\1", days)
    days = re.sub(rb"DTEND[^\r]*\r\n", b"", days)
    import_trip(ledger, "days", days, title="Days", timezone="UTC")
    mark(ledger, trip_id="days")
    import_trip(ledger, "days", days, title="Days")
    assert next(e for e in ledger.get("trip", "days")["fields"]["events"] if e["uid"] == "fly")["status"] == "CANCELLED"


def facts(ledger, **data):
    at = lambda hour: f"{DAY + dt.timedelta(days=2)}T{hour:02d}:00:00+00:00"
    return dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {
        "action": "record_facts", "trip_id": "lake", "source": "user", "carrier": "ZZ", "number": "712", "origin": "AAA", "destination": "BBB",
        "origin_timezone": "UTC", "destination_timezone": "UTC", "scheduled_departure": at(18), "scheduled_arrival": at(21), **data}})


def disruption(ledger):
    return dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {"action": "disruption", "trip_id": "lake"}})


def test_a_stored_flight_gets_the_same_status_and_disruption_sees_it(ledger):
    facts(ledger)
    assert disruption(ledger)["changed_legs"] == []
    assert "record_facts" not in mark(ledger)["next_step"]
    result = disruption(ledger)
    assert [leg["reason"] for leg in result["changed_legs"]] == ["cancelled"]
    assert {item["title"] for item in result["unlinked"]} == {"Hotel Papillon", "Lantern tour"}
    mark(ledger, mark="confirmed", quote="It flies after all.")
    assert disruption(ledger)["changed_legs"] == []


def test_another_stored_flight_is_left_alone(ledger):
    facts(ledger, number="99")
    result = mark(ledger)
    assert "action=record_facts" in result["next_step"]
    result = disruption(ledger)
    assert result["changed_legs"] == [] and [item["summary"] for item in result["cancelled_entries"]] == ["Flight ZZ 712 to Lakeside"]
    assert {item["title"] for item in result["unlinked"]} == {"Hotel Papillon", "Lantern tour"}


def test_disruption_works_from_the_mark_without_flight_facts(ledger):
    assert "unlinked" in disruption(ledger) and "cancelled_entries" not in disruption(ledger)
    mark(ledger)
    result = disruption(ledger)
    assert [item["summary"] for item in result["cancelled_entries"]] == ["Flight ZZ 712 to Lakeside"]
    assert [item["title"] for item in result["unlinked"]] == ["Hotel Papillon", "Lantern tour"]


@pytest.mark.parametrize("stored", [False, True])
def test_nobody_is_told_to_leave_for_a_flight_that_is_off(ledger, stored):
    from personal_assistant.trip_watch import departures
    if stored:
        facts(ledger)
    at = lambda hour: f"{DAY + dt.timedelta(days=2)}T{hour:02d}:00:00+00:00"
    dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {
        "trip_id": "lake", "departure_at": at(18), "arrival_at": at(21), "arrival_timezone": "UTC", "origin_timezone": "UTC", "airport_transfer_minutes": 30}})
    status = lambda: dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {"action": "status", "trip_id": "lake"}})
    assert departures(ledger) and status()["leave_by"]
    mark(ledger, "Lantern tour", quote="The tour is off.")
    assert departures(ledger) and status()["leave_by"]
    mark(ledger)
    assert departures(ledger) == [] and status()["leave_by"] is None and status()["at_airport_by"] is None
    assert not {"leave_by", "at_airport_by"} & {moment["key"] for moment in status()["moments"]}
    import_trip(ledger, "lake", ics(flight_status="TENTATIVE"), title="Lake", timezone="UTC")  # News from the source ends the mark.
    assert departures(ledger) and status()["leave_by"] and disruption(ledger)["changed_legs"] == []


def entry(uid, summary, start, **more):
    return {"uid": uid, "summary": summary, "start": start, "all_day": False, "timezone": "UTC", "status": "CONFIRMED", **more}


@pytest.mark.parametrize(("other", "hour", "stored"), [
    ("Taxi to the airport for ZZ 712", 16, True), ("Call with Ann", 18, True), ("Call with Ann", 18, False), ("Flight ZZ 714 to Lakeside", 18, False)])
def test_calling_off_something_else_leaves_the_flight_alone(tmp_path, other, hour, stored):
    from personal_assistant.trip_watch import departures
    ledger = Ledger(tmp_path)
    at = lambda h: f"{DAY + dt.timedelta(days=2)}T{h:02d}:00:00+00:00"
    events = [entry("o", other, at(hour))] + ([] if other == "Call with Ann" else [entry("f", "Flight ZZ 712 to Lakeside", at(18))])
    ledger.put("trip", "lake", {"events": events}, title="Lake")
    if stored:
        facts(ledger)
    dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {"trip_id": "lake", "departure_at": at(18), "arrival_at": at(21), "arrival_timezone": "UTC", "origin_timezone": "UTC"}})
    mark(ledger, "o", quote="That one is off.")
    assert len(departures(ledger)) == 1 and disruption(ledger)["changed_legs"] == []


def test_the_mark_leaves_the_stored_flight_itself_untouched(ledger):
    facts(ledger, source="inbox")
    raw = lambda: ledger.get("action", "pa:trip-facts:lake")["fields"]
    before = raw()
    mark(ledger)
    assert raw() == before and disruption(ledger)["changed_legs"]
    facts(ledger, source="inbox")  # The same facts again, without a status.
    assert disruption(ledger)["changed_legs"]


def test_the_owner_can_overrule_an_older_cancellation_but_not_a_later_one(ledger):
    facts(ledger, status="cancelled")
    assert disruption(ledger)["changed_legs"]
    mark(ledger, mark="confirmed", quote="They reinstated it.")
    assert disruption(ledger)["changed_legs"] == []
    facts(ledger, status="cancelled")
    assert disruption(ledger)["changed_legs"]


def test_an_all_day_flight_entry_counts_for_its_day(tmp_path):
    ledger = Ledger(tmp_path)
    day = lambda n: str(DAY + dt.timedelta(days=n))
    ledger.put("trip", "lake", {"events": [entry("a", "ZZ712便", day(2), all_day=True), entry("b", "ZZ712便", day(5), all_day=True)]}, title="Lake")
    facts(ledger)
    mark(ledger, "b", quote="Off.")
    assert disruption(ledger)["changed_legs"] == []
    mark(ledger, "a", quote="Off.")
    assert disruption(ledger)["changed_legs"]


def test_an_import_says_when_it_ends_a_mark(ledger):
    mark(ledger)
    again = lambda **change: import_trip(ledger, "lake", ics(**change), title="Lake", timezone="UTC")
    assert "owner_marks_ended" not in again()
    ended = again(number="ZZ 718")
    assert [(item["entry"], item["owner_said"], item["now"]) for item in ended["owner_marks_ended"]] == [("Flight ZZ 718 to Lakeside", "CANCELLED", "CONFIRMED")]
    assert "tell them" in ended["owner_marks_note"] and "owner_marks_ended" not in again(number="ZZ 718")


def test_a_booking_of_ours_after_the_cancelled_flight_is_listed_as_ours(ledger):
    start = f"{DAY + dt.timedelta(days=3)}T19:00:00+00:00"
    event = entry("pa-booking:a1", "Dinner at Osteria", start, booking_action_id="a1")
    ledger.put("trip", "lake", {"events": [*ledger.get("trip", "lake")["fields"]["events"], event]})
    mark(ledger)
    result = disruption(ledger)
    assert [(item["booking_action_id"], item["title"]) for item in result["affected"]] == [("a1", "Dinner at Osteria")]
    assert "Dinner at Osteria" not in [item["title"] for item in result["unlinked"]]


def test_a_cancelled_stay_that_is_still_running_is_named(tmp_path):
    ledger = Ledger(tmp_path)
    day = lambda n: str(DAY + dt.timedelta(days=n))
    ledger.put("trip", "lake", {"events": [entry("h", "Hotel Papillon", day(-3), end=day(4), all_day=True, status="CANCELLED"), entry("t", "Tour", day(2), all_day=True)]}, title="Lake")
    assert "CANCELLED: Hotel Papillon" in session_note(ledger)


def test_two_fitting_entries_are_listed_even_when_one_repeats(tmp_path):
    ledger = Ledger(tmp_path)
    ledger.put("trip", "lake", {"events": [entry("d", "Breakfast tour", str(DAY), all_day=True, rrule=[{"value": "FREQ=DAILY", "params": {}}]), entry("l", "Lantern tour", str(DAY), all_day=True)]}, title="Lake")
    with pytest.raises(ValueError, match="more than one entry fits.*uid d.*uid l"):
        mark(ledger, "tour")


def test_a_booking_keeps_the_mark_and_its_reminders_are_named(ledger):
    from personal_assistant.trips import add_booked_item
    start = f"{DAY + dt.timedelta(days=3)}T19:00:00+00:00"
    item = {"title": "Dinner at Osteria", "start": start, "timezone": "UTC"}
    ledger.put("action", "a1", {"title": "Dinner"}, status="completed", action_type="note")
    add_booked_item(ledger, "lake", item, "a1")
    ledger.put("action", "r1", {"title": "Leave for dinner", "reminder_kind": "booking", "booking_action_id": "a1", "due_at": start}, status="pending", action_type="commitment")
    ledger.put("action", "r2", {"title": "Leave for the show", "reminder_kind": "booking", "booking_action_id": "a2", "due_at": start}, status="pending", action_type="commitment")
    result = mark(ledger, "Dinner at Osteria", quote="The dinner is off.")
    assert [row["action_id"] for row in result["reminders"]] == ["r1"] and "set each one's status to cancelled" in result["next_step"]
    add_booked_item(ledger, "lake", item, "a1")
    dinner = lambda: next(e for e in ledger.get("trip", "lake")["fields"]["events"] if e.get("booking_action_id") == "a1")
    assert dinner()["status"] == "CANCELLED"
    facts(ledger)
    mark(ledger)
    assert disruption(ledger)["affected"] == []
    add_booked_item(ledger, "lake", {**item, "start": start.replace("T19", "T20")}, "a1")
    assert dinner()["status"] == "CONFIRMED"


def test_a_repeating_entry_is_refused_and_still_counts_as_planned(tmp_path):
    ledger = Ledger(tmp_path)
    event = lambda uid, name, day, **more: {"uid": uid, "summary": name, "start": str(DAY + dt.timedelta(days=day)), "all_day": True, "status": "CONFIRMED", **more}
    ledger.put("trip", "lake", {"events": [event("b", "Breakfast tour", -5, rrule=[{"value": "FREQ=DAILY", "params": {}}]), event("f", "Ferry", 1)]}, title="Lake")
    with pytest.raises(ValueError, match="repeats"):
        mark(ledger, "Breakfast tour")
    assert [item["summary"] for item in mark(ledger, "Ferry", quote="No ferry.")["still_planned"]] == ["Breakfast tour"]


def test_linked_work_pauses_only_when_the_status_changes(ledger):
    ledger.put("action", "x", {"title": "Pack", "source_record_id": flight(ledger)["source_record_id"]}, status="pending", action_type="note")
    mark(ledger, mark="confirmed", quote="Yes, it flies.")
    assert ledger.get("action", "x")["status"] == "pending"
    mark(ledger)
    assert ledger.get("action", "x")["status"] == "paused"


def test_exports_say_cancelled_and_never_carry_the_owners_words(ledger, tmp_path):
    from personal_assistant.trips import export_trip
    mark(ledger, quote="Those idiots cancelled ZZ 712.")
    export_trip(ledger, "lake", tmp_path / "out")
    text = "".join(path.read_text() for path in (tmp_path / "out").iterdir())
    assert "### CANCELLED: Flight ZZ 712 to Lakeside" in text and "### Hotel Papillon" in text and "STATUS:CANCELLED" in text and "idiots" not in text


def test_the_note_names_three_and_counts_the_rest(tmp_path):
    ledger = Ledger(tmp_path)
    ledger.put("trip", "lake", {"events": [{"summary": f"Entry\n{n} " + "x" * 60, "start": str(DAY), "all_day": True, "status": "CANCELLED"} for n in range(5)]}, title="Lake")
    line = session_note(ledger).splitlines()[-1]
    assert line.count("Entry") == 3 and line.endswith(" and 2 more") and len(line) < 300


def test_a_second_report_still_outlives_the_old_file_and_leaves_out_what_is_already_off(ledger):
    mark(ledger, "Lantern tour", quote="The tour is off.")
    assert [item["summary"] for item in mark(ledger)["still_planned"]] == ["Hotel Papillon"]
    mark(ledger, quote="As I said, ZZ 712 is cancelled.")
    import_trip(ledger, "lake", ics(), title="Lake", timezone="UTC")
    assert flight(ledger)["status"] == "CANCELLED"


def test_what_is_over_is_not_named_and_a_missing_quote_is_an_input_error(tmp_path, ledger):
    with pytest.raises(ValueError, match="quote needs"):
        dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {"action": "mark_entry", "trip_id": "lake", "entry": "fly", "mark": "cancelled"}})
    (tmp_path / "other").mkdir()
    other = Ledger(tmp_path / "other")
    other.put("trip", "lake", {"events": [{"summary": name, "start": str(DAY + dt.timedelta(days=day)), "all_day": True, "status": "CANCELLED"} for name, day in (("Old", -4), ("New", 2))]}, title="Lake")
    assert "New" in session_note(other) and "Old" not in session_note(other)


def test_disruption_lists_each_entry_once_and_only_what_a_called_off_flight_can_touch(ledger):
    at = lambda day, hour: f"{DAY + dt.timedelta(days=day)}T{hour:02d}:00:00+00:00"
    events = [*ledger.get("trip", "lake")["fields"]["events"], entry("back", "Flight ZZ 713 home", at(4, 12)), entry("old", "Flight ZZ 700", at(-3, 9)), entry("spa", "Spa", at(3, 15))]
    ledger.put("trip", "lake", {"events": events})
    facts(ledger)
    mark(ledger, "spa", quote="No spa.")
    mark(ledger, "old", quote="I never took ZZ 700.")
    assert "cancelled_entries" not in disruption(ledger)  # Neither the spa nor a flight that is long over.
    mark(ledger)
    assert "cancelled_entries" not in disruption(ledger)  # The stored flight covers this one.
    mark(ledger, "back", quote="ZZ 713 is off as well.")
    result = disruption(ledger)
    assert [item["summary"] for item in result["cancelled_entries"]] == ["Flight ZZ 713 home"]
    titles = [item["title"] for item in result["unlinked"]]
    assert sorted(titles) == ["Hotel Papillon", "Lantern tour"]


def test_a_flight_that_has_landed_stays_landed(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger, status="landed")
    mark(ledger)
    assert stored(ledger, "lake")["segments"][0]["status"] == "landed"


def test_when_the_calendar_agrees_the_flight_stays_off(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    mark(ledger)
    result = import_trip(ledger, "lake", ics(flight_status="CANCELLED"), title="Lake", timezone="UTC")
    assert "owner_marks_ended" not in result and "said" not in flight(ledger)
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled" and disruption(ledger)["changed_legs"]


@pytest.mark.parametrize("title", ["ZZ712便", "KE123편", "Fly to Lakeside", "ICN-CJU", "Korean Air to Jeju", "Flug nach Lakeside", "JAL 712", "easyJet 8123", "Seoul → Jeju", "ZZ 712 (hotel transfer included)"])
@pytest.mark.parametrize("beside", ["Hotel check-in", "Call with Ann", "Taxi for ZZ 712"])
def test_without_flight_facts_the_flight_is_recognised_by_its_title(tmp_path, title, beside):
    from personal_assistant.trip_watch import departures
    ledger = Ledger(tmp_path)
    at = lambda hour: f"{DAY + dt.timedelta(days=2)}T{hour:02d}:00:00+00:00"
    ledger.put("trip", "lake", {"events": [entry("f", title, at(18)), entry("b", beside, at(18))]}, title="Lake")
    dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {"trip_id": "lake", "departure_at": at(18), "arrival_at": at(21), "arrival_timezone": "UTC", "origin_timezone": "UTC"}})
    mark(ledger, "b", quote="That one is off.")
    assert departures(ledger)
    mark(ledger, "b", mark="confirmed", quote="No, it stays.")
    mark(ledger, "f", quote="It was cancelled.")
    assert departures(ledger) == [] and [item["summary"] for item in disruption(ledger)["cancelled_entries"]] == [title]


@pytest.mark.parametrize(("status", "wins"), [("departed", True), ("delayed", True), ("diverted", True), ("scheduled", False), ("unknown", False)])
def test_later_news_about_the_flight_itself_beats_the_mark(ledger, status, wins):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    mark(ledger)
    facts(ledger, status=status, source="inbox")  # A mail. The owner's own word is in test_trip_unsettled_time.py.
    assert stored(ledger, "lake")["segments"][0]["status"] == (status if wins else "cancelled")


def test_what_surrounds_a_flight_is_not_the_flight(tmp_path):
    from personal_assistant.trip_facts import facts as stored
    ledger = Ledger(tmp_path)
    ledger.put("trip", "lake", {"events": [entry("c", "Online check-in ZZ 712", str(DAY + dt.timedelta(days=2)), all_day=True), entry("s", "Dinner at 7", str(DAY + dt.timedelta(days=2)), all_day=True)]}, title="Lake")
    facts(ledger)
    mark(ledger, "c", quote="Skip it.")
    mark(ledger, "s", quote="Skip it.")
    assert stored(ledger, "lake")["segments"][0]["status"] == "scheduled" and "cancelled_entries" not in disruption(ledger)


def test_the_import_result_keeps_its_note_beside_the_watch_offer(ledger):
    mark(ledger)
    result = dispatch(ledger.root, {"operation": "trip_import", "data": {"trip_id": "lake", "timezone": "UTC", "ics_text": ics(flight_status="TENTATIVE").decode()}})
    assert result["owner_marks_ended"] and "tell them what it says now" in result["owner_marks_note"] and result["next_step"]["offer_trip_watch"]


def test_a_dinner_the_calendar_cancelled_is_not_a_disruption(tmp_path):
    ledger = Ledger(tmp_path)
    at = lambda day: f"{DAY + dt.timedelta(days=day)}T19:00:00+00:00"
    ledger.put("trip", "lake", {"events": [entry("d", "Dinner", at(1), status="CANCELLED"), entry("t", "Tour", at(2))]}, title="Lake")
    assert "cancelled_entries" not in disruption(ledger)
    ledger.put("trip", "lake", {"events": [entry("f", "Flight ZZ 712", at(1), status="CANCELLED"), entry("t", "Tour", at(2))]})
    assert [item["title"] for item in disruption(ledger)["unlinked"]] == ["Tour"]


def test_a_flight_that_is_on_outranks_a_cancelled_entry_for_it(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    mark(ledger)
    reissued = ics().replace(b"UID:fly", b"UID:fly-again")
    import_trip(ledger, "lake", reissued, title="Lake", timezone="UTC")
    assert flight(ledger)["status"] == "CANCELLED" and stored(ledger, "lake")["segments"][0]["status"] == "scheduled"
    assert disruption(ledger)["changed_legs"] == [] and "cancelled_entries" not in disruption(ledger)
    mark(ledger, "fly-again", quote="That one is off too.")
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


def test_the_same_number_on_another_day_is_another_flight(ledger):
    facts(ledger)
    later = f"{DAY + dt.timedelta(days=5)}T18:00:00+00:00"
    ledger.put("trip", "lake", {"events": [*ledger.get("trip", "lake")["fields"]["events"], entry("next", "Flight ZZ 712", later)]})
    mark(ledger, "next", quote="The second one is off.")
    result = disruption(ledger)
    assert result["changed_legs"] == [] and [item["start"] for item in result["cancelled_entries"]] == [later]


def test_a_remark_in_brackets_does_not_make_a_flight_a_transfer(tmp_path):
    from personal_assistant.trip_facts import facts as stored
    ledger = Ledger(tmp_path)
    ledger.put("trip", "lake", {"events": [entry("f", "Flight ZZ 712 (online check-in opens 24h before)", f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00")]}, title="Lake")
    facts(ledger)
    mark(ledger, quote="It is off.")
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


def test_a_calendar_that_still_says_confirmed_does_not_undo_a_reported_cancellation(ledger):
    facts(ledger, status="cancelled")
    import_trip(ledger, "lake", ics(), title="Lake", timezone="UTC")  # Read later than the airline's news, but only repeats itself.
    assert disruption(ledger)["changed_legs"]


def test_a_leftover_copy_does_not_keep_a_cancelled_flight_on(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    renamed = ics().replace(b"UID:fly", b"UID:new")
    import_trip(ledger, "lake", renamed, title="Lake", timezone="UTC")
    import_trip(ledger, "lake", renamed.replace(b"STATUS:CONFIRMED", b"STATUS:CANCELLED"), title="Lake", timezone="UTC")
    assert flight(ledger)["status"] == "CONFIRMED" and flight(ledger)["source_missing"]
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


@pytest.mark.parametrize("which", ["ZZ 712", "fly", "pa-booking:a1"])  # The taxi names it too, but isn't the flight.
def test_a_mark_covers_every_copy_of_the_flight(ledger, which):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    others = [entry("pa-booking:a1", "ZZ712 AAA-BBB", start, booking_action_id="a1"), entry("taxi", "Taxi for ZZ 712", start), entry("other", "ZZ 71 to Lakeside", start)]
    ledger.put("trip", "lake", {"events": [*ledger.get("trip", "lake")["fields"]["events"], *others]})
    ledger.put("action", "r1", {"title": "Leave", "reminder_kind": "booking", "booking_action_id": "a1"}, status="pending", action_type="commitment")
    result = mark(ledger, which)
    status = {e["uid"]: e["status"] for e in ledger.get("trip", "lake")["fields"]["events"]}
    assert (status["fly"], status["pa-booking:a1"], status["taxi"], status["other"]) == ("CANCELLED", "CANCELLED", "CONFIRMED", "CONFIRMED")
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled" and [row["action_id"] for row in result["reminders"]] == ["r1"]


def test_two_copies_that_both_fit_are_marked_together(ledger):
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    ledger.put("trip", "lake", {"events": [*ledger.get("trip", "lake")["fields"]["events"], entry("b", "ZZ 712 AAA-BBB", start)]})
    mark(ledger)
    assert [e["status"] for e in ledger.get("trip", "lake")["fields"]["events"] if "712" in e["summary"]] == ["CANCELLED"] * 2


def test_a_flight_the_calendar_no_longer_lists_is_not_thereby_cancelled(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    import_trip(ledger, "lake", ics(number="ZZ 999").replace(b"UID:fly", b"UID:else"), title="Lake", timezone="UTC")
    assert flight(ledger)["source_missing"] and stored(ledger, "lake")["segments"][0]["status"] == "scheduled"


def test_an_entry_with_listed_dates_is_not_marked_as_a_whole(ledger):
    ledger.put("trip", "lake", {"events": [entry("d", "Breakfast tour", f"{DAY}T08:00:00+00:00", rdate=[{"value": "20300101T080000Z", "params": {}}])]}, title="Lake")
    with pytest.raises(ValueError, match="this entry repeats"):
        mark(ledger, "Breakfast tour")


@pytest.mark.parametrize("which", ["whole-day", "timed"])
def test_an_all_day_copy_of_a_flight_is_marked_with_it(ledger, which):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    day = str(DAY + dt.timedelta(days=2))
    ledger.put("trip", "lake", {"events": [entry("timed", "Flight ZZ 712", f"{day}T18:00:00+00:00"), entry("whole-day", "Flight ZZ0712", day, all_day=True),
                                           entry("next-day", "Flight ZZ 712", str(DAY + dt.timedelta(days=3)), all_day=True)]})
    mark(ledger, which)
    status = {e["uid"]: e["status"] for e in ledger.get("trip", "lake")["fields"]["events"]}
    assert status == {"timed": "CANCELLED", "whole-day": "CANCELLED", "next-day": "CONFIRMED"}
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


def test_a_mark_leaves_a_repeating_entry_for_the_same_flight_alone(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    ledger.put("trip", "lake", {"events": [entry("series", "Flight ZZ 712", start, rrule=[{"value": "FREQ=WEEKLY", "params": {}}]),
                                           entry("pa-booking:a1", "ZZ 712 AAA-BBB", start, booking_action_id="a1")]})
    mark(ledger, "pa-booking:a1")
    status = {e["uid"]: e["status"] for e in ledger.get("trip", "lake")["fields"]["events"]}
    assert status == {"series": "CONFIRMED", "pa-booking:a1": "CANCELLED"}
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


@pytest.mark.parametrize("zone", ["UTC", "Asia/Tokyo"])
def test_the_same_calendar_read_again_does_not_undo_later_news(ledger, zone):
    from personal_assistant.trip_facts import facts as stored
    status = lambda: stored(ledger, "lake")["segments"][0]["status"]
    facts(ledger)
    cancelled = ics(flight_status="CANCELLED")
    import_trip(ledger, "lake", cancelled, title="Lake", timezone="UTC")
    assert status() == "cancelled"
    facts(ledger, status="departed")
    assert status() == "departed"
    for _ in range(2):
        import_trip(ledger, "lake", cancelled, title="Lake", timezone=zone)
        assert status() == "departed"


def test_a_new_cancellation_after_other_news_counts(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger, status="delayed", estimated_arrival=f"{DAY + dt.timedelta(days=2)}T23:00:00+00:00")
    import_trip(ledger, "lake", ics(flight_status="CANCELLED"), title="Lake", timezone="UTC")
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


@pytest.mark.parametrize(("other", "off"), [
    ({}, False), ({"source_missing": True}, True), ({"rrule": [{"value": "FREQ=WEEKLY", "params": {}}]}, True),
    ({"all_day": True}, True)])
def test_without_flight_facts_only_an_entry_that_is_really_on_keeps_the_flight_on(ledger, other, off):
    from personal_assistant.trips import called_off
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    ledger.put("trip", "lake", {"events": [entry("a", "Flight ZZ 712", start, status="CANCELLED"), entry("b", **{"summary": "Flight ZZ 712", **other, "start": start[:10] if other.get("all_day") else start})]})
    assert called_off(ledger, "lake", start) is off


def test_an_all_day_entry_that_names_two_flights_is_no_copy_of_one(ledger):
    from personal_assistant.trip_facts import facts as stored
    day = str(DAY + dt.timedelta(days=2))
    facts(ledger)
    ledger.put("trip", "lake", {"events": [entry("f", "Flight ZZ 712", f"{day}T18:00:00+00:00"), entry("both", "Fly AAA-CCC (ZZ 712, ZZ 45)", day, all_day=True)]})
    mark(ledger, "f")
    status = {e["uid"]: e["status"] for e in ledger.get("trip", "lake")["fields"]["events"]}
    assert status == {"f": "CANCELLED", "both": "CONFIRMED"}
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"
    assert mark(ledger, "both")["status"] == "CANCELLED"


def test_a_new_title_does_not_age_what_the_owner_said(ledger, monkeypatch):
    from personal_assistant import trips
    from personal_assistant.trip_facts import facts as stored
    status = lambda: stored(ledger, "lake")["segments"][0]["status"]
    late = {"status": "delayed", "estimated_arrival": f"{DAY + dt.timedelta(days=2)}T23:00:00+00:00"}
    # After a "confirmed", the new title is the first word that it is off after all, so it outranks the delay of 03:30.
    for said, between, wanted in (("cancelled", "02:30", "cancelled"), ("cancelled", "03:30", "delayed"), ("confirmed", "03:30", "cancelled")):
        monkeypatch.setattr(trips, "now", lambda: "2026-01-01T01:00:00+00:00")
        import_trip(ledger, "lake", ics(flight_status="CANCELLED"), title="Lake", timezone="UTC")
        monkeypatch.setattr(trips, "now", lambda: "2026-01-01T03:00:00+00:00")
        mark(ledger, "fly", said)
        facts(ledger, **late, source="inbox", observed_at=f"2026-01-01T{between}:00+00:00")
        monkeypatch.setattr(trips, "now", lambda: "2026-01-01T04:00:00+00:00")
        import_trip(ledger, "lake", ics(flight_status="CANCELLED").replace(b"SUMMARY:Flight", b"SUMMARY:Canceled: Flight"), title="Lake", timezone="UTC")
        assert status() == wanted, (said, between)
        ledger.put("trip", "lake", {"events": []})


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_second_copy_that_is_cancelled_later_is_news(ledger, monkeypatch, first):
    from personal_assistant import trips
    from personal_assistant.trip_facts import facts as stored
    event = lambda uid, status: (f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20260101T000000Z\r\nSUMMARY:Flight ZZ 712\r\nDTSTART:{DAY + dt.timedelta(days=2):%Y%m%d}T180000Z\r\n"
                                 f"STATUS:{status}\r\nEND:VEVENT\r\n")
    calendar = lambda b: ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n" + "".join(sorted((event("a", "CANCELLED"), event("b", b)), reverse=first == "b")) + "END:VCALENDAR\r\n").encode()
    monkeypatch.setattr(trips, "now", lambda: "2026-01-01T01:00:00+00:00")
    import_trip(ledger, "lake", calendar("CONFIRMED"), title="Lake", timezone="UTC")
    facts(ledger, status="delayed", estimated_arrival=f"{DAY + dt.timedelta(days=2)}T23:00:00+00:00", observed_at="2026-01-01T02:00:00+00:00")
    assert stored(ledger, "lake")["segments"][0]["status"] == "delayed"
    monkeypatch.setattr(trips, "now", lambda: "2026-01-01T03:00:00+00:00")
    import_trip(ledger, "lake", calendar("CANCELLED"), title="Lake", timezone="UTC")
    assert stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


@pytest.mark.parametrize("series_first", [True, False])
@pytest.mark.parametrize("repeat", [{"rrule": [{"value": "FREQ=WEEKLY", "params": {}}]}, {"rdate": [{"value": "20300101T180000Z", "params": {}}]}])
def test_a_series_and_a_booking_that_both_fit_are_asked_about(ledger, series_first, repeat):
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    both = [entry("series", "Flight ZZ 712", start, **repeat), entry("b", "ZZ 712 AAA-BBB", start)]
    ledger.put("trip", "lake", {"events": both if series_first else both[::-1]})
    with pytest.raises(ValueError, match="more than one entry fits"):
        mark(ledger)


def test_without_flight_facts_an_all_day_entry_decides_nothing(ledger):
    from personal_assistant.trips import called_off
    day = str(DAY + dt.timedelta(days=2))
    other = entry("a", "Flight ZZ 9", day, all_day=True, status="CANCELLED")  # The watch has no number, so this may be another flight.
    ledger.put("trip", "lake", {"events": [other]})
    assert not called_off(ledger, "lake", f"{day}T18:00:00+00:00")
    ledger.put("trip", "lake", {"events": [entry("t", "Flight ZZ 712", f"{day}T18:00:00+00:00", status="CANCELLED"), entry("d", "Day 3: Lakeside → Harbour", day, all_day=True)]})
    assert called_off(ledger, "lake", f"{day}T18:00:00+00:00")


def test_one_of_two_flights_in_an_entry_does_not_take_the_other_off(ledger):
    """The flight that still goes lost its leave-by without a word."""
    from personal_assistant.trip_facts import facts as stored
    day = str(DAY + dt.timedelta(days=2))
    facts(ledger)
    both = entry("both", "Fly AAA-CCC (ZZ 712, ZZ 45)", day, all_day=True)
    ledger.put("trip", "lake", {"events": [both]})
    for word in ("ZZ 45", "zz712", "Fly AAA-CCC (ZZ 712, ZZ 45)", "AAA-CCC"):
        with pytest.raises(ValueError, match=r"names several flights.*ZZ 712, ZZ 45\) \(uid both\).*all of them are cancelled, or if it is one flight after all.*record_facts"):
            mark(ledger, word)
    assert ledger.get("trip", "lake")["fields"]["events"][0]["status"] == "CONFIRMED" and stored(ledger, "lake")["segments"][0]["status"] == "scheduled"
    ledger.put("trip", "lake", {"events": [both, entry("own", "Flight ZZ 712", f"{day}T18:00:00+00:00")]})
    mark(ledger, "ZZ 712")  # An entry of its own goes first.
    assert {e["uid"]: e["status"] for e in ledger.get("trip", "lake")["fields"]["events"]} == {"both": "CONFIRMED", "own": "CANCELLED"}
    done = mark(ledger, "both")
    assert done["status"] == "CANCELLED" and "may name several flights, and all of them are cancelled now" in done["next_step"]
    assert "name several" not in mark(ledger, "own")["next_step"]


@pytest.mark.parametrize("uid,name", [("fly", "ZZ 712"), ("stay", "Hotel Papillon")])
@pytest.mark.parametrize("complete", [True, False])
def test_a_cancelled_entry_that_comes_back_under_a_new_id_is_told_once(ledger, uid, name, complete):
    mark(ledger, name)
    again = lambda: import_trip(ledger, "lake", ics().replace(f"UID:{uid}".encode(), b"UID:new-id"), title="Lake", timezone="UTC", complete=complete)
    back = again()
    assert [(item["entry"], item["owner_said"], item["now"]) for item in back["owner_marks_ended"]] == [
        (next(e["summary"] for e in ledger.get("trip", "lake")["fields"]["events"] if e["uid"] == "new-id"), "CANCELLED", "CONFIRMED")]
    assert ", but another entry has it on)" in session_note(ledger)  # Neither side is lost.
    assert "owner_marks_ended" not in again()
    mark(ledger, "new-id")
    assert "CANCELLED" in session_note(ledger) and "another entry" not in session_note(ledger) and "owner_marks_ended" not in again()


def test_the_note_says_when_another_entry_has_a_cancelled_flight_on(ledger):
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    ledger.put("trip", "lake", {"events": [entry("fly", "Flight ZZ 712", start), entry("pa-booking:a1", "ZZ712 AAA-BBB", start, status="CANCELLED")]})
    assert session_note(ledger).endswith(f"CANCELLED: ZZ712 AAA-BBB ({start[:10]}, but another entry has it on)")


def test_a_flight_that_only_the_facts_hold_is_pointed_to(ledger):
    facts(ledger)
    ledger.put("trip", "lake", {"events": [entry("stay", "Hotel Papillon", f"{DAY}T15:00:00+00:00")]})
    with pytest.raises(ValueError, match=r'stored as a flight.*record_facts.*"number": "712"'):
        mark(ledger, "ZZ712")
    with pytest.raises(ValueError, match="no entry fits"):
        mark(ledger, "ZZ 713")


def test_the_entries_that_fit_are_listed_first(ledger):
    many = [entry(f"e{n}", f"Museum {n}", f"{DAY}T0{n % 10}:00:00+00:00") for n in range(9)]
    ledger.put("trip", "lake", {"events": [*many, entry("t1", "Lantern tour", f"{DAY}T10:00:00+00:00"), entry("t2", "Lantern tour", f"{DAY}T18:00:00+00:00")]})
    with pytest.raises(ValueError, match=r"more than one entry fits; use one uid: Lantern tour .*uid t1\); Lantern tour .*uid t2\)"):
        mark(ledger, "Lantern tour")


def test_a_cancelled_flight_never_takes_only_its_taxi_off(ledger):
    ledger.put("trip", "lake", {"events": [entry("taxi", "Taxi for ZZ 712", f"{DAY}T15:00:00+00:00"), entry("bar", "Drinks at Bar 12", f"{DAY}T20:00:00+00:00")]})
    for word in ("ZZ 712", "ZZ712"):
        with pytest.raises(ValueError, match="no entry fits"):
            mark(ledger, word)
    assert mark(ledger, "Taxi for ZZ 712")["entry"] == "Taxi for ZZ 712" and mark(ledger, "Bar 12")["entry"] == "Drinks at Bar 12"


@pytest.mark.parametrize("word", ["taxi for ZZ712", "check-in ZZ712", "dinner after ZZ712", "seat upgrade on ZZ712", "ZZ712 2030-12-30"])
@pytest.mark.parametrize("on", ["cancelled", "confirmed"])
def test_something_around_a_flight_never_marks_the_flight(ledger, word, on):
    before = flight(ledger)
    with pytest.raises(ValueError, match="no entry fits"):
        mark(ledger, word, mark=on)
    assert flight(ledger) == before


@pytest.mark.parametrize("name,word", [("Shuttle bus 12", "Bus 12"), ("Day 2: airport transfer", "Day 2"), ("Hotel Papillon Room AB 12", "Room AB 12")])
def test_other_entries_with_a_number_are_still_found(ledger, name, word):
    ledger.put("trip", "lake", {"events": [entry("e", name, f"{DAY}T15:00:00+00:00")]})
    assert mark(ledger, word)["entry"] == name


@pytest.mark.parametrize("taxi", ["Transfer to ZZ 712", "タクシー ZZ712便", "공항 택시 ZZ712"])
def test_an_entry_around_the_flight_is_listed_first_not_marked(ledger, taxi):
    many = [entry(f"e{n}", f"Museum {n}", f"{DAY}T0{n % 10}:00:00+00:00") for n in range(9)]
    ledger.put("trip", "lake", {"events": [*many, entry("t", taxi, f"{DAY}T15:00:00+00:00")]})
    with pytest.raises(ValueError, match=f"no entry fits; use one uid: {taxi} .*uid t"):
        mark(ledger, "ZZ712")


def test_a_timed_entry_for_two_flights_still_shows_that_its_flight_is_on(ledger):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    both = "Fly AAA-CCC (ZZ 712, ZZ 45)"
    ledger.put("trip", "lake", {"events": [entry("old", both, start, status="CANCELLED"), entry("new", both, start)]})
    assert stored(ledger, "lake")["segments"][0]["status"] == "scheduled"


@pytest.mark.parametrize("name", ["ZZ712便（ホテル送迎付き）", "ZZ712편 제주 - 체크인 16:00"])
def test_a_flight_with_an_extra_in_japanese_or_korean_is_still_the_flight(ledger, name):
    from personal_assistant.trip_facts import facts as stored
    facts(ledger)
    ledger.put("trip", "lake", {"events": [entry("f", name, f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00")]})
    assert mark(ledger, "ZZ712")["entry"] == name and stored(ledger, "lake")["segments"][0]["status"] == "cancelled"


def test_each_spelling_of_the_number_counts_before_an_entry_is_chosen(ledger):
    start = f"{DAY + dt.timedelta(days=2)}T18:00:00+00:00"
    for other in ("Taxi for ZZ 712", "Fly AAA-CCC (ZZ 712, ZZ 45)"):
        ledger.put("trip", "lake", {"events": [entry("other", other, start[:10], all_day=True), entry("own", "Flight ZZ712", start)]})
        mark(ledger, "ZZ 712")
        assert {e["uid"]: e["status"] for e in ledger.get("trip", "lake")["fields"]["events"]} == {"other": "CONFIRMED", "own": "CANCELLED"}


@pytest.mark.parametrize("on", ["cancelled", "confirmed"])
@pytest.mark.parametrize("name", ["Flight ZZ 712 Gate B12", "Flight ZZ 712 / YY 4120", "Fly AAA-CCC (ZZ 712, ZZ 45)", "Flight ZZ 712 + airport transfer", "ZZ 712 - hotel pick-up included"])
def test_the_same_number_on_another_day_is_asked_about(ledger, name, on):
    start = lambda days: f"{DAY + dt.timedelta(days=days)}T18:00:00+00:00"
    ledger.put("trip", "lake", {"events": [entry("first", name, start(2)), entry("second", "Flight ZZ 712", start(6))]})
    for word in ("ZZ 712", "ZZ712"):
        with pytest.raises(ValueError, match="more than one entry fits; use one uid: .*uid first.*uid second"):
            mark(ledger, word, mark=on)
    assert mark(ledger, "second")["start"] == start(6)
