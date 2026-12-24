"""A first leg that moves past the onward flight is a missed connection (#455)."""
from personal_assistant import trip_facts as tf, trip_math, trip_watch as tw
from personal_assistant.state import Ledger

T0, T1, AT = "2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00", "2026-11-08T00:00:00+00:00"
ZONES = {"LHR": "Europe/London", "FRA": "Europe/Berlin", "SIN": "Asia/Singapore", "SYD": "Australia/Sydney"}


def leg(number, origin, destination, departure, arrival, **fields):
    return {"carrier": "ZZ", "number": number, "origin": origin, "destination": destination, "origin_timezone": ZONES[origin],
            "destination_timezone": ZONES[destination], "scheduled_departure": f"2026-11-{departure}+00:00", "scheduled_arrival": f"2026-11-{arrival}+00:00", **fields}


FIRST = leg("1", "LHR", "FRA", "10T09:00:00", "10T10:40:00")
ONWARD = leg("2", "FRA", "SIN", "10T13:00:00", "11T01:00:00")
LAST = leg("3", "SIN", "SYD", "11T04:00:00", "11T12:00:00")


def put(root, *segments, at=T0):
    tf.record_facts(Ledger(root), "trip", list(segments), "user", observed_at=at)


def plan(root, **fields):
    return tw.plan(Ledger(root), "trip", at=AT, hb2_timezone="UTC", airport_transfer_minutes=60, **fields)


def changed(root):
    return {item["origin"]: item for item in tw.disruption(Ledger(root), "trip", at=AT)["changed_legs"]}


def test_a_first_leg_moved_past_the_onward_flight_is_a_missed_connection(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, leg("1", "LHR", "FRA", "10T15:00:00", "10T16:40:00"), at=T1)
    result = changed(tmp_path)
    assert list(result) == ["LHR"] and result["LHR"]["connection_at_risk"] is True


def test_the_plan_still_starts_with_the_first_leg(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    assert plan(tmp_path)["leave_by"]["at"] == "2026-11-10T05:00:00+00:00"
    put(tmp_path, leg("1", "LHR", "FRA", "10T15:00:00", "10T16:40:00"), at=T1)
    status = tw.dispatch(Ledger(tmp_path), {"action": "status", "trip_id": "trip", "at": AT})
    after = plan(tmp_path)
    for value in (status, after):
        assert value["leave_by"]["at"] == "2026-11-10T11:00:00+00:00"
    assert [row[2] for row in after["inputs"]["facts_signature"]] == ["LHR", "FRA", "SIN"] and after["inputs"]["arrival_at"] == "2026-11-11T23:00:00+11:00"


def test_a_leg_that_still_connects_or_belongs_to_the_way_home_is_not_at_risk(tmp_path):
    home = leg("9", "SYD", "LHR", "20T04:00:00", "21T04:00:00")
    put(tmp_path, FIRST, ONWARD, LAST, home)
    plan(tmp_path)
    put(tmp_path, leg("1", "LHR", "FRA", "10T10:00:00", "10T11:40:00"), at=T1)
    result = changed(tmp_path)
    assert list(result) == ["LHR"] and "connection_at_risk" not in result["LHR"]


def test_the_last_leg_moved_past_the_way_home_is_at_risk(tmp_path):
    out, home = leg("1", "LHR", "FRA", "10T09:00:00", "10T10:40:00"), leg("2", "FRA", "LHR", "10T18:00:00", "10T19:40:00")
    put(tmp_path, out, home)
    plan(tmp_path)
    put(tmp_path, leg("1", "LHR", "FRA", "10T18:30:00", "10T20:10:00"), at=T1)
    assert changed(tmp_path)["LHR"]["connection_at_risk"] is True


def order(*segments, at="2026-11-10T00:00:00+00:00"):
    return [s["number"] for s in trip_math._next_journey(list(segments), tf._time(at))]


def test_only_a_leg_that_cannot_come_later_is_put_first():
    late = leg("1", "LHR", "FRA", "10T15:00:00", "10T16:40:00")
    assert order(ONWARD, late, LAST) == ["1", "2", "3"]
    assert order(ONWARD, {**late, "status": "cancelled"}, LAST)[0] == "2"
    assert order(late, ONWARD, LAST, at="2026-11-10T14:00:00+00:00")[0] == "1"
    # A day trip: out in the morning, a train in between, home from another city in the evening.
    assert order(leg("5", "FRA", "SIN", "10T06:00:00", "10T07:00:00"), leg("6", "LHR", "FRA", "10T18:00:00", "10T19:40:00"))[0] == "5"
    assert order(leg("5", "FRA", "SIN", "10T06:00:00", "10T19:00:00"), leg("6", "SIN", "FRA", "10T18:00:00", "10T23:00:00")) == ["5"]
    # Someone else's flight at the same time.
    assert order(leg("5", "FRA", "SIN", "10T06:00:00", "10T19:00:00"), leg("6", "LHR", "SYD", "10T18:00:00", "11T18:00:00"))[0] == "5"


def test_a_journey_put_in_order_is_seen_once_while_it_runs():
    late = leg("1", "LHR", "FRA", "10T15:00:00", "10T16:40:00", status="scheduled")
    segments = [{**ONWARD, "status": "scheduled"}, late, {**LAST, "status": "scheduled"}]
    called_off = leg("7", "FRA", "LHR", "10T14:00:00", "10T15:40:00", status="cancelled")  # Between the two by time, but part of neither.
    running = list(trip_math._in_progress_journeys(segments, tf._time("2026-11-10T15:30:00+00:00")))
    assert [[s["number"] for s in journey] for journey in running] == [["1", "2", "3"]]
    running = list(trip_math._in_progress_journeys([*segments[:2], called_off], tf._time("2026-11-10T15:30:00+00:00")))
    assert [[s["number"] for s in journey] for journey in running] == [["1", "2"]]
