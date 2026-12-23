"""An owner says a saved flight is cancelled: the trip has to know it in every later chat (#434)."""
import datetime as dt

import pytest

from personal_assistant.entry import dispatch
from personal_assistant.state import Ledger
from personal_assistant.trips import import_trip, session_note

DAY = dt.datetime.now(dt.timezone.utc).date()


def ics(flight_day=2, flight_status="CONFIRMED", number="ZZ 712"):
    def event(uid, summary, start, end, status=""):
        return f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20260101T000000Z\r\nSUMMARY:{summary}\r\nDTSTART:{start}\r\nDTEND:{end}\r\n{status}END:VEVENT\r\n"
    at = lambda days, hour: f"{DAY + dt.timedelta(days=days):%Y%m%d}T{hour:02d}0000Z"
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n"
            + event("early", "Museum", at(1, 9), at(1, 10))
            + event("fly", f"Flight {number} to Lakeside", at(flight_day, 18), at(flight_day, 21), f"STATUS:{flight_status}\r\n" if flight_status else "")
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


@pytest.mark.parametrize("entry", ["ZZ 712", "zz  712", "fly", "Flight ZZ 712 to Lakeside"])
def test_a_reported_cancellation_is_saved_and_named_in_the_next_chat(ledger, entry):
    before = [e for e in ledger.get("trip", "lake")["fields"]["events"] if e["uid"] != "fly"]
    result = mark(ledger, entry)
    assert (result["entry"], result["status"]) == ("Flight ZZ 712 to Lakeside", "CANCELLED")
    assert [item["summary"] for item in result["still_planned"]] == ["Hotel Papillon", "Lantern tour"]
    assert "nothing was cancelled with a provider" in result["next_step"] and "record_facts" not in result["next_step"]
    stored = flight(ledger)
    assert stored["status"] == "CANCELLED" and stored["said"]["quote"] == "ZZ 712 has just been cancelled." and stored["said"]["at"]
    assert [e for e in ledger.get("trip", "lake")["fields"]["events"] if e["uid"] != "fly"] == before
    assert session_note(ledger).endswith("(trip_id lake); CANCELLED: Flight ZZ 712 to Lakeside")


def test_it_can_be_undone(ledger):
    assert "CANCELLED" not in session_note(ledger)
    mark(ledger)
    assert "still_planned" not in mark(ledger, mark="confirmed", quote="They reinstated it.")
    assert flight(ledger)["status"] == "CONFIRMED" and "CANCELLED" not in session_note(ledger)


@pytest.mark.parametrize(("change", "message"), [
    ({"entry": "ZZ 999"}, "no entry fits"), ({"entry": ""}, "no entry fits"), ({"entry": "l"}, "more than one entry fits"),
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


@pytest.mark.parametrize("change", [{"flight_day": 3}, {"flight_status": "TENTATIVE"}])
def test_news_from_the_source_replaces_what_the_owner_said(ledger, change):
    mark(ledger)
    import_trip(ledger, "lake", ics(**change), title="Lake", timezone="UTC")
    assert flight(ledger)["status"] == change.get("flight_status", "CONFIRMED") and "said" not in flight(ledger)


def test_a_stored_flight_is_told_to_the_watch_too(ledger):
    at = lambda hour: f"{DAY + dt.timedelta(days=2)}T{hour:02d}:00:00+00:00"
    dispatch(ledger.root, {"operation": "trip_watch_plan", "data": {
        "action": "record_facts", "trip_id": "lake", "source": "user", "carrier": "ZZ", "number": "712", "origin": "AAA", "destination": "BBB",
        "origin_timezone": "UTC", "destination_timezone": "UTC", "scheduled_departure": at(18), "scheduled_arrival": at(21)}})
    assert "action=record_facts" in mark(ledger)["next_step"]


def test_the_note_names_three_and_counts_the_rest(tmp_path):
    ledger = Ledger(tmp_path)
    ledger.put("trip", "lake", {"events": [{"summary": f"Entry\n{n} " + "x" * 60, "start": str(DAY), "all_day": True, "status": "CANCELLED"} for n in range(5)]}, title="Lake")
    line = session_note(ledger).splitlines()[-1]
    assert line.count("Entry") == 3 and line.endswith(" and 2 more") and len(line) < 260


def test_a_second_report_still_outlives_the_old_file_and_leaves_out_what_is_already_off(ledger):
    mark(ledger)
    assert [item["summary"] for item in mark(ledger, "Lantern tour", quote="The tour is off too.")["still_planned"]] == ["Hotel Papillon"]
    mark(ledger, quote="As I said, ZZ 712 is cancelled.")
    import_trip(ledger, "lake", ics(), title="Lake", timezone="UTC")
    assert flight(ledger)["status"] == "CANCELLED"
