"""A first leg that moves past the onward flight is a missed connection (#455)."""
import pytest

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
    result = changed(tmp_path)
    assert list(result) == ["LHR"] and result["LHR"]["connection_at_risk"] is True


def test_a_plan_made_while_the_first_leg_is_in_the_air_keeps_the_whole_trip(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, LATE, at=T1)
    flying = tw.plan(Ledger(tmp_path), "trip", at="2026-11-10T15:30:00+00:00", hb2_timezone="UTC")
    assert [row[2] for row in flying["inputs"]["facts_signature"]] == ["LHR", "FRA", "SIN"]


@pytest.mark.parametrize("landing,missed", [("10T08:40:00", False), ("10T11:40:00", False), ("10T13:20:00", True), ("10T16:40:00", True)])
@pytest.mark.parametrize("again", [False, True])
def test_a_cancelled_first_leg_with_a_replacement_is_missed_only_if_that_lands_too_late(tmp_path, landing, missed, again):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    start = "10T15:00:00" if landing > "10T14" else "10T10:00:00" if landing > "10T09" else "10T07:00:00"  # The last one leaves before the cancelled flight.
    put(tmp_path, {**FIRST, "status": "cancelled"}, leg("8", "LHR", "FRA", start, landing), at=T1)
    if again:
        plan(tmp_path)
    assert changed(tmp_path)["LHR"].get("connection_at_risk", False) is missed


@pytest.mark.parametrize("last", [(), (LAST,)])
@pytest.mark.parametrize("between", [False, True])
def test_the_whole_trip_stays_planned_when_the_missed_flight_is_rebooked(tmp_path, last, between):
    put(tmp_path, FIRST, ONWARD, *last)
    plan(tmp_path)
    put(tmp_path, LATE, at=T1)
    if between:
        plan(tmp_path)
    put(tmp_path, {**ONWARD, "status": "cancelled"}, leg("6", "FRA", "SIN", "10T19:00:00", "11T03:00:00"), at="2026-11-03T00:00:00+00:00")
    after = plan(tmp_path)
    assert after["leave_by"]["at"] == "2026-11-10T11:00:00+00:00"
    assert [row[0].split(":")[0] for row in after["inputs"]["facts_signature"]] == ["ZZ1", "ZZ2", "ZZ6", *["ZZ3" for _ in last]]


def test_a_moved_leg_that_is_then_cancelled_is_still_a_missed_connection(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, LATE, at=T1)
    plan(tmp_path)
    put(tmp_path, {**LATE, "status": "cancelled"}, at="2026-11-03T00:00:00+00:00")
    assert changed(tmp_path)["LHR"]["connection_at_risk"] is True


@pytest.mark.parametrize("how", ["moved", "rebooked"])
def test_a_plan_is_made_when_the_missed_flight_lands_before_the_first_one_leaves(tmp_path, how):
    hop = leg("2", "FRA", "SIN", "10T13:00:00", "10T14:00:00")
    put(tmp_path, FIRST, hop)
    plan(tmp_path)
    put(tmp_path, *([LATE] if how == "moved" else [{**FIRST, "status": "cancelled"}, {**LATE, "number": "8"}]), at=T1)
    after = plan(tmp_path)
    assert after["leave_by"]["at"] == "2026-11-10T11:00:00+00:00"
    assert after["inputs"]["arrival_at"] == "2026-11-10T17:40:00+01:00"  # Until it is rebooked, the trip ends in Frankfurt.


