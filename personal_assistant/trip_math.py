"""Assumption-labelled trip timing, independent of the ledger and providers."""
import datetime as dt
from zoneinfo import ZoneInfo

WEATHER_EXTRA_MINUTES = {"clear": 0, "gusts": 15, "heavy rain": 30, "freezing": 30, "thunderstorm": 30, "snow": 45}
ARRIVAL_DEFAULTS = {"processing_minutes": 45, "transfer_minutes": 60, "buffer_minutes": 15}


def _time(value):
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("trip times must include a timezone")
    return parsed.astimezone(dt.timezone.utc)


def in_plan_order(segments, planned, departs=None):
    """Flights by departure, but those of a saved plan (`planned`: its ids, in order) keep their order when an airline moves one past the next.

    A flight that replaces a cancelled one of the plan stands beside it, also when it is in the plan itself. If the live flights connect in the order of their times, that order is right."""
    ordered, rank = sorted(segments, key=departs or (lambda s: _time(s["scheduled_departure"]))), {}
    for segment in ordered:
        if segment.get("segment_id") in planned:
            rank[segment["segment_id"]] = planned.index(segment["segment_id"])
        for old in ordered:
            if planned and old.get("segment_id") in planned and old.get("status") == "cancelled" and replaces(segment, old):
                later = _time(segment["scheduled_departure"]) > _time(old["scheduled_departure"])
                beside = planned.index(old["segment_id"]) + (0.5 if later else -0.5)
                rank[segment["segment_id"]] = min(beside, rank.get(segment["segment_id"], beside))
    in_plan = [s for s in ordered if s.get("segment_id") in rank]
    by_time = sorted((s for s in in_plan if s.get("status") != "cancelled"), key=lambda s: _time(s["scheduled_departure"]))
    in_plan.sort(key=lambda s: rank[s["segment_id"]])
    if all(before["destination"] == after["origin"] for before, after in zip(by_time, by_time[1:])):
        live = iter(by_time)  # Cancelled flights keep their place: they have no time any more.
        in_plan = [s if s.get("status") == "cancelled" else next(live) for s in in_plan]
    known = iter(in_plan)
    return [next(known) if s.get("segment_id") in rank else s for s in ordered]


MAYBE_ONE = dt.timedelta(days=7)  # Two flights of one number and route this close, with no way back in between, are probably one that was moved.


def maybe_one(one, other, rows):
    """Whether two stored flights can hardly both be right."""
    first, second = sorted((one, other), key=lambda row: _time(row["scheduled_departure"]))
    leaves, again = _time(first["scheduled_departure"]), _time(second["scheduled_departure"])
    return (all(one.get(k) == other.get(k) is not None for k in ("carrier", "number", "origin", "destination")) and dt.timedelta(0) < again - leaves <= MAYBE_ONE
            and not any(row["destination"] == one["origin"] and row.get("status") != "cancelled" and leaves < _time(row["scheduled_departure"]) < again for row in rows))


def dropped(row, rows):
    """For a cancelled flight, the same one that is on for another day, if any. No journey starts with the cancelled one then."""
    return next((other for other in rows if row.get("status") == "cancelled" != other.get("status") and maybe_one(row, other, rows)), None)


def replaces(new, old):
    """Whether `new` can stand in for the cancelled flight `old`: the same route within a day."""
    return (new is not old and new.get("status") != "cancelled" and all(new[k] == old[k] for k in ("origin", "destination"))
            and abs(_time(new["scheduled_departure"]) - _time(old["scheduled_departure"])) < dt.timedelta(hours=24))


def _next_journey(all_segments, current, planned=()):
    """The next departure plus segments within 24 h of it (connections, rebooked alternatives).

    A flight back to the journey's origin, or one more than 24 h later, starts a later journey."""
    ordered = in_plan_order([s for s in all_segments if not dropped(s, all_segments)], planned)
    upcoming = [s for s in ordered if _time(s["scheduled_departure"]) >= current] or ordered
    journey = upcoming[:1]
    for s in upcoming[1:]:
        if (_time(s["scheduled_departure"]) - _time(journey[-1]["scheduled_arrival"]) > dt.timedelta(hours=24)
                or s["destination"] == journey[0]["origin"]):
            break
        journey.append(s)
    return journey


