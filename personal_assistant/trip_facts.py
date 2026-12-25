"""Validated local flight observations; no provider or calendar dependencies."""
import datetime as dt
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from .privacy import clean
from .state import now

SOURCES = ['user', 'inbox', 'calendar', 'observer', 'simulated']
NEAR = dt.timedelta(minutes=45)  # Two reports this close name the same departure.
SOURCE_RANK = {'user': 3, 'inbox': 2, 'calendar': 1, 'observer': 0, 'simulated': 0}
STATUSES = ['scheduled', 'delayed', 'cancelled', 'departed', 'landed', 'diverted', 'unknown']
SCHEDULE = ('carrier', 'number', 'origin', 'destination', 'origin_timezone', 'destination_timezone',
            'scheduled_departure', 'scheduled_arrival')
OPTIONAL = ('estimated_departure', 'estimated_arrival', 'terminal_departure', 'terminal_arrival')
SEG_SCHEMA = {'type': 'object', 'additionalProperties': False, 'properties': {
    **{k: {'type': 'string', 'pattern': pattern} for k, pattern in {
        'carrier': '^[A-Z0-9]{2,3}$', 'number': r'^\d{1,4}[A-Z]?$',
        'origin': '^[A-Z]{3}$', 'destination': '^[A-Z]{3}$',
        'terminal_departure': '^[A-Za-z0-9 -]{1,8}$', 'terminal_arrival': '^[A-Za-z0-9 -]{1,8}$'}.items()},
    **{k: {'type': 'string'} for k in ('segment_id', 'observed_at', 'origin_timezone', 'destination_timezone',
        'scheduled_departure', 'scheduled_arrival', 'estimated_departure', 'estimated_arrival')},
    'status': {'type': 'string', 'enum': STATUSES}, 'source': {'type': 'string', 'enum': SOURCES}},
    'required': list(SCHEDULE)}


CALENDAR = ("Only the saved flight changed. If the flight is on the owner's calendar, name that event and ask before you change or remove it, unless they already asked for or said yes to "
            "that same calendar change, for a move with this new time. Leave an event with guests, or one on a shared or work calendar, alone and say that it is still there.")


def _time(value):
    parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None:
        raise ValueError('flight times must include a timezone')
    return parsed.astimezone(dt.timezone.utc)


def facts(ledger, trip_id):
    """The stored flights, with a cancellation saved on the trip applied. Kept in one place, it can't drift from the trip."""
    from .trips import saved_word
    data = _shown((ledger.get('action', 'pa:trip-facts:' + trip_id) or {}).get('fields', {}))
    events = ((ledger.get('trip', trip_id) or {}).get('fields') or {}).get('events') if data.get('segments') else None
    if not isinstance(events, list):
        return data
    segments = []
    for segment in data['segments']:
        word = saved_word(events, segment)
        if word:
            later = bool(word['at'] and segment.get('observed_at')) and _time(segment['observed_at']) > _time(word['at'])
            # A flight that left, or news about it since, outranks the trip. "scheduled" is only the default.
            status = segment.get('status', 'scheduled')
            if word['cancelled'] and status != 'landed' and not (later and status not in {'scheduled', 'unknown'}):
                segment = {**segment, 'status': 'cancelled'}
            elif not word['cancelled'] and status == 'cancelled' and not later:
                segment = {**segment, 'status': 'scheduled'}
        segments.append(segment)
    return {**data, 'segments': segments}


def both(row):
    return row['scheduled_departure'] + '/' + row['scheduled_arrival']


def reports(segment, at=None):
    """Other times, or a cancellation at another time, that were reported for a flight that is on and that isn't over. Newest first. The owner hasn't decided about them yet."""
    newest = segment.get('reported')
    if not isinstance(newest, dict) or segment.get('status') in {'cancelled', 'departed', 'landed'}:
        return []
    found = [row for row in (newest, *newest.get('also', [])) if both(row) != both(segment)]
    return found if found and max(_time(row['scheduled_departure']) for row in (segment, *found)) > _time(at or now()) else []