def test_the_missed_connection_is_still_told_after_a_new_plan(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    assert not changed(tmp_path)
    put(tmp_path, LATE, at=T1)
    plan(tmp_path)
    result = changed(tmp_path)
    assert list(result) == ["LHR"] and (result["LHR"]["reason"], result["LHR"]["connection_at_risk"]) == ("missed_connection", True)


def test_an_onward_flight_moved_before_the_first_leg_lands_is_a_missed_connection(tmp_path):
    root = Ledger(tmp_path)
    root.put("trip", "trip", {"events": [{"summary": "Lunch in Singapore", "start": "2026-11-11T02:00:00+00:00", "end": "2026-11-11T03:00:00+00:00"},
                                         {"summary": "Dinner in Sydney", "start": "2026-11-11T13:30:00+00:00", "end": "2026-11-11T15:00:00+00:00"}]})
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, leg("2", "FRA", "SIN", "10T08:00:00", "10T20:00:00"), at=T1)
    told = tw.disruption(root, "trip", at=AT)
    assert [(item["origin"], item["reason"], item.get("connection_at_risk", False)) for item in told["changed_legs"]] == [
        ("LHR", "missed_connection", True), ("FRA", "rescheduled", False)]
    assert {item["title"]: item["reason"] for item in told["unlinked"]} == {"Lunch in Singapore": "after_missed_connection"}
    put(tmp_path, leg("2", "FRA", "SIN", "10T11:50:00", "10T23:50:00"), at="2026-11-03T00:00:00+00:00")
    assert list(changed(tmp_path)) == ["FRA"]  # Earlier, but the first leg lands before.


def test_a_cancelled_first_leg_without_a_replacement_is_a_missed_connection(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, {**FIRST, "status": "cancelled"}, at=T1)
    assert changed(tmp_path)["LHR"]["connection_at_risk"] is True


@pytest.mark.parametrize("landing,missed", [("20T11:40:00", False), ("20T22:00:00", True)])
def test_a_cancelled_leg_on_the_way_home_outside_the_plan(tmp_path, landing, missed):
    home = leg("4", "SIN", "FRA", "20T01:00:00", "20T10:00:00"), leg("5", "FRA", "LHR", "20T12:00:00", "20T13:40:00")
    put(tmp_path, FIRST, ONWARD, *home)
    plan(tmp_path)
    late = landing > "20T12"
    put(tmp_path, {**home[0], "status": "cancelled"}, leg("9", "SIN", "FRA", "20T13:00:00" if late else "20T02:40:00", landing), at=T1)
    assert any(item.get("connection_at_risk") for item in tw.disruption(Ledger(tmp_path), "trip", at=AT)["changed_legs"]) is missed


def test_a_replacement_planned_before_the_old_flight_is_marked_cancelled(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, {**LATE, "number": "8"}, at=T1)
    plan(tmp_path)
    put(tmp_path, {**FIRST, "status": "cancelled"}, at="2026-11-03T00:00:00+00:00")
    result = {item["segment_id"].split(":")[0]: item.get("connection_at_risk", False) for item in tw.disruption(Ledger(tmp_path), "trip", at=AT)["changed_legs"]}
    assert result == {"ZZ1": False, "ZZ8": True}
    after = plan(tmp_path)
    assert after["leave_by"]["at"] == "2026-11-10T11:00:00+00:00"
    assert [row[0].split(":")[0] for row in after["inputs"]["facts_signature"]] == ["ZZ1", "ZZ8", "ZZ2", "ZZ3"]


def test_an_onward_flight_that_has_left_is_not_called_missed_over_a_few_minutes(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    few = {**FIRST, "status": "landed", "estimated_arrival": "2026-11-10T13:05:00+00:00", "scheduled_arrival": "2026-11-10T12:50:00+00:00"}
    put(tmp_path, few, at=T1)
    plan(tmp_path)
    assert list(changed(tmp_path)) == ["LHR"]
    put(tmp_path, {**ONWARD, "status": "departed"}, at="2026-11-03T00:00:00+00:00")
    assert not changed(tmp_path)  # The owner may well be on it.


@pytest.mark.parametrize("status", ["scheduled", "departed"])
def test_a_missed_connection_is_still_told_after_the_missed_flight_has_left(tmp_path, status):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, {**FIRST, "status": "cancelled"}, {**LATE, "number": "8", "status": status}, {**ONWARD, "status": "departed"}, at=T1)
    result = tw.disruption(Ledger(tmp_path), "trip", at=AT)["changed_legs"]
    assert [item["missed_flight"]["segment_id"][:3] for item in result if item.get("connection_at_risk")] == ["ZZ2"]


