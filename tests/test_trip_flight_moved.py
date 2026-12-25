"""A flight keeps its identity when the airline moves it, also across midnight UTC (#424)."""
import pytest

from personal_assistant import trip_facts as tf, trip_watch as tw
from personal_assistant.state import Ledger

T0, T1, T2 = "2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00", "2026-11-03T00:00:00+00:00"


def leg(departure, arrival, **fields):
    return {"carrier": "ZZ", "number": "501", "origin": "HND", "destination": "CTS", "origin_timezone": "Asia/Tokyo",
            "destination_timezone": "Asia/Tokyo", "scheduled_departure": departure, "scheduled_arrival": arrival, **fields}


def day(number, start, end, **fields):
    return leg(f"2026-11-{number}T{start}:00+09:00", f"2026-11-{number}T{end}:00+09:00", **fields)


def put(root, segment, at=T0, source="user"):
    return tf.record_facts(Ledger(root), "trip", [segment], source, observed_at=at)["segments"]


def times(segments):
    return [segment["scheduled_departure"] for segment in segments]


def test_a_move_across_midnight_utc_is_a_change_and_is_told(tmp_path):
    first = put(tmp_path, day(10, "07:00", "08:35"))
    tw.plan(Ledger(tmp_path), "trip", at="2026-11-08T00:00:00+00:00", hb2_timezone="UTC")
    moved = put(tmp_path, day(10, "10:00", "11:35"), at=T1)
    assert times(moved) == ["2026-11-10T01:00:00+00:00"] and moved[0]["segment_id"] == first[0]["segment_id"]
    changed = tw.disruption(Ledger(tmp_path), "trip", at="2026-11-08T00:00:00+00:00")["changed_legs"]
    assert [(item["reason"], item["shift_minutes"]) for item in changed] == [("rescheduled", 180)]
    back = put(tmp_path, day(10, "07:00", "08:35"), at=T2)
    assert times(back) == ["2026-11-09T22:00:00+00:00"] and len(back) == 1


@pytest.mark.parametrize("departure,arrival", [
    ("2026-11-10T23:10:00+09:00", "2026-11-11T00:45:00+09:00"),  # Later the same day.
    ("2026-11-10T00:30:00+09:00", "2026-11-10T02:05:00+09:00"),  # More than 18 hours, on the same day.
    ("2026-11-11T08:00:00+09:00", "2026-11-11T09:35:00+09:00"),  # The next morning.
    ("2026-11-11T00:20:00+09:00", "2026-11-11T01:55:00+09:00")])  # Just after local midnight.
def test_an_evening_flight_moved_late_is_one_flight(tmp_path, departure, arrival):
    put(tmp_path, day(10, "19:00", "20:35"))
    assert times(put(tmp_path, leg(departure, arrival), at=T1)) == [tf._time(departure).isoformat()]