def undecided(segment):
    """One text with all times, the same wherever a flight with an open report is shown."""
    if segment.get('not_settled'):  # A row of the cautious view.
        return segment['not_settled']
    open_ones = reports(segment)
    if not open_ones:
        return ''
    local = lambda row, key, end, form: _time(row[key]).astimezone(ZoneInfo(segment[end + '_timezone'])).strftime(form)
    def times(row):
        leaves, lands = local(row, 'scheduled_departure', 'origin', '%Y-%m-%d %H:%M'), local(row, 'scheduled_arrival', 'destination', '%Y-%m-%d %H:%M')
        return leaves + ', landing ' + (lands[11:] if lands[:10] == leaves[:10] else lands)

    says = lambda row: times(row) + (' is CANCELLED' if row['status'] == 'cancelled' else '')
    return (f"NOT SETTLED: {segment['carrier']} {segment['number']} from {segment['origin']} is saved for {times(segment)}, but a newer report ({open_ones[0]['source']}) says {says(open_ones[0])}"
            + ''.join(f"; another one says {says(row)}" for row in open_ones[1:]) + ". "
            "Tell the owner all of these before anything else about this flight, and count from the earliest departure still ahead until it is settled. Check the airline if you can, and say what it shows. "
            "Once the owner has decided, save the right times with trip_watch_plan action=record_facts, source user and status scheduled, or cancelled if it is off.")


def cautious(data, at=None):
    """The flights as plans, wakes and leave times count them until it is settled: from the earliest departure that was reported, to the latest landing. Too early does no harm at the start,
    but would make what comes after the flight look reachable.

    Once such a time has passed, the flight may still leave at the saved one, so that counts again. A leg reported to leave before the one that brings the owner there
    keeps its place: `disruption` tells that."""
    segments, early, moment = [], [], _time(at or now())
    rows = data.get('segments') or []
    for segment in rows:
        there = max((_time(leg['scheduled_departure']) for leg in rows if leg['destination'] == segment['origin'] and leg.get('status') != 'cancelled'
                     and dt.timedelta(0) < _time(segment['scheduled_departure']) - _time(leg['scheduled_departure']) <= dt.timedelta(hours=36)), default=moment)
        first = min((row for row in reports(segment, at) if row['status'] != 'cancelled' and _time(row['scheduled_departure']) > max(moment, there)
                     and _apart(row, segment, route=False) > dt.timedelta(minutes=5)),
                    key=lambda row: _time(row['scheduled_departure']), default=None)
        if first and _time(first['scheduled_departure']) < _time(segment.get('estimated_departure') or segment['scheduled_departure']):
            early.append(first['scheduled_departure'])
            segment = {**{k: v for k, v in segment.items() if k != 'estimated_departure'}, 'not_settled': undecided(segment),
                       'saved_departure': segment['scheduled_departure'], 'scheduled_departure': first['scheduled_departure'],
                       'scheduled_arrival': max(segment['scheduled_arrival'], first['scheduled_arrival'], key=_time)}
        lands = segment.get('estimated_arrival') or segment['scheduled_arrival']
        latest = max([lands, *(row['scheduled_arrival'] for row in reports(segment, at) if row['status'] != 'cancelled')], key=_time)
        if latest != lands:
            early.append(latest)
            segment = {**segment, 'not_settled': undecided(segment), 'estimated_arrival': latest}
        segments.append(segment)
    return {**data, 'segments': segments, 'digest': '+'.join([data['digest'], *early])} if early else data


def _on_by_word(ledger, trip_id, row):
    from .trips import saved_word
    word = saved_word(((ledger.get('trip', trip_id) or {}).get('fields') or {}).get('events') or [], row)
    return bool(word) and not word['cancelled']


def _shown(data):
    """The facts without what only record_facts needs."""
    return {**data, 'segments': [{k: v for k, v in segment.items() if k not in {'moved_from', 'timed_at', 'refuted'}} for segment in data['segments']]} if data.get('segments') else data


def _apart(one, other, route=True):
    """How far apart two rows of one flight number from one airport leave, or None if they aren't that."""
    if route and any(one[k] != other[k] for k in ('carrier', 'number', 'origin')):
        return None
    return abs(_time(one['scheduled_departure']) - _time(other['scheduled_departure']))


def _same_route(old, new):
    """The same number between nearly the same airports. A changed airport changes one end of the route. The next leg under the same number, or the way back, shares neither."""
    return (old['carrier'], old['number']) == (new['carrier'], new['number']) and (old['origin'] == new['origin'] or old['destination'] == new['destination'])