@pytest.mark.parametrize("change", [{"status": "delayed", "estimated_departure": "2026-11-10T13:00:00+00:00", "estimated_arrival": "2026-11-10T14:40:00+00:00"},
                                    {"scheduled_departure": "2026-11-10T11:30:00+00:00", "scheduled_arrival": "2026-11-10T13:10:00+00:00"}])
def test_the_flight_the_owner_switched_to_is_never_the_missed_one(tmp_path, change):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, {**FIRST, **change}, leg("8", "LHR", "FRA", "10T10:30:00", "10T12:10:00"), at=T1)
    for _ in range(2):
        told = tw.disruption(Ledger(tmp_path), "trip", at=AT)
        assert [item["missed_flight"]["segment_id"][:3] for item in told["changed_legs"] if item.get("connection_at_risk")] == ["ZZ2"]
        assert "If they replaced this leg instead, record this leg as cancelled" in told["next_step"]
        plan(tmp_path)
    put(tmp_path, {**FIRST, **change, "status": "cancelled"}, at="2026-11-03T00:00:00+00:00")
    assert not any(item.get("connection_at_risk") for item in changed(tmp_path).values())
    assert plan(tmp_path)["leave_by"]["at"] == "2026-11-10T06:30:00+00:00"


def test_a_spare_flight_that_is_cancelled_again_changes_nothing(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST, {**LATE, "number": "8"})
    plan(tmp_path)
    put(tmp_path, {**LATE, "number": "8", "status": "cancelled"}, leg("1", "LHR", "FRA", "10T14:30:00", "10T16:10:00"), at=T1)
    after = plan(tmp_path)
    assert after["leave_by"]["at"] == "2026-11-10T10:30:00+00:00" and after["inputs"]["facts_signature"][0][0].startswith("ZZ1:")


def test_the_warning_ends_when_the_missed_flight_is_recorded_as_cancelled(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, LATE, leg("6", "FRA", "SIN", "10T19:00:00", "11T03:00:00"), at=T1)
    plan(tmp_path)
    told = tw.disruption(Ledger(tmp_path), "trip", at=AT)
    assert told["changed_legs"][0]["missed_flight"]["segment_id"].startswith("ZZ2:") and "record missed_flight, not this leg" in told["next_step"]
    put(tmp_path, {**ONWARD, "status": "cancelled"}, at="2026-11-03T00:00:00+00:00")
    plan(tmp_path)
    assert not any(item.get("connection_at_risk") for item in changed(tmp_path).values())


def test_what_hangs_on_the_missed_flight_is_listed_up_to_the_next_one(tmp_path):
    root = Ledger(tmp_path)
    root.put("trip", "trip", {"events": [{"summary": title, "start": f"2026-11-{start}+00:00", "end": f"2026-11-{end}+00:00"} for title, start, end in (
        ("Lunch in Frankfurt", "10T11:30:00", "10T12:30:00"), ("Pickup in Singapore", "11T01:30:00", "11T02:30:00"), ("Dinner in Sydney", "11T13:30:00", "11T15:00:00"))]})
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, {**FIRST, "status": "cancelled"}, {**LATE, "number": "8"}, at=T1)
    listed = [item.get("summary") or item.get("title") for item in tw.disruption(root, "trip", at=AT)["unlinked"]]
    assert "Pickup in Singapore" in listed and "Dinner in Sydney" not in listed