def test_the_same_number_on_the_next_day_stays_a_flight_of_its_own(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"))
    put(tmp_path, day(11, "07:00", "08:35"))
    moved = put(tmp_path, day(10, "10:00", "11:35"), at=T1)  # Its UTC date is now that of the second flight.
    assert times(moved) == ["2026-11-10T01:00:00+00:00", "2026-11-10T22:00:00+00:00"]
    assert len({segment["segment_id"] for segment in moved}) == 2


@pytest.mark.parametrize("stored,moved,kept", [
    ("08:00", (10, "21:00"), (11, "08:00")),  # Nearer in hours to the flight of the 11th, but airlines rarely move one to earlier.
    ("19:00", (11, "08:00"), (11, "19:00")),  # The flight of the 10th leaves the next morning, before that of the 11th.
    ("19:00", (11, "00:20"), (11, "19:00")),
    ("19:00", (11, "12:00"), (10, "19:00"))])  # The flight of the 11th, moved to earlier.
def test_with_two_days_stored_the_right_one_moves(tmp_path, stored, moved, kept):
    for number in (10, 11):
        put(tmp_path, day(number, stored, "23:00"))
    after = put(tmp_path, day(moved[0], moved[1], "23:30"), at=T1)
    assert times(after) == sorted(tf._time(f"2026-11-{number}T{clock}:00+09:00").isoformat() for number, clock in (moved, kept))


def test_both_days_moved_in_one_report(tmp_path):
    for number in (10, 11):
        put(tmp_path, day(number, "08:00", "09:35"))
    both = [day(number, "21:00", "22:35") for number in (10, 11)]
    after = tf.record_facts(Ledger(tmp_path), "trip", both, "user", observed_at=T1)["segments"]
    assert times(after) == ["2026-11-10T12:00:00+00:00", "2026-11-11T12:00:00+00:00"]


def test_a_new_flight_never_takes_the_id_of_a_moved_one(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"))  # ZZ501:2026-11-09
    put(tmp_path, day(10, "10:00", "11:35"), at=T1)
    both = put(tmp_path, day("09", "10:00", "11:35"), at=T1)  # On 9 November in UTC too.
    assert times(both) == ["2026-11-09T01:00:00+00:00", "2026-11-10T01:00:00+00:00"]
    assert len({segment["segment_id"] for segment in both}) == 2
    again = put(tmp_path, day("09", "10:00", "11:35", terminal_departure="2"), at=T2)
    assert len(again) == 2 and again[0]["terminal_departure"] == "2"


def test_an_old_estimate_does_not_survive_a_new_schedule(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35", status="delayed", estimated_departure="2026-11-10T07:40:00+09:00", estimated_arrival="2026-11-10T09:15:00+09:00"))
    moved = put(tmp_path, day(10, "10:00", "11:35"), at=T1)[0]
    assert moved["status"] == "scheduled" and not {"estimated_departure", "estimated_arrival"} & set(moved)


def test_a_small_correction_keeps_the_estimate(tmp_path):
    put(tmp_path, day(10, "09:00", "10:35", status="delayed", estimated_departure="2026-11-10T12:00:00+09:00"))
    assert put(tmp_path, day(10, "09:05", "10:40"), at=T1)[0]["estimated_departure"] == "2026-11-10T03:00:00+00:00"


def test_a_new_estimate_for_the_new_schedule_is_kept(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"))
    moved = put(tmp_path, day(10, "10:00", "11:35", status="delayed", estimated_departure="2026-11-10T10:20:00+09:00"), at=T1)[0]
    assert moved["estimated_departure"] == "2026-11-10T01:20:00+00:00"


def test_the_next_leg_under_the_same_number_is_a_flight_of_its_own(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"))
    legs = put(tmp_path, {**day(10, "10:00", "11:00"), "origin": "CTS", "destination": "AKJ"})  # Three hours later, on the next UTC date.
    assert [(item["origin"], item["destination"]) for item in legs] == [("HND", "CTS"), ("CTS", "AKJ")]


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2)])
def test_a_flight_with_stops_on_one_utc_date_keeps_every_leg(tmp_path, order):
    route = [("HND", "CTS", "12:00"), ("CTS", "AKJ", "14:30"), ("AKJ", "HND", "17:00")]
    for index in order:
        origin, destination, start = route[index]
        legs = put(tmp_path, {**day(10, start, "19:00"), "origin": origin, "destination": destination})
    assert [(item["origin"], item["destination"]) for item in legs] == [part[:2] for part in route]
    assert len({item["segment_id"] for item in legs}) == 3


def test_a_weaker_source_cannot_move_it_but_says_so(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"), at=T1)
    seen = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "10:00", "11:35", estimated_departure="2026-11-10T10:00:00+09:00")], "inbox", observed_at=T2)
    assert times(seen["segments"]) == ["2026-11-09T22:00:00+00:00"] and "estimated_departure" not in seen["segments"][0]
    assert seen["segments"][0]["reported"]["estimated_departure"] == "2026-11-10T01:00:00+00:00"  # It belongs to the time that wasn't taken over.
    assert [(item["kept_departure"], item["reported_departure"], item["kept_source"], item["reported_source"]) for item in seen["not_applied"]] == [
        ("2026-11-09T22:00:00+00:00", "2026-11-10T01:00:00+00:00", "user", "inbox")]
    assert "both times" in seen["tell_owner"]
    assert seen["segments"][0]["status"] == "scheduled"
    told = tw.dispatch(Ledger(tmp_path), {"action": "record_facts", "trip_id": "trip", "source": "inbox", "segments": [day(10, "10:00", "11:35")]})
    assert "both times" in told["tell_owner"]
    small = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "06:40", "08:15")], "inbox")
    assert small["not_applied"][0]["reported_departure"] == "2026-11-09T21:40:00+00:00"  # Twenty minutes can cost a flight.
    called_off = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "06:40", "08:15", status="cancelled")], "inbox")
    assert called_off["segments"][0]["status"] == "cancelled"  # So close, it can only be this flight.
    again = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "07:05", "08:40")], "inbox")
    assert again["segments"][0]["status"] == "cancelled" and "stays cancelled" in again["tell_owner"]  # A booking mail read again doesn't bring it back.
    assert tf.record_facts(Ledger(tmp_path), "trip", [day(10, "07:00", "08:35")], "user")["segments"][0]["status"] == "scheduled"
    same = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "07:05", "08:40")], "inbox")
    assert "not_applied" not in same and "tell_owner" not in same