def last_leg(live):
    """The leg that lands last ends the trip. It isn't always the last of the plan: a missed onward flight can land before the first leg."""
    return max(live, key=lambda s: _time(s["scheduled_arrival"]))


def _latest_arrival(leg):
    scheduled = _time(leg["scheduled_arrival"])
    estimated = leg.get("estimated_arrival")
    return max(scheduled, _time(estimated)) if estimated else scheduled


def _in_progress_journeys(segments, current, *, first_watched=None, planned=()):
    """Yield unfinished journeys in scheduled order, optionally starting at the watched part of each."""
    remaining = sorted(segments, key=lambda s: _time(s["scheduled_departure"]))
    floor = _time(first_watched["scheduled_departure"]) if first_watched is not None else None
    replacement_origin = first_watched["origin"] if first_watched and first_watched.get("status") == "cancelled" else None
    while remaining:
        scheduled_start = _time(remaining[0]["scheduled_departure"])
        journey = _next_journey(remaining, scheduled_start, planned)
        remaining = [s for s in remaining if s not in journey]
        # Keep the cutoff from the full itinerary, even for a watch that began during a layover.
        if remaining and current >= _time(remaining[0]["scheduled_departure"]) >= _time(journey[0]["scheduled_departure"]):
            continue
        if floor is not None:
            # A same-origin replacement can leave earlier than the cancelled leg it replaces.
            start = next((i for i, leg in enumerate(journey)
                          if _time(leg["scheduled_departure"]) >= floor or leg["origin"] == replacement_origin),
                         len(journey))
            journey = journey[start:]
        for leg in journey:
            if leg.get("status") in {"cancelled", "landed"}:
                continue
            departure = _time(leg["scheduled_departure"])
            if leg.get("estimated_departure"):
                departure = min(departure, _time(leg["estimated_departure"]))
            # Only a sign the flight is not over (departed, delayed, diverted, or an estimate) earns the grace;
            # a plain "scheduled" or "unknown" leg is taken as landed at its scheduled arrival.
            disrupted = (leg.get("status") in {"departed", "delayed", "diverted"}
                         or leg.get("estimated_departure") or leg.get("estimated_arrival"))
            if departure <= current < _latest_arrival(leg) + (dt.timedelta(hours=6) if disrupted else dt.timedelta(0)):
                yield journey
                break


def itinerary(facts):
    """The planned itinerary only: estimates, status and terminals are flight changes, not trip changes."""
    return sorted([s.get(k) for k in ("segment_id", "carrier", "number", "origin", "destination", "scheduled_departure",
                                      "scheduled_arrival")] + [s.get("status") == "cancelled"] for s in facts.get("segments", []))


def watched_journey(segments, departure_at, planned_ids, planned=()):
    planned_departures = (_time(s["scheduled_departure"]) for s in segments if s["segment_id"] in planned_ids)
    start = min(planned_departures, default=departure_at - dt.timedelta(minutes=45))
    return _next_journey(segments, start, planned)


def journey_itinerary(segments, departure_at, planned_ids, planned=()):
    return itinerary({"segments": watched_journey(segments, departure_at, planned_ids, planned)})