def test_an_order_saved_from_a_typing_error_heals(tmp_path):
    put(tmp_path, FIRST, leg("2", "FRA", "SIN", "11T10:00:00", "11T22:00:00"), LAST)  # Should have been the evening before.
    wrong = plan(tmp_path)
    assert [row[2] for row in wrong["inputs"]["facts_signature"]] == ["LHR", "SIN", "FRA"]
    put(tmp_path, leg("2", "FRA", "SIN", "10T18:00:00", "11T03:00:00"), at=T1)
    right = plan(tmp_path)
    assert [row[2] for row in right["inputs"]["facts_signature"]] == ["LHR", "FRA", "SIN"] and right["inputs"]["arrival_at"] == "2026-11-11T23:00:00+11:00"


def order(*segments, planned=("ZZ1", "ZZ2", "ZZ3"), at="2026-11-10T00:00:00+00:00"):
    stored = [{"status": "scheduled", **s, "segment_id": "ZZ" + s["number"]} for s in segments]
    return [s["number"] for s in trip_math._next_journey(stored, tf._time(at), list(planned))]


LATE = leg("1", "LHR", "FRA", "10T15:00:00", "10T16:40:00")


def test_the_saved_plan_decides_the_order():
    assert order(ONWARD, LATE, LAST) == ["1", "2", "3"]
    assert order(LATE, leg("2", "FRA", "SIN", "10T16:00:00", "11T04:00:00"), leg("3", "SIN", "SYD", "10T14:00:00", "11T12:00:00")) == ["1", "2", "3"]  # Two legs moved.
    assert order(leg("2", "FRA", "SIN", "10T13:00:00", "10T14:20:00"), LATE, LAST) == ["1", "2", "3"]  # The onward flight has landed by then.
    assert order(ONWARD, LATE, LAST, planned=()) == ["2"]  # Without a plan nothing tells which comes first.


def test_the_way_home_from_another_city_is_never_the_first_flight():
    out, home = leg("1", "LHR", "FRA", "10T16:30:00", "10T18:10:00"), leg("6", "SIN", "LHR", "10T18:00:00", "10T20:00:00")
    assert order(out, home, planned=("ZZ1",)) == ["1"]


def test_a_flight_that_replaces_a_cancelled_one_takes_its_place():
    off = {**FIRST, "status": "cancelled"}
    assert order(off, ONWARD, {**LATE, "number": "8"}, LAST) == ["1", "8", "2", "3"]
    assert order(off, ONWARD, leg("8", "LHR", "FRA", "10T07:00:00", "10T08:40:00"), LAST) == ["8", "1", "2", "3"]
    assert order(FIRST, ONWARD, {**LATE, "number": "8"}, LAST) == ["1", "2", "8", "3"]  # Nothing is cancelled.
    assert order(off, ONWARD, leg("8", "LHR", "SIN", "10T15:00:00", "11T03:00:00"), LAST) == ["1", "2", "8", "3"]  # Another route.
    assert order(off, ONWARD, leg("8", "LHR", "FRA", "10T07:00:00", "10T08:40:00"), LAST, planned=("ZZ1", "ZZ3", "ZZ2")) == ["8", "1", "2", "3"]  # A wrong saved order.
    assert order(off, ONWARD, leg("8", "LHR", "FRA", "12T15:00:00", "12T16:40:00"), LAST)[:2] == ["1", "2"]  # Two days later.


def test_a_trip_put_in_order_is_seen_once_while_it_runs():
    stored = [{"status": "scheduled", **s, "segment_id": "ZZ" + s["number"]} for s in (ONWARD, LATE, LAST)]
    called_off = {**leg("7", "FRA", "LHR", "10T14:00:00", "10T15:40:00", status="cancelled"), "segment_id": "ZZ7"}  # Between them by time.
    for segments, expected in ((stored, [["1", "2", "3"]]), ([*stored[:2], called_off], [["1"], ["2", "7"]])):  # In two parts, but not lost.
        running = trip_math._in_progress_journeys(segments, tf._time("2026-11-10T15:30:00+00:00"), planned=["ZZ1", "ZZ2", "ZZ3"])
        assert [[s["number"] for s in journey] for journey in running] == expected


