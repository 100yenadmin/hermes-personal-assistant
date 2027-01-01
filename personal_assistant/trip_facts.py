"""Validated local flight observations; no provider or calendar dependencies."""
import datetime as dt
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from .privacy import clean
from .state import now
from .trip_math import all_undecided, both, cautious, maybe_one, reports, undecided  # Kept there, because the observer may read nothing else.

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
    raw = (ledger.get('action', 'pa:trip-facts:' + trip_id) or {}).get('fields', {})
    data, apart = _shown(raw), {row.get('segment_id') for row in raw.get('segments') or [] if row.get('separate')}
    events = ((ledger.get('trip', trip_id) or {}).get('fields') or {}).get('events') if data.get('segments') else None
    if not isinstance(events, list):
        return {**data, 'segments': _twice(data['segments'], raw['segments'], apart, ())} if data.get('segments') else data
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
    return {**data, 'segments': _twice(segments, raw['segments'], apart, events)}


def _sound(row):
    """Whether a stored row can be compared at all. Odd ones are kept as they are."""
    try:
        return all(isinstance(row[k], str) for k in ('segment_id', 'carrier', 'number', 'origin', 'destination')) and all(
            _time(row[k]) and ZoneInfo(row[zone]) for k, zone in (('scheduled_departure', 'origin_timezone'), ('scheduled_arrival', 'destination_timezone')))
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return False


def _twice(segments, raw, apart, events):
    """Mark two flights that can hardly both be right: one number and route on different days within a week, both ahead, and nothing in between that brings the owner back.
    The airline may have moved the flight by a day or more. Only the owner knows; `apart` holds those they said they take both of.
    Two flights that each have their own booking are two."""
    from .trips import was_stored_flight
    everything, sound = segments, [(row, stored) for row, stored in zip(segments, raw) if _sound(row)]
    segments, raw = [row for row, _ in sound], [stored for _, stored in sound]
    booked = {row['segment_id']: {event['booking_action_id'] for event in events if isinstance(event, dict) and event.get('booking_action_id') and was_stored_flight(event, row, stored)} for row, stored in zip(segments, raw)}
    leaves = lambda row: _time(row['scheduled_departure'])

    def latest(row):
        """The latest time at which it may still leave: a report that the owner hasn't answered counts, too."""
        try:
            return max(leaves(row), *(_time(told['scheduled_departure']) for told in reports(row) if told['status'] != 'cancelled'))
        except (AttributeError, KeyError, TypeError, ValueError):
            return leaves(row)  # An odd report proves nothing.

    ahead = sorted((row for row in segments if row.get('status') not in {'cancelled', 'departed', 'landed'} and latest(row) > dt.datetime.now(dt.timezone.utc)), key=leaves)
    pairs = {}

    def one_flight(one, other):
        own = booked[one['segment_id']], booked[other['segment_id']]
        return not {one['segment_id'], other['segment_id']} <= apart and not (all(own) and own[0].isdisjoint(own[1])) and maybe_one(one, other, segments)

    for n, one in enumerate(ahead):  # Each with the next one of its kind, so that three of them don't raise three questions.
        other = next((row for row in ahead[n + 1:] if all(one[k] == row[k] for k in ('carrier', 'number', 'origin', 'destination'))), None)
        if other and one_flight(one, other):
            pairs.setdefault(one['segment_id'], other), pairs.setdefault(other['segment_id'], one)
    # A cancelled one that is on for another day: the day the owner doesn't take. The earliest of them counts, as above.
    taken = {row['segment_id']: next((other['segment_id'] for other in ahead if one_flight(row, other)), None) for row in segments if row.get('status') == 'cancelled'}
    known = {row['segment_id']: row.get('timed_at') or row.get('observed_at') or '1970-01-01T00:00:00+00:00' for row in raw}
    return [{**row, 'twice': {**{k: pairs[row['segment_id']][k] for k in ('scheduled_departure', 'scheduled_arrival')}, 'since': known[pairs[row['segment_id']]['segment_id']]}} if row in segments and row['segment_id'] in pairs else {**row, 'other_day': taken[row['segment_id']]} if row in segments and taken.get(row['segment_id']) else row
            for row in everything]


