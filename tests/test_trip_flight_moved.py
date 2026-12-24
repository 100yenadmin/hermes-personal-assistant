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
    ("2026-11-10T06:30:00+09:00", "2026-11-10T08:05:00+09:00"),  # More than twelve hours, on the same day.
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


def test_a_new_estimate_for_the_new_schedule_is_kept(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"))
    moved = put(tmp_path, day(10, "10:00", "11:35", status="delayed", estimated_departure="2026-11-10T10:20:00+09:00"), at=T1)[0]
    assert moved["estimated_departure"] == "2026-11-10T01:20:00+00:00"


def test_the_next_leg_under_the_same_number_is_a_flight_of_its_own(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"))
    legs = put(tmp_path, {**day(10, "10:00", "11:00"), "origin": "CTS", "destination": "AKJ"})  # Three hours later, on the next UTC date.
    assert [(item["origin"], item["destination"]) for item in legs] == [("HND", "CTS"), ("CTS", "AKJ")]


def test_a_weaker_source_still_cannot_move_it_and_an_old_report_is_ignored(tmp_path):
    put(tmp_path, day(10, "07:00", "08:35"), at=T1)
    seen = put(tmp_path, day(10, "10:00", "11:35", estimated_departure="2026-11-10T10:00:00+09:00"), at=T2, source="observer")
    assert times(seen) == ["2026-11-09T22:00:00+00:00"] and seen[0]["estimated_departure"] == "2026-11-10T01:00:00+00:00"
    assert times(put(tmp_path, day(10, "11:00", "12:35"), at=T0)) == ["2026-11-09T22:00:00+00:00"]


def test_another_airport_on_the_same_date_is_still_the_same_flight(tmp_path):
    put(tmp_path, day(10, "12:00", "13:35"))
    changed = put(tmp_path, {**day(10, "12:10", "13:45"), "origin": "NRT"}, at=T1)
    assert [segment["origin"] for segment in changed] == ["NRT"]


def test_a_trip_that_already_holds_both_versions_keeps_working(tmp_path):
    def two(data):
        data["segments"] = [{**segment, "status": "scheduled", "source": "user", "observed_at": T0, "segment_id": "ZZ501:" + date}
                            for date, segment in (("2026-11-09", leg("2026-11-09T22:00:00+00:00", "2026-11-09T23:35:00+00:00")),
                                                  ("2026-11-10", leg("2026-11-10T01:00:00+00:00", "2026-11-10T02:35:00+00:00")))]
    tw._mutate(Ledger(tmp_path), "pa:trip-facts:trip", two)
    after = put(tmp_path, day(10, "10:30", "12:05"), at=T1)
    assert times(after) == ["2026-11-09T22:00:00+00:00", "2026-11-10T01:30:00+00:00"]