def test_after_a_new_plan_it_is_still_a_missed_connection_and_the_watch_uses_the_first_airport(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, LATE, at=T1)
    plan(tmp_path, arm=["watch"])
    root = Ledger(tmp_path)
    tw.record_wake(root, "trip", "watch", "w_1")
    watch = root.get("action", "pa:observe-watch:" + tw._watch_id("trip"))["fields"]
    assert (watch["origin"]["iata"], watch["origin"]["tz"], watch["destination"]["iata"]) == ("LHR", "Europe/London", "SYD")
    assert watch["planned_order"] == ["ZZ1:2026-11-10", "ZZ2:2026-11-10", "ZZ3:2026-11-11"] and len(watch["planned_itinerary"]) == 3
    put(tmp_path, {**LATE, "status": "delayed", "estimated_arrival": "2026-11-10T18:00:00+00:00"}, at="2026-11-03T00:00:00+00:00")
    assert changed(tmp_path)["LHR"]["connection_at_risk"] is True


def test_the_warning_is_still_there_the_next_morning_but_not_for_good(tmp_path):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, {**LATE, "status": "landed"}, at="2026-11-10T17:00:00+00:00")
    told = lambda at: [item["origin"] for item in tw.disruption(Ledger(tmp_path), "trip", at=at)["changed_legs"] if item.get("connection_at_risk")]
    assert told("2026-11-11T07:00:00+00:00") == ["LHR"] and told("2026-11-11T17:00:00+00:00") == []


@pytest.mark.parametrize("first", [{**FIRST, "estimated_arrival": "2026-11-10T13:30:00+00:00"}, leg("1", "LHR", "FRA", "10T11:50:00", "10T13:30:00")])
def test_a_flight_that_left_without_the_owner_stays_missed(tmp_path, first):
    put(tmp_path, FIRST, ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, first, at=T1)
    for left in ({}, {"estimated_departure": "2026-11-10T13:05:00+00:00"}):
        put(tmp_path, {**ONWARD, "status": "departed", **left}, at="2026-11-03T00:00:00+00:00")
        assert changed(tmp_path)["LHR"]["connection_at_risk"] is True


def test_after_a_new_plan_only_an_unknown_departure_gets_the_allowance(tmp_path):
    put(tmp_path, leg("1", "LHR", "FRA", "10T11:50:00", "10T13:30:00"), ONWARD, LAST)
    plan(tmp_path)
    put(tmp_path, {**ONWARD, "status": "departed"}, at=T1)
    assert changed(tmp_path) == {}
    put(tmp_path, {**ONWARD, "status": "departed", "estimated_departure": "2026-11-10T13:05:00+00:00"}, at="2026-11-03T00:00:00+00:00")
    assert changed(tmp_path)["LHR"]["reason"] == "missed_connection"


def test_a_plan_made_in_the_air_keeps_the_onward_flight_that_would_have_landed_first(tmp_path):
    put(tmp_path, FIRST, leg("2", "FRA", "SIN", "10T12:00:00", "10T14:00:00"))
    plan(tmp_path)
    put(tmp_path, leg("1", "LHR", "FRA", "10T17:00:00", "11T03:00:00"), at=T1)
    flying = tw.plan(Ledger(tmp_path), "trip", at="2026-11-11T02:30:00+00:00", hb2_timezone="UTC")
    assert [row[2] for row in flying["inputs"]["facts_signature"]] == ["LHR", "FRA"]


def test_a_saved_order_that_was_wrong_heals_by_the_times_of_today(tmp_path):
    put(tmp_path, FIRST, leg("2", "FRA", "SIN", "11T06:00:00", "11T18:00:00"), LAST)
    plan(tmp_path)
    put(tmp_path, ONWARD, at=T1)
    put(tmp_path, {**FIRST, "estimated_arrival": "2026-11-10T14:00:00+00:00"}, at="2026-11-03T00:00:00+00:00")
    assert changed(tmp_path)["LHR"]["missed_flight"]["origin"] == "FRA"