def _same_flight(saved, new):
    """The stored flight that `new` is a report about, or None. An airline can move a flight to another date, but the same number leaves about once a day."""
    leaves, found = _time(new['scheduled_departure']), []
    for old in saved:
        if not _same_route(old, new):
            continue
        left, zone = _time(old['scheduled_departure']), ZoneInfo(old['origin_timezone'])
        gap = abs(leaves - left)
        if gap < dt.timedelta(hours=18) or left.astimezone(zone).date() == leaves.astimezone(zone).date():
            found.append((gap * (2 if leaves < left else 1), old['segment_id'], old))  # Airlines rarely move a flight to earlier.
    return min(found, key=lambda item: item[:2])[2] if found else None


def _names_old_time(segment, seg):
    """Whether `seg` is about this flight, at a time it was moved away from."""
    at = _time(seg['scheduled_departure'])
    return _same_route(segment, seg) and _apart(segment, seg, route=False) >= NEAR and any(abs(_time(old) - at) < NEAR for old in segment.get('moved_from', []))


def record_facts(ledger, trip_id, segments, source, *, observed_at=None, expected_digest=None, owner_said=True):
    if source not in SOURCES or not isinstance(segments, list) or not 1 <= len(segments) <= 8:
        raise ValueError('invalid flight source or segments (1-8 required)')
    stamp, incoming, dated, word, unsaid = _time(observed_at or now()).isoformat(), [], set(), [], []
    was = {}  # The departure of each flight before this call.
    for raw in segments:
        if not isinstance(raw, dict) or set(raw) - set(SEG_SCHEMA['properties']) - {'reported'} or any(k not in raw for k in SCHEDULE):
            raise ValueError('invalid segment fields')
        seg = {k: v for k, v in raw.items() if k not in {'segment_id', 'source', 'observed_at', 'reported'}}  # A row copied from the stored facts may carry these.
        for k, spec in SEG_SCHEMA['properties'].items():
            if k in seg and (not isinstance(seg[k], str) or ('pattern' in spec and not re.fullmatch(spec['pattern'], seg[k]))):
                raise ValueError('invalid segment ' + k)
        for k in ('origin_timezone', 'destination_timezone'):
            ZoneInfo(seg[k])
        for k in ('scheduled_departure', 'scheduled_arrival', 'estimated_departure', 'estimated_arrival'):
            if k in seg:
                seg[k] = _time(seg[k]).isoformat()
        if _time(seg['scheduled_arrival']) < _time(seg['scheduled_departure']):
            raise ValueError('arrival precedes departure')
        seg['status'] = seg.get('status', 'scheduled')
        if seg['status'] not in STATUSES:
            raise ValueError('invalid flight status')
        seg.update(segment_id=seg['carrier'] + seg['number'] + ':' + _time(seg['scheduled_departure']).date().isoformat(),
                   source=source, observed_at=_time(raw.get('observed_at', stamp)).isoformat())
        incoming.append(clean(seg))
        if raw.get('reported') and source == 'user':  # A row copied from the stored facts: the owner's word is of now, not of then.
            incoming[-1]['observed_at'] = stamp
        if observed_at or 'observed_at' in raw:
            dated.add(seg['scheduled_departure'])
        if source == 'user' and owner_said and seg['status'] not in {'cancelled', 'unknown'}:
            (word if 'status' in raw else unsaid).append(incoming[-1])  # "scheduled" as the default isn't the owner's word that it is on.
    from .trip_watch import _mutate
    changed_fields, not_applied, touched = set(), [], False
    said_on = {row['segment_id'] for row in (ledger.get('action', 'pa:trip-facts:' + trip_id) or {}).get('fields', {}).get('segments') or []
               if row.get('status') == 'cancelled' and _on_by_word(ledger, trip_id, row)}
    # What the owner sees: with their word on the trip's entry applied.
    seen = {row['segment_id']: row['status'] for row in facts(ledger, trip_id).get('segments') or []}

    def refuse(old, seg, reason):
        entry = {'segment_id': old['segment_id'], 'reason': reason, 'kept_departure': old['scheduled_departure'], 'kept_source': old['source'],
                 'reported_departure': seg['scheduled_departure'], 'reported_arrival': seg['scheduled_arrival'],
                 'reported_status': seg['status'], 'reported_source': source}
        if entry not in not_applied:
            not_applied.append(entry)

    def keep(old, seg, reason):
        """Refuse the reported times, and keep them beside the saved ones until the owner decides."""
        at, known = _time(seg['scheduled_departure']), old.get('reported') or {}
        if both(seg) in old.get('refuted', []) and seg['scheduled_departure'] not in dated:
            refuse(old, seg, 'overruled')  # Nothing says that this is newer than their word.
            return {}
        if SOURCE_RANK[source] < SOURCE_RANK['inbox'] and any(_time(gone) == at for gone in old.get('moved_from', [])):
            refuse(old, seg, 'old_calendar')
            return {}
        if seg['status'] != 'cancelled' and _apart(old, seg, route=False) <= dt.timedelta(minutes=5) and abs(_time(old['scheduled_arrival']) - _time(seg['scheduled_arrival'])) < dt.timedelta(minutes=30):
            return {}  # Landing a little earlier or later needs no decision, and no word.
        refuse(old, seg, reason)
        if any(both(row) == both(seg) and row['status'] == seg['status'] for row in (known, *known.get('also', [])) if row):
            return {}  # Read again: known since then.
        fresh = {**{k: seg[k] for k in ('scheduled_departure', 'scheduled_arrival', 'estimated_departure', 'estimated_arrival', 'status', 'source', 'observed_at') if k in seg}, 'since': now()}
        # No open report pushes another one out: nobody can tell which mail is the newest. If there are too many, the earliest departures stay.
        others = [{k: v for k, v in row.items() if k != 'also'} for row in (known, *known.get('also', [])) if row and not (seg['status'] == 'cancelled' and both(row) == both(seg))]
        others = sorted(others, key=lambda row: _time(row['scheduled_departure']))[:3]
        return {'reported': {**fresh, **({'also': others} if others else {})}}

    def update(data):
        nonlocal touched
        if expected_digest is not None and data.get('digest') != expected_digest:
            raise ValueError('flight facts digest changed')
        saved = {s['segment_id']: s for s in data.get('segments', [])}
        before, told = dict(saved), {}
        exact = lambda seg: any(_apart(s, seg) == dt.timedelta(0) for s in data.get('segments', []))
        about = lambda seg: _same_flight(before.values(), seg)
        news = [seg for seg in incoming if not (known := about(seg)) or _time(seg['observed_at']) >= _time(known['observed_at'])]
        rows, gone = list(news), {}
        for off, on in ((off, on) for off in news for on in news if off['status'] == 'cancelled' != on['status']):
            # "12:00 is cancelled, you leave at 15:00" is a move, unless the two are about different saved flights.
            if _same_flight([off], on) and _apart(off, on, route=False) > dt.timedelta(0) and about(off) is about(on):
                rows = [row for row in rows if row is not off]
                gone.setdefault(id(on), []).append(off['scheduled_departure'])
        for seg in sorted(rows, key=lambda seg: not exact(seg)):  # A row that names a saved time is about that flight.
            late = next((s for s in saved.values() if _names_old_time(s, seg)), None) if seg['status'] == 'cancelled' and not exact(seg) else None
            if late:  # A cancellation of the time before the move. It may mean the move itself, so the flight stays on and the owner hears of it.
                if late['status'] != 'cancelled' and _time(seg['observed_at']) >= _time(late['observed_at']):
                    refuse(late, seg, 'old_time')
                continue
            dropped = gone.get(id(seg), [])
            # Two flights in one report are two flights: match each with what was saved before, unless a row is only repeated.
            old = next((saved[name] for name, row in told.items() if (gap := _apart(row, seg)) is not None and gap < NEAR), None) or about(seg)
            if old:
                before.pop(old['segment_id'], None)
                seg = {**seg, 'segment_id': old['segment_id']}  # Plans and notices know the flight by its first id.
            elif seg['segment_id'] in saved:  # Held by a flight that was moved away from this date.
                seg = {**seg, 'segment_id': next(name for n in range(2, 10) if (name := f"{seg['segment_id']}:{n}") not in saved)}
            told[seg['segment_id']] = seg
            if old:
                was[seg['segment_id']] = old['scheduled_departure']
            if old and _time(seg['observed_at']) < _time(old['observed_at']):
                continue
            if old and _apart(old, seg, route=False) >= NEAR and any(row['scheduled_departure'] == seg['scheduled_departure'] for row in unsaid):
                word.append(seg)  # A new time from the owner says that the flight is on.
            merged = {**(old or {}), **seg}
            if old and 'timed_at' not in old:  # Saved by an older version.
                merged['timed_at'] = old['observed_at']
            # The booking mail, read again, looks like news. Only the owner brings a flight back that is off at this very time.
            again = bool(old) and source != 'user' and old['status'] == 'cancelled' and seg['status'] in {'scheduled', 'unknown'} and (
                exact(seg) or any(_time(at) == _time(seg['scheduled_departure']) for at in old.get('moved_from', [])))
            away = bool(old) and _apart(old, seg, route=False) >= NEAR
            moved = bool(old) and any(abs(_time(seg[k]) - _time(old[k])) >= NEAR for k in ('scheduled_departure', 'scheduled_arrival'))
            if old and SOURCE_RANK[old['source']] > SOURCE_RANK[source]:
                merged.update({k: old[k] for k in SCHEDULE})
                merged['source'] = old['source']
                if any(abs(_time(seg[k]) - _time(old[k])) > dt.timedelta(minutes=5) for k in ('scheduled_departure', 'scheduled_arrival')):
                    merged.update(keep(old, seg, 'stronger_source'))
                    for k in ('estimated_departure', 'estimated_arrival') if _apart(old, seg, route=False) > dt.timedelta(minutes=5) else ():  # The estimate belongs to the time that was refused.
                        if k in seg:
                            merged.pop(k)
                            merged.update({k: old[k]} if k in old else {})
                    if away and 'cancelled' in (old['status'], seg['status']):  # News about another time neither cancels this one nor brings it back.
                        merged['status'] = old['status']
                if old['status'] == 'cancelled' and seg['status'] in {'scheduled', 'unknown'}:  # The booking mail, read again, doesn't bring a cancelled flight back.
                    merged.update(status='cancelled', observed_at=old['observed_at'])
                    refuse(old, seg, 'stronger_source')
            elif again:
                merged = {**old, 'timed_at': merged['timed_at']}  # Not newer than before: the owner may have said since that it is on.
                if seen.get(old['segment_id']) == 'cancelled':
                    refuse(old, seg, 'still_cancelled')
            elif old and source == 'inbox' and seg['status'] != 'cancelled' and _apart(old, seg, route=False) > dt.timedelta(minutes=5) and any(_time(at) == _time(seg['scheduled_departure']) for at in old.get('moved_from', [])):
                # The old booking mail read again, or a move back: PA can't know, so it neither follows nor forgets it.
                merged = {**old, 'timed_at': merged['timed_at'], **keep(old, seg, 'earlier_time')}
            else:
                asked = merged.get('reported') if old else None
                word_given = source == 'user' and owner_said
                # The owner decides, or a report that PA follows: a real move, or the very time that was reported.
                if old and (word_given or asked and (_apart(old, seg, route=False) >= NEAR or any(_apart(row, seg, route=False) <= dt.timedelta(minutes=5) < _apart(row, old, route=False) for row in (asked, *asked.get('also', []))))):
                    merged.pop('reported', None)
                    if word_given:
                        over = [*merged.get('refuted', []), *(both(row) for row in ((asked, *asked.get('also', [])) if asked else ())), both(old)]
                        merged['refuted'] = [times for times in dict.fromkeys(over) if times != both(seg)][-5:]
                    if asked and any(_time(row['scheduled_departure']) < _time(old['scheduled_departure']) for row in (asked, *asked.get('also', []))):
                        merged['timed_at'] = now()  # A reminder may have been set for the other time meanwhile.
                before_move = [*merged.get('moved_from', []), *dropped, *([old['scheduled_departure']] if old else [])]
                merged['moved_from'] = [at for at in dict.fromkeys(before_move) if at != seg['scheduled_departure']][-5:]
                if not old or _apart(old, seg, route=False) != dt.timedelta(0):
                    merged['timed_at'] = now()  # Since when PA knows this departure: a reminder saved before that may have the old time.
                for k in ('estimated_departure', 'estimated_arrival') if moved else ():  # An estimate belongs to the schedule it was made for.
                    if k not in seg:
                        merged.pop(k, None)
            if old and old['status'] != 'cancelled' == seen.get(old['segment_id']) and merged['status'] in {'scheduled', 'unknown'} and source == 'inbox' \
                    and _apart(old, seg, route=False) < NEAR:  # Only the trip has it as cancelled.
                refuse(old, seg, 'still_cancelled')
            touched |= bool(old) and (any(merged.get(k) != old.get(k) for k in SCHEDULE) or merged.get('status') != old.get('status') and 'cancelled' in (merged.get('status'), old.get('status')))
            changed_fields.update(k for k in (*SCHEDULE, *OPTIONAL, 'status') if merged.get(k) != (old or {}).get(k))
            saved[seg['segment_id']] = merged
        if len(saved) > 8:
            raise ValueError('at most 8 flight segments')
        ordered = sorted(saved.values(), key=lambda s: s['scheduled_departure'])
        material = [{k: v for k, v in s.items() if k not in {'observed_at', 'source', 'moved_from', 'timed_at', 'reported', 'refuted'}} for s in ordered]
        digest = hashlib.sha256(json.dumps(clean(material), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        changed = digest != data.get('digest')
        data.update(schema=1, segments=ordered, digest=digest, revision=data.get('revision', 0) + int(changed),
                    history=(data.get('history', []) + [{'digest': digest, 'source': source, 'observed_at': stamp}])[-20:])
    data = _mutate(ledger, 'pa:trip-facts:' + trip_id, update)
    from .trips import flight_is_on
    on_again = flight_is_on(ledger, trip_id, [row for row in data['segments'] if any(_same_flight([row], said) for said in word)], was, {name for name, status in seen.items() if status == 'cancelled'}) if word else {}
    result = {'trip_id': trip_id, 'digest': data['digest'], 'revision': data['revision'],
              'changed': bool(changed_fields), 'material': sorted(changed_fields), 'segments': facts(ledger, trip_id)['segments']}
    if touched:
        result['calendar'] = CALENDAR
    if on_again:
        result.update(on_again)
    for seg in unsaid:
        row = _same_flight(result['segments'], seg)
        if row and row['status'] == 'cancelled' and not on_again:  # The trip still has it as cancelled.
            refuse(row, seg, 'no_status')
    if not_applied:
        reasons = {entry['reason'] for entry in not_applied}
        result.update(not_applied=not_applied, tell_owner=' '.join(filter(None, [result.get('tell_owner'), *(text for reason, text in (
            ('stronger_source', 'The saved flight keeps its scheduled time and stays cancelled if it was, because it came from a stronger source than this report. Tell the owner '
                                'both times and the reported status now. The reported time stays beside the saved one until they decide: then record the right time with source user.'),
            ('overruled', 'The owner has already decided against these times, so nothing changed. If this is the same message read again, say nothing about it. If it was sent after their decision, tell them '
                          'both times, and record it again in segments with observed_at, the time it was sent.'),
            ('old_calendar', 'The calendar still shows the time from before the flight was moved, so nothing changed here. Say that once to the owner. Change that entry only with their yes, and leave one with guests, or on a shared or work calendar, alone.'),
            ('no_status', 'Nothing says that this cancelled flight is on again. If the owner said so, record it again with source user and status scheduled.'),
            ('earlier_time', 'This mail names the time before the flight was moved: the old booking read again, or the airline has moved it back. The saved time stays for now, with the reported one '
                             'beside it. Tell the owner both times, check the airline if you can, and record the right time with source user once they have decided.'),
            ('still_cancelled', 'This flight is saved as cancelled, and the report may only be the old booking read again, so it stays cancelled. Tell the owner. If they say '
                                'that it is on again, record it with source user and status scheduled; that puts its entry in the trip on again too.'),
            ('old_time', 'This cancellation names the time before the flight was moved, so the flight stays on at kept_departure. Tell the owner what was reported. '
                         'If it is cancelled altogether, record that with its current time.')) if reason in reasons)])))
    now_seen = {row['segment_id']: row for row in result['segments']}
    off_again = [name for name, row in now_seen.items() if row['status'] == 'cancelled' and seen.get(name, 'cancelled') != 'cancelled' and name in said_on]
    if off_again and source != 'user':
        result['tell_owner'] = ' '.join(filter(None, [result.get('tell_owner'), 'The owner had said that this flight is on, and this report says that it is cancelled. It may be the old '
                                                      'mail read again: tell them and ask. Until they answer, set no alarm, but leave its reminders and wakes as they are.']))
    from .booking_follow_through import STILL_OFF, back_on
    if off := back_on(ledger, trip_id, seen):
        result.update(still_off=off, tell_owner=' '.join(filter(None, [result.get('tell_owner'), STILL_OFF])))
    return result