def test_an_older_report_is_ignored(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"), at=T1)
    old = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "11:00", "12:35")], "inbox", observed_at=T0)
    assert times(old["segments"]) == ["2026-11-09T22:00:00+00:00"] and not old["changed"] and "not_applied" not in old


def test_a_late_cancellation_of_the_old_time_does_not_cancel_the_new_flight(tmp_path):
    put(tmp_path, day(10, "14:00", "15:35"))
    put(tmp_path, day(10, "19:00", "20:35"), at=T1)
    mail = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "14:00", "15:35", status="cancelled")], "inbox", observed_at=T2)
    assert [(item["scheduled_departure"], item["status"]) for item in mail["segments"]] == [("2026-11-10T10:00:00+00:00", "scheduled")]
    assert (mail["not_applied"][0]["reason"], mail["not_applied"][0]["reported_status"]) == ("old_time", "cancelled")
    same = tf.record_facts(Ledger(tmp_path), "trip", [day(10, "19:00", "20:35", status="cancelled")], "inbox", observed_at=T2)
    assert same["segments"][0]["status"] == "cancelled"  # News about this very flight counts.


@pytest.mark.parametrize("source", ["inbox", "user"])
def test_a_cancellation_of_the_old_time_from_the_same_source_keeps_the_moved_flight(tmp_path, source):
    put(tmp_path, day(10, "07:00", "08:35"), source=source)
    put(tmp_path, day(10, "10:00", "11:35"), at=T1, source=source)
    kept = put(tmp_path, day(10, "07:00", "08:35", status="cancelled"), at=T2, source=source)
    assert times(kept) == ["2026-11-10T01:00:00+00:00"] and kept[0]["status"] == "scheduled"
    off = put(tmp_path, day(10, "10:00", "11:35", status="cancelled"), at="2026-11-04T00:00:00+00:00", source=source)
    assert [segment["status"] for segment in off] == ["cancelled"]


def test_a_changed_arrival_does_not_forget_the_old_time(tmp_path):
    for at, segment in ((T0, day(10, "07:00", "08:35")), (T1, day(10, "10:00", "11:35")), (T2, day(10, "10:00", "12:35"))):
        put(tmp_path, segment, at=at, source="inbox")
    kept = put(tmp_path, day(10, "07:00", "08:35", status="cancelled"), at="2026-11-04T00:00:00+00:00", source="inbox")
    assert [segment["status"] for segment in kept] == ["scheduled"]


@pytest.mark.parametrize("moved,named", [("10:00", "13:00"), ("07:50", "07:20")])  # A time not heard before; and one near both.
def test_any_other_cancellation_after_a_move_counts(tmp_path, moved, named):
    put(tmp_path, day(10, "07:00", "08:35"), source="inbox")
    put(tmp_path, day(10, moved, "14:00"), at=T1, source="inbox")
    assert [segment["status"] for segment in put(tmp_path, day(10, named, "15:00", status="cancelled"), at=T2, source="inbox")] == ["cancelled"]


def test_a_moved_flight_counts_as_the_same_facts_as_one_saved_at_that_time(tmp_path):
    root = Ledger(tmp_path)
    tf.record_facts(root, "moved", [day(10, "12:00", "13:35")], "user", observed_at=T0)
    moved, fresh = (tf.record_facts(root, trip, [day(10, "15:00", "16:35")], "user", observed_at=T1) for trip in ("moved", "fresh"))
    assert moved["digest"] == fresh["digest"]