def _minutes(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("minutes must be a nonnegative integer")
    return value


def _zone(name):
    if name.startswith(("UTC+", "UTC-")):
        return dt.datetime.fromisoformat("2000-01-01T00:00:00" + name[3:]).tzinfo
    return ZoneInfo(name)


def at_airport_by(departure, lead_minutes, origin_tz, *, estimated=None, severity=None, included_minutes=0) -> dict:
    scheduled = _time(departure)
    base = _time(estimated) if estimated else scheduled
    lead = _minutes(lead_minutes)
    included = _minutes(included_minutes)
    extra = max(0, WEATHER_EXTRA_MINUTES.get(severity, 0) - included)
    local = (base - dt.timedelta(minutes=lead + extra)).astimezone(_zone(origin_tz))
    local = local.replace(minute=local.minute // 5 * 5, second=0, microsecond=0)
    return {"at": local.isoformat(), "local_time": local.strftime("%H:%M"), "timezone": origin_tz,
            "basis": "estimated" if estimated else "scheduled", "lead_minutes": lead,
            "weather_extra_minutes": extra, "weather_included_minutes": included, "severity": severity or None,
            "assumed": ["weather_extra_minutes"] if extra else []}


def transfer_for(record, segment) -> int | None:
    """Transfer minutes that apply to this departure, or None.

    A transfer belongs to the departure it was given for: its origin airport when bound, otherwise
    the recorded departure_at within 45 minutes. It never carries to another leg."""
    minutes = record.get("airport_transfer_minutes")
    if minutes is None:
        return None
    segment = segment or {}
    if record.get("airport_transfer_origin"):
        return minutes if record["airport_transfer_origin"] == segment.get("origin") else None
    leg, given = segment.get("scheduled_departure"), record.get("departure_at")
    if not leg:
        return minutes
    return minutes if given and abs(_time(leg) - _time(given)) <= dt.timedelta(minutes=45) else None


def leave_by(departure, lead_minutes, origin_tz, transfer_minutes, **kwargs) -> dict:
    airport = at_airport_by(departure, lead_minutes, origin_tz, **kwargs)
    local = (_time(airport["at"]) - dt.timedelta(minutes=_minutes(transfer_minutes))).astimezone(_zone(origin_tz))
    local = local.replace(minute=local.minute // 5 * 5, second=0, microsecond=0)
    return {**airport, "at": local.isoformat(), "local_time": local.strftime("%H:%M"),
            "transfer_minutes": transfer_minutes, "transfer_source": "recorded",
            "at_airport_by": {k: airport[k] for k in ("at", "local_time")}}


def feasibility(arrival, commitment_at, destination_tz, *, estimated=None, status=None,
                processing_minutes=None, transfer_minutes=None, buffer_minutes=None) -> dict:
    if status in {"cancelled", "canceled", "diverted"}:
        return {"reachable": None, "reason": status}
    scheduled, commitment = _time(arrival), _time(commitment_at)
    landing = _time(estimated) if estimated else scheduled
    values = dict(processing_minutes=processing_minutes, transfer_minutes=transfer_minutes, buffer_minutes=buffer_minutes)
    assumed = [key for key, value in values.items() if value is None]
    values = {key: _minutes(ARRIVAL_DEFAULTS[key] if value is None else value) for key, value in values.items()}
    ready = landing + dt.timedelta(minutes=values["processing_minutes"] + values["transfer_minutes"])
    slack = int((commitment - ready).total_seconds() // 60)
    reachable = slack >= values["buffer_minutes"]
    alternatives = (["tell_them_you_will_be_late", "move_the_commitment", "go_direct_from_airport"] if not reachable
                    else ["go_direct_from_airport"] if slack < values["buffer_minutes"] + 30 else [])
    local = ready.astimezone(_zone(destination_tz))
    return {"reachable": reachable, "basis": "estimated" if estimated else "scheduled",
            "landing_at": landing.isoformat(), "ready_at": local.isoformat(), "ready_local_time": local.strftime("%H:%M"),
            "commitment_at": commitment.isoformat(), "slack_minutes": slack, **values,
            "assumed": assumed, "alternatives": alternatives, "timezone": destination_tz}


def recent_severity(weather, current):
    last = weather.get("last", {})
    return last.get("severity") if last.get("at") and dt.timedelta(0) <= current - _time(last["at"]) <= dt.timedelta(hours=3) else None


def both(row):
    return row['scheduled_departure'] + '/' + row['scheduled_arrival']


def reports(segment, at=None):
    """Other times, or a cancellation at another time, that were reported for a flight that is on and that isn't over. Newest first. The owner hasn't decided about them yet."""
    newest = segment.get('reported')
    if not isinstance(newest, dict) or segment.get('status') in {'cancelled', 'departed', 'landed'}:
        return []
    found = [row for row in (newest, *newest.get('also', [])) if both(row) != both(segment)]
    return found if found and max(_time(row['scheduled_departure']) for row in (segment, *found)) > (_time(at) if at else dt.datetime.now(dt.timezone.utc)) else []


def undecided(segment):
    """One text with all times, the same wherever a flight with an open report is shown."""
    if segment.get('not_settled'):  # A row of the cautious view.
        return segment['not_settled']
    open_ones, other = reports(segment), segment.get('twice')
    if not open_ones and not other:
        return ''
    local = lambda row, key, end, form: _time(row[key]).astimezone(ZoneInfo(segment[end + '_timezone'])).strftime(form)
    def times(row):
        leaves, lands = local(row, 'scheduled_departure', 'origin', '%Y-%m-%d %H:%M'), local(row, 'scheduled_arrival', 'destination', '%Y-%m-%d %H:%M')
        return leaves + ', landing ' + (lands[11:] if lands[:10] == leaves[:10] else lands)

    says = lambda row: times(row) + (' is CANCELLED' if row['status'] == 'cancelled' else '')
    twice = ''
    if other:  # The same text for both flights, so that it is told once.
        first, second = sorted((segment, other), key=lambda row: _time(row['scheduled_departure']))
        twice = (f"NOT SETTLED: {segment['carrier']} {segment['number']} from {segment['origin']} to {segment['destination']} is saved twice, for {times(first)} and for {times(second)}, with no flight back in between. "
                 "The airline may have moved it to another day. Tell the owner both before anything else about this flight, ask which one they take, and count from the earlier one until then. Check the airline if you can, and say what it shows. "
                 "Then save the one they don't take, at its own time, with trip_watch_plan action=record_facts, source user and status cancelled. If they do take both, record either of them again with source user and takes_both true.")
    if not open_ones:
        return twice
    return ((twice + '\n' if twice else '') + f"NOT SETTLED: {segment['carrier']} {segment['number']} from {segment['origin']} is saved for {times(segment)}, but a newer report ({open_ones[0]['source']}) says {says(open_ones[0])}"
            + ''.join(f"; another one says {says(row)}" for row in open_ones[1:]) + ". "
            "Tell the owner all of these before anything else about this flight, and count from the earliest departure still ahead until it is settled. Check the airline if you can, and say what it shows. "
            "Once the owner has decided, save the right times with trip_watch_plan action=record_facts, source user and status scheduled, or cancelled if it is off.")


def all_undecided(segments):
    """Every open question about these flights, each once: two flights that may be one share theirs."""
    return list(dict.fromkeys(text for segment in segments for text in undecided(segment).split('\n') if text))


def cautious(data, at=None):
    """The flights as plans, wakes and leave times count them until it is settled: from the earliest departure that was reported, to the latest landing. Too early does no harm at the start,
    but would make what comes after the flight look reachable.

    Once such a time has passed, the flight may still leave at the saved one, so that counts again. A leg reported to leave before the one that brings the owner there
    keeps its place: `disruption` tells that."""
    segments, early, moment = [], [], (_time(at) if at else dt.datetime.now(dt.timezone.utc))
    rows = data.get('segments') or []
    for segment in rows:
        there = max((_time(leg['scheduled_departure']) for leg in rows if leg['destination'] == segment['origin'] and leg.get('status') != 'cancelled'
                     and dt.timedelta(0) < _time(segment['scheduled_departure']) - _time(leg['scheduled_departure']) <= dt.timedelta(hours=36)), default=moment)
        open_ones, asked = [row for row in reports(segment, at) if row['status'] != 'cancelled'], undecided(segment)
        saved = segment.get('estimated_arrival') or segment['scheduled_arrival']
        first = min((row for row in open_ones if _time(row['scheduled_departure']) > max(moment, there)
                     and abs(_time(row['scheduled_departure']) - _time(segment['scheduled_departure'])) > dt.timedelta(minutes=5)),
                    key=lambda row: _time(row['scheduled_departure']), default=None)
        if first and _time(first['scheduled_departure']) < _time(segment.get('estimated_departure') or segment['scheduled_departure']):
            early.append(first['scheduled_departure'])
            segment = {**{k: v for k, v in segment.items() if k != 'estimated_departure'}, 'not_settled': asked,
                       'saved_departure': segment['scheduled_departure'], 'scheduled_departure': first['scheduled_departure'],
                       'scheduled_arrival': max(segment['scheduled_arrival'], first['scheduled_arrival'], key=_time)}
        lands = segment.get('estimated_arrival') or segment['scheduled_arrival']
        latest = max([lands, *(row.get('estimated_arrival') or row['scheduled_arrival'] for row in open_ones)], key=_time)
        if latest != saved:
            early.append(latest)
            segment = {**segment, 'not_settled': asked, 'saved_arrival': saved, 'estimated_arrival': latest}
        segments.append(segment)
    return {**data, 'segments': segments, 'digest': '+'.join([data['digest'], *early])} if early else data