def _on_by_word(ledger, trip_id, row):
    from .trips import saved_word
    word = saved_word(((ledger.get('trip', trip_id) or {}).get('fields') or {}).get('events') or [], row)
    return bool(word) and not word['cancelled']


def _shown(data):
    """The facts without what only record_facts needs."""
    return {**data, 'segments': [{k: v for k, v in segment.items() if k not in {'moved_from', 'timed_at', 'refuted', 'separate'}} for segment in data['segments']]} if data.get('segments') else data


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


def _questions(ledger, trip_id):
    """Questions to the owner about this trip that the assistant filed itself and that are still open."""
    from .context import _cancelled, _confirmed
    rows = [(row, row.get('fields') or {}) for row in ledger.list('action') if row.get('action_type') == 'commitment' and row.get('trip_id') == trip_id and row.get('status') not in ('cancelled', 'dismissed')]
    return [{'action_id': row['action_id'], 'title': str(row.get('title') or fields.get('title') or '')[:120]} for row, fields in rows
            if fields.get('loop_kind') == 'ask_owner' and not _confirmed(fields) and not _cancelled(fields)][-5:]


def record_facts(ledger, trip_id, segments, source, *, observed_at=None, expected_digest=None, owner_said=True, takes_both=False):
    if source not in SOURCES or not isinstance(segments, list) or not 1 <= len(segments) <= 8:
        raise ValueError('invalid flight source or segments (1-8 required)')
    if takes_both not in (True, False) or takes_both and not (source == 'user' and owner_said):
        raise ValueError('takes_both is the owner\'s word: send it as true, with source user')
    stamp, incoming, dated, word, unsaid = _time(observed_at or now()).isoformat(), [], set(), [], []
    was, heard, decided = {}, {}, set()  # The departure of each flight before this call; when the owner said that it is on, if that was followed; flights whose open report the owner settled.
    for raw in segments:
        if not isinstance(raw, dict) or set(raw) - set(SEG_SCHEMA['properties']) - {'reported', 'twice', 'other_day'} or any(k not in raw for k in SCHEDULE):
            raise ValueError('invalid segment fields')
        seg = {k: v for k, v in raw.items() if k not in {'segment_id', 'source', 'observed_at', 'reported', 'twice', 'other_day'}}  # A row copied from the stored facts may carry these.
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
    both_taken = set()
    if takes_both:  # It answers which day, for the flights that are named or, with one of them, for its pair. A time or a cancellation that is still open stays open.
        shown = [row for row in facts(ledger, trip_id).get('segments') or [] if _sound(row)]
        named = {id(seg): row for seg in incoming for row in shown if row['status'] != 'cancelled' and any(_apart({**row, 'scheduled_departure': known['scheduled_departure']}, seg) == dt.timedelta(0) for known in (*reports(row), row))}
        both_taken = {row['segment_id'] for row in named.values()}
        alike = [row for row in shown if row['status'] not in {'cancelled', 'departed', 'landed'} and any(_apart(row, one) is not None for one in named.values())]
        if len(both_taken) == 1 and len(alike) > 2:
            raise ValueError('more than two days are saved for this flight: send both flights that the owner takes in one call with takes_both')
        if len(both_taken) == 1:
            both_taken |= {row['segment_id'] for row in shown for one in named.values() if one.get('twice') and _apart(row, one) is not None and row['scheduled_departure'] == one['twice']['scheduled_departure']}
        incoming = [seg for seg in incoming if id(seg) not in named]
    said_on = {row['segment_id'] for row in (ledger.get('action', 'pa:trip-facts:' + trip_id) or {}).get('fields', {}).get('segments') or []
               if row.get('status') == 'cancelled' and _on_by_word(ledger, trip_id, row)}
    # What the owner sees: with their word on the trip's entry applied.
    earlier = facts(ledger, trip_id).get('segments') or []
    seen, asked_before = {row['segment_id']: row['status'] for row in earlier}, set(all_undecided(earlier))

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
            theirs = [said for said in word if (said['carrier'], said['number'], said['scheduled_departure']) == (seg['carrier'], seg['number'], seg['scheduled_departure'])]
            if old and _time(seg['observed_at']) < _time(old['observed_at']):
                continue
            if old and _apart(old, seg, route=False) >= NEAR and any(row['scheduled_departure'] == seg['scheduled_departure'] for row in unsaid):
                theirs = [seg]  # A new time from the owner says that the flight is on.
            if theirs:
                heard[seg['segment_id']] = max((said['observed_at'] for said in theirs), key=_time)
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
                if old and (word_given or asked and (_apart(old, seg, route=False) >= NEAR or any(_apart(row, seg, route=False) <= dt.timedelta(minutes=5) < _apart(row, old, route=False) or both(row) == both(seg) != both(old) for row in (asked, *asked.get('also', []))))):
                    merged.pop('reported', None)
                    if not word_given and _apart(old, seg, route=False) <= dt.timedelta(minutes=5):  # Only a landing was taken over: a report of another departure stays open.
                        rest = [{k: v for k, v in row.items() if k != 'also'} for row in (asked, *asked.get('also', [])) if both(row) != both(seg)]
                        merged.update({'reported': {**rest[0], **({'also': rest[1:]} if rest[1:] else {})}} if rest else {})
                    if word_given:
                        decided.update([seg['segment_id']] if asked else [])
                        over = [*merged.get('refuted', []), *(both(row) for row in ((asked, *asked.get('also', [])) if asked else ())), both(old)]
                        merged['refuted'] = [times for times in dict.fromkeys(over) if times != both(seg)][-5:]
                    if asked and any(_time(row['scheduled_departure']) < _time(old['scheduled_departure']) for row in (asked, *asked.get('also', []))):
                        merged['timed_at'] = now()  # A reminder may have been set for the other time meanwhile.
                before_move = [*merged.get('moved_from', []), *dropped, *([old['scheduled_departure']] if old else [])]
                merged['moved_from'] = [at for at in dict.fromkeys(before_move) if at != seg['scheduled_departure']][-5:]
                # The owner's word for the time that is stored is news, too: a booking read back before it isn't ahead any more.
                if not old or _apart(old, seg, route=False) != dt.timedelta(0) or word_given:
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
        for name in both_taken:  # Only the owner can say so; a status that is sent along doesn't.
            if name in saved and saved[name]['status'] != 'cancelled':
                saved[name] = {**saved[name], 'separate': True}
        if len(saved) > 8:
            raise ValueError('at most 8 flight segments')
        ordered = sorted(saved.values(), key=lambda s: s['scheduled_departure'])
        material = [{k: v for k, v in s.items() if k not in {'observed_at', 'source', 'moved_from', 'timed_at', 'reported', 'refuted', 'separate'}} for s in ordered]
        digest = hashlib.sha256(json.dumps(clean(material), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        changed = digest != data.get('digest')
        data.update(schema=1, segments=ordered, digest=digest, revision=data.get('revision', 0) + int(changed),
                    history=(data.get('history', []) + [{'digest': digest, 'source': source, 'observed_at': stamp}])[-20:])
    data = _mutate(ledger, 'pa:trip-facts:' + trip_id, update)
    from .trips import flight_is_on
    on_again = flight_is_on(ledger, trip_id, [{**row, 'observed_at': heard[row['segment_id']]} for row in data['segments'] if row['segment_id'] in heard], was, {name for name, status in seen.items() if status == 'cancelled'}) if heard else {}
    result = {'trip_id': trip_id, 'digest': data['digest'], 'revision': data['revision'],
              'changed': bool(changed_fields), 'material': sorted(changed_fields), 'segments': facts(ledger, trip_id)['segments']}
    if touched:
        result['calendar'] = CALENDAR
    if twice := [text for text in all_undecided(row for row in result['segments'] if row.get('twice')) if 'is saved twice' in text and text not in asked_before]:
        result['tell_owner'] = ' '.join(twice)
    if decided and (questions := _questions(ledger, trip_id)):
        result.update(open_questions=questions, close_questions="The owner has just decided this flight's time. Close each of open_questions that this answers, so that nobody asks them again: "
                      'action_upsert with its action_id and fields.confirmation {by, at, evidence}. A desk row closes with pa_desk instead: deliver with the owner\'s words as proof {quote, at} '
                      'if its proof_kind is owner_confirmed, otherwise park with a reason and state dropped. Leave the others open.')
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