def test_a_cancellation_that_names_a_new_time_still_counts(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"), source="inbox")
    off = put(tmp_path, day(10, "10:00", "11:35", status="cancelled"), at=T1, source="inbox")
    assert [segment["status"] for segment in off] == ["cancelled"]


def test_a_cancellation_with_another_arrival_time_still_counts(tmp_path):
    put(tmp_path, day(10, "12:00", "14:00"))
    off = put(tmp_path, day(10, "12:00", "15:00", status="cancelled"), at=T1, source="inbox")
    assert off[0]["status"] == "cancelled" and off[0]["scheduled_arrival"] == "2026-11-10T05:00:00+00:00"


def test_two_moves_in_one_report_change_two_flights(tmp_path):
    root = Ledger(tmp_path)
    tf.record_facts(root, "trip", [day(10, "19:00", "20:35"), day(11, "19:00", "20:35")], "user", observed_at=T0)
    both = tf.record_facts(root, "trip", [day(11, "08:00", "09:35"), day(11, "12:00", "13:35")], "user", observed_at=T1)["segments"]
    assert times(both) == ["2026-11-10T23:00:00+00:00", "2026-11-11T03:00:00+00:00"]
    tf.record_facts(root, "one", [day(10, "19:00", "20:35")], "user", observed_at=T0)
    new = tf.record_facts(root, "one", [day(10, "21:00", "22:35"), day(11, "08:00", "09:35")], "user", observed_at=T1)["segments"]
    assert times(new) == ["2026-11-10T12:00:00+00:00", "2026-11-10T23:00:00+00:00"]  # One moved, one is new.


OLD, NEW = day(10, "12:00", "13:35"), day(10, "15:00", "16:35")
OFF = {**OLD, "status": "cancelled"}


def report(root, rows, at=T1, source="inbox"):
    result = tf.record_facts(Ledger(root), "trip", rows, source, observed_at=at)
    return result, [(row["scheduled_departure"][11:16], row["status"]) for row in result["segments"]]


@pytest.mark.parametrize("rows", [[OFF, NEW], [NEW, OFF]])
@pytest.mark.parametrize("known", ["nothing", "old", "moved"])
def test_a_mail_that_cancels_the_old_time_and_gives_the_new_one_is_a_move(tmp_path, rows, known):
    if known != "nothing":
        put(tmp_path, OLD, source="inbox")
    if known == "moved":
        put(tmp_path, NEW, at=T1, source="inbox")
    result, flights = report(tmp_path, rows, at=T2)
    assert flights == [("06:00", "scheduled")] and "not_applied" not in result
    assert report(tmp_path, [OFF], at="2026-11-04T00:00:00+00:00")[1] == [("06:00", "scheduled")]


@pytest.mark.parametrize("rows", [[OFF, NEW], [NEW, OFF]])
def test_the_same_mail_does_not_move_a_time_from_the_owner_but_says_so(tmp_path, rows):
    put(tmp_path, OLD)
    result, flights = report(tmp_path, rows)
    assert flights == [("03:00", "scheduled")]
    assert [(row["reason"], row["reported_departure"][11:16]) for row in result["not_applied"]] == [("stronger_source", "06:00")]


@pytest.mark.parametrize("source", ["inbox", "user"])
def test_a_cancellation_of_the_old_time_is_told_and_can_be_made_to_count(tmp_path, source):
    put(tmp_path, OLD, source=source)
    put(tmp_path, NEW, at=T1, source=source)
    result, flights = report(tmp_path, [OFF], at=T2, source=source)
    assert flights == [("06:00", "scheduled")] and result["not_applied"][0]["reason"] == "old_time"
    assert "record that with its current time" in result["tell_owner"] and "stronger source" not in result["tell_owner"]
    result, flights = report(tmp_path, [{**NEW, "status": "cancelled"}], at="2026-11-04T00:00:00+00:00", source=source)
    assert flights == [("06:00", "cancelled")] and "not_applied" not in result
    assert "not_applied" not in report(tmp_path, [OFF], at="2026-11-05T00:00:00+00:00", source=source)[0]  # Nothing new then.


def test_an_old_or_repeated_cancellation_is_told_at_most_once(tmp_path):
    put(tmp_path, OLD, source="inbox")
    put(tmp_path, NEW, at=T2, source="inbox")
    assert "not_applied" not in report(tmp_path, [OFF], at=T1)[0]  # Read late, written before the move.
    assert len(report(tmp_path, [OFF, OFF], at="2026-11-04T00:00:00+00:00")[0]["not_applied"]) == 1


def test_every_earlier_time_is_remembered_and_stays_inside(tmp_path):
    for at, start in ((T0, "10:00"), (T1, "13:00"), (T2, "16:00")):
        put(tmp_path, day(10, start, "18:00"), at=at, source="inbox")
    result, flights = report(tmp_path, [day(10, "10:00", "11:35", status="cancelled")], at="2026-11-04T00:00:00+00:00")
    assert flights == [("07:00", "scheduled")]
    assert not any("moved_from" in row for row in result["segments"] + tf.facts(Ledger(tmp_path), "trip")["segments"])


def test_both_days_cancelled_and_kept_as_saved(tmp_path):
    root = Ledger(tmp_path)
    tf.record_facts(root, "trip", [day(10, "19:00", "20:35"), day(11, "10:00", "11:35")], "inbox", observed_at=T0)
    assert report(tmp_path, [day(10, "19:00", "20:35", status="cancelled"), day(11, "10:00", "11:35")])[1] == [("10:00", "cancelled"), ("01:00", "scheduled")]


def test_a_small_move_read_twice_stays_on(tmp_path):
    put(tmp_path, OLD, source="inbox")
    for at in (T1, T2):
        assert report(tmp_path, [OFF, day(10, "12:30", "14:05")], at=at)[1] == [("03:30", "scheduled")]


@pytest.mark.parametrize("known", [None, OLD])
def test_a_booking_and_its_cancellation_in_one_report_end_cancelled(tmp_path, known):
    if known:
        put(tmp_path, known, source="inbox")
    assert report(tmp_path, [NEW, {**NEW, "status": "cancelled"}])[1] == [("06:00", "cancelled")]


@pytest.mark.parametrize("saved,rows,after", [
    (((10, "19:00"), (11, "10:00")), ((10, "19:00", "cancelled"), (11, "10:05", "scheduled")), [("10:00", "cancelled"), ("01:05", "scheduled")]),
    (((10, "12:00"), (11, "12:00")), ((11, "12:00", "cancelled"), (10, "22:00", "scheduled")), [("13:00", "scheduled"), ("03:00", "cancelled")])])
def test_one_day_cancelled_and_the_other_moved_in_one_mail(tmp_path, saved, rows, after):
    make = lambda number, start, **more: day(number, start, "23:30", **more)
    tf.record_facts(Ledger(tmp_path), "trip", [make(*row) for row in saved], "inbox", observed_at=T0)
    assert report(tmp_path, [make(number, start, status=status) for number, start, status in rows])[1] == after


@pytest.mark.parametrize("known", [True, False])
def test_a_cancelled_flight_and_its_replacement_with_another_number_are_two(tmp_path, known):
    if known:
        put(tmp_path, OLD, source="inbox")
    assert report(tmp_path, [OFF, {**NEW, "number": "777"}])[1] == [("03:00", "cancelled"), ("06:00", "scheduled")]


def test_a_cancellation_next_to_a_flight_between_other_airports_counts(tmp_path):
    put(tmp_path, OLD, source="inbox")
    rows = [{**OFF, "destination": "AKJ"}, {**NEW, "origin": "NRT", "destination": "AKJ"}]
    assert report(tmp_path, rows)[1] == [("03:00", "cancelled"), ("06:00", "scheduled")]


def test_a_repeated_row_leaves_the_other_day_alone(tmp_path):
    tf.record_facts(Ledger(tmp_path), "trip", [day(10, "19:00", "20:35"), day(11, "19:00", "20:35")], "inbox", observed_at=T0)
    assert report(tmp_path, [day(11, "08:00", "09:35")] * 2)[1] == [("23:00", "scheduled"), ("10:00", "scheduled")]


def test_a_new_time_that_is_too_old_does_not_swallow_a_cancellation(tmp_path):
    put(tmp_path, OLD, at=T1, source="inbox")
    assert report(tmp_path, [{**OFF, "observed_at": T2}, {**NEW, "observed_at": T0}])[1] == [("03:00", "cancelled")]


def test_old_news_beside_the_new_time_changes_nothing(tmp_path):
    put(tmp_path, OLD, at=T1, source="inbox")
    assert report(tmp_path, [{**OLD, "observed_at": T0}, {**NEW, "observed_at": T2}])[1] == [("06:00", "scheduled")]


def test_a_cancellation_a_few_minutes_off_still_counts_beside_the_next_day(tmp_path):
    tf.record_facts(Ledger(tmp_path), "trip", [day(10, "19:00", "20:35"), day(11, "10:00", "11:35")], "inbox", observed_at=T0)
    assert report(tmp_path, [day(10, "19:05", "20:35", status="cancelled"), day(11, "10:00", "11:35")])[1] == [("10:05", "cancelled"), ("01:00", "scheduled")]


def test_the_first_time_is_known_after_many_moves(tmp_path):
    for at, row in ((T0, day(10, "10:00", "11:35")), (T1, day(10, "20:00", "21:35")), (T2, day(11, "06:00", "07:35"))):
        put(tmp_path, row, at=at, source="inbox")
    off = day(10, "10:00", "11:35", status="cancelled")
    assert "not_applied" not in report(tmp_path, [off], at=T1)[0]  # Read late, written before the last move.
    result, after = report(tmp_path, [off], at="2026-11-04T00:00:00+00:00")
    assert after == [("21:00", "scheduled")] and result["not_applied"][0]["reason"] == "old_time"


def test_the_first_time_is_known_after_a_change_of_airport(tmp_path):
    put(tmp_path, OLD, source="inbox")
    put(tmp_path, {**NEW, "origin": "NRT"}, at=T1, source="inbox")
    result, after = report(tmp_path, [OFF])
    assert after == [("06:00", "scheduled")] and result["not_applied"][0]["reason"] == "old_time"


def test_small_moves_that_add_up_are_remembered(tmp_path):
    for at, start in ((T0, "12:00"), (T1, "12:30"), (T2, "13:00")):
        put(tmp_path, day(10, start, "14:35"), at=at, source="inbox")
    result, after = report(tmp_path, [OFF], at="2026-11-04T00:00:00+00:00")
    assert after == [("04:00", "scheduled")] and result["not_applied"][0]["reason"] == "old_time"


def test_an_unchanged_flight_named_after_a_new_one_stays_unchanged(tmp_path):
    first = put(tmp_path, day(10, "19:00", "20:35"), source="inbox")[0]
    result, flights = report(tmp_path, [day(11, "08:00", "09:35"), day(10, "19:00", "20:35")])
    assert flights == [("10:00", "scheduled"), ("23:00", "scheduled")] and result["segments"][0]["segment_id"] == first["segment_id"]


def test_a_row_repeated_in_one_report_is_one_flight(tmp_path):
    root = Ledger(tmp_path)
    assert len(tf.record_facts(root, "trip", [day(10, "19:00", "20:35")] * 2, "user", observed_at=T0)["segments"]) == 1
    assert len(tf.record_facts(root, "trip", [day(10, "21:00", "22:35")] * 2, "user", observed_at=T1)["segments"]) == 1


@pytest.mark.parametrize("status", ["scheduled", "delayed"])
def test_a_new_booking_from_a_weaker_source_does_not_bring_a_cancelled_flight_back(tmp_path, status):
    put(tmp_path, day(10, "21:00", "22:35", status="cancelled"))
    after = tf.record_facts(Ledger(tmp_path), "trip", [day(11, "08:00", "09:35", status=status)], "inbox", observed_at=T1)
    assert [(item["scheduled_departure"], item["status"]) for item in after["segments"]] == [("2026-11-10T12:00:00+00:00", "cancelled")] and after["not_applied"]
    rebooked = put(tmp_path, day(11, "08:00", "09:35"), at=T2)
    assert [(item["scheduled_departure"], item["status"]) for item in rebooked] == [("2026-11-10T23:00:00+00:00", "scheduled")]


@pytest.mark.parametrize("before,after", [("12:00", "12:10"), ("07:00", "10:00")])  # The second also crosses midnight UTC.
def test_another_airport_in_the_same_city_is_still_the_same_flight(tmp_path, before, after):
    put(tmp_path, day(10, before, "13:35"))
    changed = put(tmp_path, {**day(10, after, "13:45"), "origin": "NRT"}, at=T1)
    assert [segment["origin"] for segment in changed] == ["NRT"]


def test_a_trip_that_already_holds_both_versions_keeps_working(tmp_path):
    def two(data):
        data["segments"] = [{**segment, "status": "scheduled", "source": "user", "observed_at": T0, "segment_id": "ZZ501:" + date}
                            for date, segment in (("2026-11-09", leg("2026-11-09T22:00:00+00:00", "2026-11-09T23:35:00+00:00")),
                                                  ("2026-11-10", leg("2026-11-10T01:00:00+00:00", "2026-11-10T02:35:00+00:00")))]
    tw._mutate(Ledger(tmp_path), "pa:trip-facts:trip", two)
    after = put(tmp_path, day(10, "10:30", "12:05"), at=T1)
    assert times(after) == ["2026-11-09T22:00:00+00:00", "2026-11-10T01:30:00+00:00"]
