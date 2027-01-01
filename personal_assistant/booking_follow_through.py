"""Bookkeeping sourced only from a confirmed provider readback."""
import datetime as dt
import json
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .privacy import clean
from .expenses import SCHEMA as EXPENSE_SCHEMA, from_readback, save as save_expense


FOLLOW_THROUGH_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "anyOf": [{"required": [key]} for key in ("item", "loop", "expense", "replaces")],
    "properties": {
        "replaces": {"type": "string", "minLength": 1},
        "expense": EXPENSE_SCHEMA,
        "trip_id": {"type": "string", "minLength": 1},
        "item": {
            "type": "object", "additionalProperties": False,
            "required": ["kind", "title", "start", "timezone"],
            "properties": {
                "kind": {"type": "string", "enum": ["hotel", "restaurant", "flight", "transfer", "activity", "other", "appointment", "delivery", "errand"]},
                **{key: {"type": "string", "minLength": 1} for key in ("title", "start", "end", "timezone")},
                "location": {"type": "string"}, "reference": {"type": "string"},
            },
        },
        "loop": {
            "type": "object", "additionalProperties": False, "required": ["counterparty", "next_step"],
            "properties": {key: {"type": "string", "minLength": 1} for key in
                           ("counterparty", "next_step", "title", "snoozed_until")},
        },
        "reminders": {
            "type": "array", "maxItems": 3,
            "items": {"type": "object", "additionalProperties": False,
                      "required": ["label", "due_at"],
                      "properties": {key: {"type": "string", "minLength": 1} for key in ("label", "due_at")}},
        },
    },
}


def _object(value, allowed, required, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    for key in value:
        if key not in allowed:
            raise ValueError(f"{field}.{key} is unknown")
    for key in required:
        if key not in value:
            raise ValueError(f"{field}.{key} is required")


def _text(value, field, *, required=True):
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"{field} must be a {'nonempty ' if required else ''}string")


def _time(value, field):
    _text(value, field)
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be an ISO 8601 time with offset") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must carry an offset")
    return parsed


def validate(ledger, current, value, verified_at=None):
    """Refuse the whole readback before any result or follow-through write."""
    from .state import now
    _object(value, {"trip_id", "item", "reminders", "loop", "expense", "replaces"}, set(), "follow_through")
    if not {"item", "loop", "expense", "replaces"}.intersection(value):
        raise ValueError("follow_through requires item or loop or expense or replaces")
    item = value.get("item")
    if "item" in value:
        schema = FOLLOW_THROUGH_SCHEMA["properties"]["item"]
        _object(item, schema["properties"], schema["required"], "item")
        for key in item:
            _text(item[key], f"item.{key}", required=key not in {"location", "reference"})
        if item["kind"] not in schema["properties"]["kind"]["enum"]:
            raise ValueError("item.kind is invalid")
        try:
            ZoneInfo(item["timezone"])
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("item.timezone must be a valid IANA zone") from None
        start = _time(item["start"], "item.start")
        if "end" in item and _time(item["end"], "item.end") <= start:
            raise ValueError("item.end must be later than item.start")
    if item is None and "reminders" in value:
        raise ValueError("reminders require item.start")
    loop = value.get("loop")
    if "loop" in value:
        row_id = str((current or {}).get("action_id") or "")
        if ":nudge:" in row_id or ((current or {}).get("fields") or {}).get("loop_kind"):
            # A second ladder for the same counterparty would chase them twice.
            raise ValueError("a nudge or a step on an existing loop records a chase on that loop, not a new loop")
        schema = FOLLOW_THROUGH_SCHEMA["properties"]["loop"]
        _object(loop, schema["properties"], schema["required"], "loop")
        for key in loop:
            _text(loop[key], f"loop.{key}")
        if "snoozed_until" in loop:
            snooze = _time(loop["snoozed_until"], "loop.snoozed_until")
            if not dt.timedelta(0) < snooze - dt.datetime.fromisoformat(now()) <= dt.timedelta(days=30):
                raise ValueError("loop.snoozed_until must be later than now and within 30 days")
    reminders = value.get("reminders", [])
    if not isinstance(reminders, list) or len(reminders) > 3:
        raise ValueError("reminders must contain 0 to 3 reminders")
    for n, reminder in enumerate(reminders, 1):
        field = f"reminders[{n}]"
        _object(reminder, {"label", "due_at"}, {"label", "due_at"}, field)
        _text(reminder["label"], f"{field}.label")
        due = _time(reminder["due_at"], f"{field}.due_at")
        if not dt.timedelta(0) < start - due <= dt.timedelta(days=30):
            raise ValueError(f"{field}.due_at must be before item.start and within 30 days")
    row_trip = (current or {}).get("trip_id")
    recorded = ((current or {}).get("fields") or {}).get("booking_trip_id")
    supplied = value.get("trip_id")
    if "trip_id" in value:
        _text(supplied, "follow_through.trip_id")
        if row_trip and supplied != row_trip:
            raise ValueError("follow_through.trip_id differs from action.trip_id")
        if recorded and supplied != recorded:
            raise ValueError("follow_through.trip_id differs from the trip this booking was recorded on")
        if not ledger.get("trip", supplied):
            raise ValueError("follow_through.trip_id must name an existing trip")
    trip_id = row_trip or supplied or recorded
    if trip_id and not ledger.get("trip", trip_id):
        raise ValueError("action.trip_id must name an existing trip")
    if ((current or {}).get("fields") or {}).get("replaced_by") and {"item", "reminders"}.intersection(value):
        # A replaced booking stays off the trip; re-recording its old readback must not bring it back.
        raise ValueError("this booking was replaced; record the replacement action instead")
    replaces = value.get("replaces")
    if "replaces" in value:
        _text(replaces, "follow_through.replaces")
        if replaces == (current or {}).get("action_id"):
            raise ValueError("follow_through.replaces must name a different action")
        old = ledger.get("action", replaces)
        trips = [t for t in ledger.list("trip") if any(
            e.get("booking_action_id") == replaces for e in t["fields"].get("events", []))]
        # An event-only booking's link is its recorded booking evidence after removal.
        replay = old and current and old["fields"].get("replaced_by") == current["action_id"]
        if not old or not (old["fields"].get("booked_item") or trips or replay):
            raise ValueError("follow_through.replaces must name an existing recorded booking")
        if old["fields"].get("replaced_by") not in {None, (current or {}).get("action_id")}:
            raise ValueError("follow_through.replaces is already replaced by another action")
        old_trip = old["fields"].get("booking_trip_id") or old.get("trip_id")
        if trip_id and (old_trip and old_trip != trip_id or any(t["trip_id"] != trip_id for t in trips)):
            raise ValueError("follow_through.replaces belongs to a different trip")
    expense = None
    if "expense" in value:
        expense = from_readback(value["expense"], item, (current or {}).get("action_id"), verified_at or now(), trip_id)
    return clean(item), clean(reminders), trip_id, clean(loop), expense, replaces


_HANDLED = {"completed", "confirmed", "dismissed"}
ARM = ("pass each entry of wakes to pulse. A reminder is set only when the answer says "
       "armed: true; pass on any delay it mentions, and with owner_asked_ignored say that it may be skipped. If pulse is missing or refuses, say that the reminder is not set.")


OLD_EVENT = ("If the old booking is on the owner's calendar, name that event and ask before you change or remove it, unless they already asked for or said yes to that "
             "same calendar change, for a move with this new time; a yes to only the move or the cancellation isn't one. After a move, change that event with their yes and add no second one. "
             "Leave an event with guests, or one on a shared or work calendar, alone and say that it is still there.")


def reminder_wake(reminder_id, due_at):
    """The pulse call that rings a booking reminder, or None if its time has passed."""
    due = dt.datetime.fromisoformat(due_at.replace("Z", "+00:00"))
    if due.utcoffset() is None:
        raise ValueError("a booking reminder's due_at needs an offset")
    if due <= dt.datetime.now(dt.timezone.utc):
        return None
    return {
        "action": "create", "title": f"Booking reminder {reminder_id}", "reason": "Booking reminder",
        # A moved or cancelled reminder keeps its old wake, so the wake checks the stored row first.
        "note": (f'Read pa(operation="context", data={{"kind":"action","action_id":"{reminder_id}"}}). If its '
                 f'status is pending and its due_at is {due_at}, tell the owner, say so if it is over 15 minutes late, '
                 "set the status to dismissed with action_upsert, and do what a next_step in its answer says. Otherwise change nothing and stay silent."),
        # The owner asked for this booking. Without this, pulse refuses dates over 14 days ahead and may drop the wake.
        "trigger": {"kind": "at", "at": due_at}, "owner_asked": True}


BOOKING_OFF = ("The booking for this reminder is off, so set no alarm. Set the reminder to cancelled with action_upsert (and fields auto_off false if the owner wants it off even if the booking comes back), and cancel its wake if pulse list "
               "shows one. If it is ringing now, tell the owner nothing but that. If the owner says that the booking is still on, correct that first: a stored flight "
               "with trip_watch_plan action=record_facts, source user and status scheduled, an entry of the trip with action=mark_entry.")


def _apart(event, flight, raw):
    """How far this trip entry is from a stored flight or one of its earlier times, or None if it is about something else."""
    from .trips import _codes, _start, is_flight, names_flight
    start, zone = _start(event), ZoneInfo(flight["origin_timezone"])
    leaves = _instant(flight["scheduled_departure"])
    apart = min(abs(at - start) for at in (leaves, *map(_instant, raw.get("moved_from") or [])))
    # A number names the flight on its day; without one, only the time does. Another day's flight with this number is another flight.
    if apart <= dt.timedelta(minutes=15) and (names_flight(event, flight) or is_flight(event) and not _codes(event)) or (
            names_flight(event, flight) and leaves.astimezone(zone).date() == start.astimezone(zone).date()):
        return apart


def _other(ledger, identity):
    """Whether a booking is something else than a flight: "Car for ZZ 143" isn't the flight."""
    booked = (ledger.get("action", identity) or {}).get("fields", {}).get("booked_item")
    return isinstance(booked, dict) and booked.get("kind", "flight") != "flight"


TOO_LATE = "This reminder rings at"
ALREADY_RUNG = "This reminder has already rung for"
NO_USE = "The alarm of this reminder rings too late for every departure that is left"


def _booked_flight(ledger, identity, trip_id):
    """The stored flight of a booking, and the one the owner takes: the same, or another day's if it was moved. None without one, and None for the second if it is off."""
    from .trip_facts import facts
    for trip in filter(None, [ledger.get("trip", trip_id)] if trip_id else ledger.list("trip")):
        stored = (ledger.get("action", "pa:trip-facts:" + trip["trip_id"]) or {}).get("fields", {}).get("segments") or []
        for event in trip["fields"].get("events") or []:
            try:
                if event.get("booking_action_id") != identity:
                    continue
                flights = facts(ledger, trip["trip_id"]).get("segments", [])
                near = [(apart, flight["segment_id"], flight) for flight, raw in zip(flights, stored) if (apart := _apart(event, flight, raw)) is not None]
                if near:
                    own = min(near, key=lambda item: item[:2])[2]
                    taken = own if own.get("status") != "cancelled" else next((flight for flight in flights if flight["segment_id"] == own.get("other_day")), None)
                    return own, taken, flights, stored, _foreign(flights, stored, trip["fields"].get("events") or [], identity)
            except (AttributeError, KeyError, TypeError, ValueError):
                continue  # An odd row proves nothing.
    return None


def _linked(taken, flights, foreign=()):
    """A flight and every other day that is still open for it, in both directions: three open days hang together one by one. `foreign` are flights with a booking of their own."""
    pair = lambda one, other: bool(one.get("twice")) and other["scheduled_departure"] == one["twice"]["scheduled_departure"] and all(other[key] == one[key] for key in ("carrier", "number", "origin"))
    found = [taken]
    for flight in found:
        found += [other for other in flights if other not in found and other["segment_id"] not in foreign and (pair(flight, other) or pair(other, flight))]
    return found


def _open_text(group):
    """What isn't settled about these flights, each question once. A question that also asks about a flight outside the group isn't one of theirs."""
    from .trip_facts import all_undecided
    days = {flight["scheduled_departure"] for flight in group}
    return " ".join(all_undecided({key: value for key, value in flight.items() if key != "twice" or value["scheduled_departure"] in days} for flight in group))


def _foreign(flights, stored, events, identity):
    """The flights that belong to another booking."""
    from .trips import was_stored_flight
    return {flight["segment_id"] for flight, raw in zip(flights, stored) if any(
        isinstance(event, dict) and event.get("booking_action_id") not in {None, identity} and was_stored_flight(event, flight, raw) for event in events)}


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _possible(found, reminder, days):
    """Every departure that these days may still have, by what is saved and reported."""
    from .trip_facts import reports
    own, taken, flights, stored, _ = found
    raw = next(raw for flight, raw in zip(flights, stored) if flight is taken)
    # A booking that was read back after PA last heard of the flight is the newer word on it, unless the flight has moved away from that very time.
    said = _said(reminder["fields"])
    ahead_of_facts = bool(said) and own is taken and len(days) == 1 and _instant(said["start"]) not in map(_instant, raw.get("moved_from") or []) and _instant(raw.get("timed_at") or raw["observed_at"]) <= _instant(said["at"])
    times = [_instant(said["start"])] if ahead_of_facts else [_instant(flight["scheduled_departure"]) for flight in days]
    return times + [_instant(row["scheduled_departure"]) for flight in days for row in reports(flight)
                    if row["status"] != "cancelled" and not (ahead_of_facts and _instant(row.get("since") or row["observed_at"]) <= _instant(said["at"]))]


def _rang(fields):
    """The departures that this reminder has rung for."""
    return {_instant(at) for at in fields.get("rang_for") or []} if isinstance(fields.get("rang_for"), list) else set()


def _told(fields):
    """The departures whose alarm would have been due already, so that PA only asked for the owner to be told. Whether that reached the owner isn't known, so it is no ring."""
    return {_instant(at) for at in fields["told_for"]} if isinstance(fields.get("told_for"), list) else set()


def _close(at, others):
    """Whether one of these departures is the same one, give or take a small correction."""
    return any(isinstance(other, dt.datetime) and abs(at - other) <= dt.timedelta(minutes=15) for other in others)


def _done(fields):
    """The departures that need no time for an alarm any more."""
    return _rang(fields) | _told(fields)


def _open_days(found, reminder):
    """The flight and the other days that may still be the owner's. Once a reminder has rung, also after the first of them has passed: until the owner answers, the other one may be theirs."""
    from .trip_math import maybe_one
    _, taken, flights, stored, foreign = found
    days = _linked(taken, flights, foreign)
    if _done(reminder["fields"]):
        apart = {raw["segment_id"] for raw in stored if raw.get("separate")}
        days += [flight for flight in flights if flight not in days and flight.get("status") not in {"cancelled", "departed", "landed"} and flight["segment_id"] not in foreign
                 and not {flight["segment_id"], taken["segment_id"]} <= apart and maybe_one(taken, flight, flights)]
    return days


def _counts(found, reminder):
    """(The departure that counts for a reminder, what isn't settled about it): the earliest one still ahead that it hasn't rung for, as long as a time or a day is open. None if it has rung for all of them."""
    days = _open_days(found, reminder)
    possible, meant = _possible(found, reminder, days), {_instant(at) for at in reminder["fields"].get("for_departure") or []}
    # "Again in 15 minutes" is for the departure it has just rung for, as long as that one is still possible.
    covered = lambda at: any(dt.timedelta(0) <= at - rang <= dt.timedelta(minutes=15) for rang in _done(reminder["fields"]))
    times = [at for at in possible if not covered(at)] or [at for at in possible if at in meant]
    return min([at for at in times if at > _now()] or times, default=None), _open_text(_linked(found[1], found[2], found[4]))


def knows_departure(ledger, reminder):
    """A reminder with the departure that it rings for now, if it is from before PA noted them, or if only one is left that the owner was to be told about. Any other as it is."""
    fields = reminder["fields"]
    due, meant = _instant(fields.get("due_at")), fields.get("for_departure")
    if not isinstance(due, dt.datetime):
        return reminder
    if not meant:
        meant = for_departure(ledger, reminder)
    elif _told(fields) and isinstance(_instant(meant[0]), dt.datetime) and not _still_possible(ledger, reminder, _instant(meant[0])):
        meant = next(([at.isoformat()] for at in sorted(at for at in _told(fields) if isinstance(at, dt.datetime)) if at > due and _still_possible(ledger, reminder, at)), None)
    return {**reminder, "fields": {**fields, "for_departure": meant}} if isinstance(meant, list) and meant and isinstance(_instant(meant[0]), dt.datetime) and due < _instant(meant[0]) else reminder


def rung(reminder, status):
    """What to note when a booking reminder is closed at its time or later: which departures it has rung for. None if it is closed before that, or for another reason."""
    fields = reminder["fields"]
    due, meant = _instant(fields.get("due_at")), fields.get("for_departure")
    if status != "dismissed" or reminder["status"] != "pending" or not isinstance(due, dt.datetime) or not isinstance(meant, list) or not meant or _now() < due - dt.timedelta(minutes=1):
        return None
    return [*(at for at in (fields.get("rang_for") if isinstance(fields.get("rang_for"), list) else []) if at != meant[0]), meant[0]]  # In the order in which it rang.


def _went_off(reminder):
    """A reminder that only went off with its booking, seen as after its last ring, with the time to spare of the alarm that went off. Any other as it is."""
    fields = reminder["fields"] if isinstance(reminder["fields"], dict) else {}
    if reminder["status"] != "cancelled" or not fields.get("auto_off") or fields.get("left_out") or not (rang := as_it_rang(reminder)):
        return reminder
    meant, due, last = (_instant(at) for at in (next(iter(fields.get("for_departure") or []), None), fields.get("due_at"), rang["fields"]["for_departure"][0]))
    if not fields.get("snoozed") and isinstance(meant, dt.datetime) and isinstance(due, dt.datetime) and due < meant:
        rang["fields"]["due_at"] = (last - (meant - due)).astimezone(due.tzinfo).isoformat()
    return rang


def later_departure(ledger, reminder, alone=False):
    """For a booking reminder that has rung: the next departure that is still possible, and when it would have to ring for that. Else None.

    `alone`: also if another reminder of the booking could stand in for it."""
    reminder = _went_off(reminder)
    fields = reminder["fields"]
    try:
        if fields.get("reminder_kind") != "booking" or reminder["status"] != "dismissed":
            return None
        meant, rings, rang = _instant(fields["for_departure"][0]), _instant(fields["due_at"]), _rang(fields)
        identity = str(fields.get("booking_action_id") or "")
        found = _booked_flight(ledger, identity, str(fields.get("trip_ref") or "")) if meant in rang and rings < meant and identity and not _other(ledger, identity) else None
        if not found or not found[1] or outdated(ledger, {**reminder, "status": "pending"}) == BOOKING_OFF:
            return None
        taken, flights, rang = found[1], found[2], _done(fields)
        if any(flight.get("status") in {"departed", "landed"} and (flight is taken or _instant(flight["scheduled_departure"]) in rang and all(flight[key] == taken[key] for key in ("carrier", "number", "origin"))) for flight in flights):
            return None  # They have flown.
        near, spare = dt.timedelta(minutes=15), _to_spare(fields) or meant - rings  # A departure this close needs no second alarm.
        after = min((at for at in _possible(found, reminder, _open_days(found, reminder)) if at > max(_now(), meant + near) and at not in rang), default=None)
        for other in (ledger.get("action", f"{identity}:reminder:{n}") for n in range(1, 4)) if after and not alone else ():
            # A reminder that is due later speaks for this one if this one isn't about leaving, or can't ring in time any more.
            # Otherwise only one that has rung for that departure does, and not before this one would have: "get up" doesn't tell them to leave.
            if other and other["action_id"] != reminder["action_id"] and _instant(other["fields"]["due_at"]) > rings and (
                    (other["status"] == "pending" or other["status"] == "dismissed" and _rang(other["fields"])) and (spare > dt.timedelta(hours=12) or after - spare <= _now())
                    or other["status"] == "dismissed" and any(abs(at - after) <= near for at in _rang(other["fields"])) and _instant(other["fields"]["due_at"]) >= after - spare - near):
                return None
        return (after.astimezone(ZoneInfo(taken["origin_timezone"])), (after - spare).astimezone(rings.tzinfo)) if after else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None  # An odd row proves nothing.


def once_more(ledger, reminder):
    """The departure that is left if a reminder has rung for all of them and the owner wants it again at another time. Else None."""
    fields = reminder["fields"]
    try:
        identity = str(fields.get("booking_action_id") or "")
        found = _booked_flight(ledger, identity, str(fields.get("trip_ref") or "")) if identity and _done(fields) and not _other(ledger, identity) else None
        if not found or not found[1] or _counts(found, reminder)[0]:
            return None
        return min((at for at in _possible(found, reminder, _open_days(found, reminder)) if at > _now()), default=None)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def as_it_rang(reminder):
    """A reminder that was put off, or is set for a later departure, the way it was after its last ring. None if it hasn't rung or that isn't known."""
    fields = reminder["fields"]
    rang_for = fields.get("rang_for") if isinstance(fields.get("rang_for"), list) else []
    last = fields.get("snoozed") or next(iter(rang_for[-1:]), None)
    went_off = reminder["status"] == "cancelled" and bool(fields.get("auto_off"))
    if reminder["status"] != "pending" and not fields.get("snoozed") and not went_off or not all(isinstance(_instant(at), dt.datetime) for at in (last, fields.get("rang_due"))):
        return None
    return {**reminder, "status": "dismissed", "fields": {**fields, "for_departure": [last], "due_at": fields["rang_due"], "rang_for": [*(at for at in rang_for if at != last), last]}}


def repeats(reminder):
    """Whether a reminder is set again for a departure that it has rung for already."""
    fields = reminder["fields"]
    meant = fields.get("for_departure")
    return bool(fields.get("snoozed")) or isinstance(meant, list) and bool(meant) and _instant(meant[0]) in _rang(fields)


def closed_early(reminder):
    """Whether a reminder is closed before it rings."""
    due = _instant(reminder["fields"].get("due_at"))
    return isinstance(due, dt.datetime) and _now() < due - dt.timedelta(minutes=1)


def _still_possible(ledger, reminder, leaves):
    """Whether the flight may still leave at this time, by what is saved and reported."""
    fields = reminder["fields"]
    try:
        found = _booked_flight(ledger, str(fields["booking_action_id"]), str(fields.get("trip_ref") or ""))
        return leaves in _possible(found, reminder, _open_days(found, reminder))
    except (AttributeError, KeyError, TypeError, ValueError):
        return True  # Not known: then it stays a repeat, and the later departure is named again.


def snoozed(ledger, reminder, due_at):
    """What it has rung for, if a reminder is put off while a later departure is open: it is still for the one it has just rung for. Else None."""
    if not (later := later_departure(ledger, reminder)):
        return None
    meant, rang, due = _instant(reminder["fields"]["for_departure"][0]), _instant(reminder["fields"]["due_at"]), _instant(due_at)
    # Any time clearly before the later alarm counts as a repeat. If it was meant to replace that alarm, the later departure is only named once more; the other way round, it would be lost.
    if not isinstance(due, dt.datetime) or not rang < due < later[1] - dt.timedelta(minutes=10):
        return None
    if due >= meant and due - _now() > later[1] - due and later[1] - due <= dt.timedelta(hours=2):
        return None  # After the first departure, close to the later alarm and closer to it than to now: it is meant for the later flight.
    if due - _now() > later[1] - due and later[1] - due <= dt.timedelta(hours=6) and (due >= meant + dt.timedelta(hours=12) or due >= meant and due - _now() > dt.timedelta(hours=1) and not _still_possible(ledger, reminder, meant)):
        return None  # Closer to the later alarm than to now, not just the day before it, and for the next day or for the flight the owner has decided on: that is no repeat.
    if due >= meant:  # The first departure will have passed by then, so the repeat can't be checked against it: it stays rung for.
        return list(reminder["fields"]["rang_for"])
    return [at for at in reminder["fields"]["rang_for"] if _instant(at) != meant]


def nothing_set(ledger, reminder):
    """What to say and do if a reminder has rung for an early departure and a later one is still possible."""
    if not (later := later_departure(ledger, reminder)):
        return net(ledger, reminder)
    leaves, rings = later
    name = f'"{" ".join(str(reminder["fields"].get("title") or "").split())[:80]}" ({reminder["action_id"]})'
    text = f"The reminder {name} was for an earlier departure and is done, but the flight may leave, or leaves, at {leaves.isoformat()}, and no alarm is set for that. "
    stop = " If the owner has left or wants no alarm for this flight at all, set this reminder to cancelled with action_upsert: then this isn't said again."
    if rings <= _now():
        return text + f"With the same time to spare it would have rung at {rings.isoformat()}, so tell the owner now." + stop
    return text + _set_again(reminder, rings)


def _set_again(reminder, rings):
    return (f"Save the reminder {reminder['action_id']} again with due_at {rings.isoformat()} and status pending, with action_upsert, pass the wakes it returns to pulse, and tell the owner. "
            "If you can't set it, tell them that no alarm is set for that departure. If the owner has left or wants no alarm for this flight at all, set this reminder to cancelled with action_upsert: then this isn't said again.")


def told_now(ledger, reminder):
    """What to note if a reminder is closed and the alarm for the next departure would have been due already, but another one can still ring for a later one: the first ones, which the owner is told about now. Else None."""
    told, row = [], reminder
    while (later := later_departure(ledger, row)) and later[1] <= _now():
        told.append(later[0])
        row = _also_told(row, later[0])
    return row["fields"]["told_for"] if told and later else None


def for_departure(ledger, reminder):
    """What a booking reminder is for when its time is set now. None if no stored flight tells."""
    identity, trip_id = (str(reminder["fields"].get(key) or "") for key in ("booking_action_id", "trip_ref"))
    found = _booked_flight(ledger, identity, trip_id) if identity and not _other(ledger, identity) else None
    try:
        return [counts.isoformat()] if found and found[1] and (counts := _counts(found, reminder)[0]) else None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _also_told(reminder, *departures):
    """The reminder with these departures added to those that the owner is only told about."""
    fields = reminder["fields"]
    old = [at for at in fields["told_for"] if _instant(at) not in departures] if isinstance(fields.get("told_for"), list) else []
    return {**reminder, "fields": {**fields, "told_for": [*old, *(at.astimezone(dt.timezone.utc).isoformat() for at in departures)]}}


def _rings(reminder):
    """When this reminder really rang. A row from before PA noted that says at least when it last did: one that is done had rung at its time."""
    fields = reminder["fields"]
    times = fields["rings"] if isinstance(fields.get("rings"), list) else [fields.get("rang_due") if _rang(fields) else None, fields.get("due_at") if reminder["status"] == "dismissed" else None]
    return [at for at in map(_instant, times) if isinstance(at, dt.datetime) and at <= _now()]


def _to_spare(fields):
    """The time between this reminder and its departure, as the booking or the owner set it. Not as a late mail left it."""
    if isinstance(fields.get("lead"), int) and fields["lead"] > 0:
        return dt.timedelta(minutes=fields["lead"])
    said = _said(fields)
    rang_for = fields.get("rang_for") if isinstance(fields.get("rang_for"), list) else []
    pairs = [(_instant(leaves), _instant(rings)) for leaves, rings in ((said.get("start"), said.get("due")), (next(iter(rang_for[-1:]), None), fields.get("rang_due")), (meant_for(fields), fields.get("due_at")))]
    known = [leaves - rings if isinstance(leaves, dt.datetime) and isinstance(rings, dt.datetime) and rings < leaves else None for leaves, rings in pairs]
    return max(filter(None, known[:2]), default=known[2])  # The longer one: a late mail only makes it shorter, and the owner may have wanted more than the booking said.


def _serves(reminder, leaves):
    """Whether the owner gets an alarm of this reminder for this departure: one that is set before it, or one that really rang, for this very one or at most a little earlier than needed."""
    fields, spare = reminder["fields"], _to_spare(reminder["fields"])
    if _close(leaves, _rang(fields)):
        return True
    due, early = _instant(fields.get("due_at")), leaves - spare - max(dt.timedelta(hours=1), spare / 6) if spare else leaves
    return reminder["status"] == "pending" and isinstance(due, dt.datetime) and fields.get("no_wake") != fields["due_at"] and due < leaves and (not _overdue(reminder) or early <= due) or any(early <= at < leaves for at in _rings(reminder))


def unserved(ledger, reminder):
    """The safety net, worked out anew from what is saved, whatever PA has noted or said before: (the departures that are still possible and have no alarm, those that the owner was only to be told about), each with the time at which it should have rung."""
    fields = reminder["fields"]
    try:
        identity = str(fields.get("booking_action_id") or "")
        if (fields.get("reminder_kind") != "booking" or reminder["status"] not in {"pending", "dismissed", "cancelled"} or reminder["status"] == "cancelled" and (not fields.get("auto_off") or fields.get("left_out"))
                or fields.get("after_departure") or not identity or _other(ledger, identity) or not (spare := _to_spare(fields))):
            return [], []
        found = _booked_flight(ledger, identity, str(fields.get("trip_ref") or ""))
        if not found or not found[1] or found[1].get("status") in {"cancelled", "departed", "landed"} or outdated(ledger, {**reminder, "status": "pending"}) == BOOKING_OFF:
            return [], []
        if any(flight.get("status") in {"departed", "landed"} and _instant(flight["scheduled_departure"]) in _rang(fields) and all(flight[key] == found[1][key] for key in ("carrier", "number", "origin")) for flight in found[2]):
            return [], []  # They have flown.
        zone, rings = ZoneInfo(found[1]["origin_timezone"]), _instant(fields.get("due_at"))
        others = [other for n in range(1, 4) if (other := ledger.get("action", f"{identity}:reminder:{n}")) and other["action_id"] != reminder["action_id"] and not _overdue(other)]
        waived = [_instant(at) for at in fields["waived"]] if isinstance(fields.get("waived"), list) else []
        none, told = [], []
        possible = sorted({at for at in _possible(found, reminder, _open_days(found, reminder)) if at > _now()})
        settled = len(possible) == 1 and found[1].get("source") == "user"  # The owner has said so, so they know this time.
        for leaves in possible:
            alarm = leaves - spare
            if settled and _close(leaves, _told(fields)):
                continue
            if _close(leaves, _told(fields)) and not _close(leaves, _rang(fields)):
                told.append((leaves.astimezone(zone), alarm.astimezone(rings.tzinfo)))
            elif not (_serves(reminder, leaves) or _close(leaves, waived) or (alarm <= _now() or spare > dt.timedelta(hours=12)) and any(_serves(other, leaves) for other in others)):
                none.append((leaves.astimezone(zone), alarm.astimezone(rings.tzinfo)))
        return none, told
    except (AttributeError, KeyError, TypeError, ValueError):
        return [], []  # An odd row proves nothing.


def _overdue(reminder):
    """Whether it should have rung a while ago and isn't closed: that proves nothing."""
    due = _instant(reminder["fields"].get("due_at"))
    return reminder["status"] == "pending" and isinstance(due, dt.datetime) and due <= _now() - dt.timedelta(minutes=15)


def not_closed(ledger, reminder):
    """What to do about one that should have rung and isn't closed, while a departure is still ahead that nothing else rang for: PA can't know whether the owner heard it."""
    fields = reminder["fields"]
    if not _overdue(reminder) or unserved(ledger, reminder) != ([], []) or not unserved(ledger, {**reminder, "fields": {**fields, "no_wake": fields["due_at"]}})[0]:
        return ""
    return (f"The reminder \"{' '.join(str(fields.get('title') or '').split())[:80]}\" ({reminder['action_id']}) was due at {fields['due_at']} and isn't closed, so PA can't know whether it rang. "
            "If the owner has heard it, or knows, set it to dismissed with action_upsert. If not, tell them now, and then set it to dismissed.")


def _too_late_for(times, done=False):
    if not times:
        return ""
    return (f"No alarm could ring in time any more for the departure at {' or '.join(at.isoformat() for at in times)}, which is still possible: tell the owner now, with every departure time that is open, if they haven't heard it yet."
            + (" If the owner has left or wants no alarm for this flight at all, set this reminder to cancelled with action_upsert: then this isn't said again." if done else ""))


def still_to_tell(ledger, reminder, but=()):
    """What the owner may not have heard: no alarm can ring any more for a departure that is still possible. Said until that is settled, it has left or an alarm has rung, since PA can't know whether it was passed on."""
    return _too_late_for([leaves for leaves, _ in unserved(ledger, reminder)[1] if leaves.astimezone(dt.timezone.utc).isoformat() not in but], reminder["status"] != "pending")


def net(ledger, reminder):
    """What to say if a departure is left without an alarm and nothing else has said so."""
    none = unserved(ledger, reminder)[0]
    ahead = next(((leaves, rings) for leaves, rings in none if rings > _now()), None)
    text = [_too_late_for([leaves for leaves, rings in none if rings <= _now()], not ahead)]
    if ahead:
        text.append(f"The flight may leave, or leaves, at {ahead[0].isoformat()}, and no alarm is set for that. " + _set_again(reminder, ahead[1]))
    return " ".join(filter(None, text))


def problem_with(ledger, reminder, doubts=True):
    """All that is open about a reminder. `doubts`: also why the time of one that is set may be wrong."""
    doubt = outdated(ledger, reminder) if reminder["status"] == "pending" else ""
    return " ".join(filter(None, [doubt if doubts else "", "" if doubt else held_back(reminder) or not_closed(ledger, reminder) or nothing_set(ledger, reminder), still_to_tell(ledger, reminder)]))


def held_back(reminder):
    """What to do if PA gave no wake for the time that is saved, because it was in doubt then."""
    fields = reminder["fields"]
    due = _instant(fields.get("due_at"))
    if reminder["status"] != "pending" or not fields.get("no_wake") or fields["no_wake"] != fields.get("due_at") or not isinstance(due, dt.datetime) or due <= _now():
        return ""
    return (f"No alarm was set for the reminder {reminder['action_id']} when it was saved for {fields['due_at']}, because its time was in doubt. If the time is right, save it once more with that due_at and status pending, "
            "with action_upsert, and pass the wakes it returns to pulse.")


def unset_departures(ledger, reminder):
    """The departures that a new chat should know of, because this reminder won't ring for them: each with whether another one of the booking will."""
    later = later_departure(ledger, reminder)
    none, told = unserved(ledger, reminder)
    identity = str(reminder["fields"].get("booking_action_id") or "")
    others = [row for n in range(1, 4) if (row := ledger.get("action", f"{identity}:reminder:{n}")) and row["action_id"] != reminder["action_id"] and row["status"] == "pending"]
    return [(at, any(_serves(row, at) for row in others)) for at, _ in [*([later] if later else none), *(one for one in told if not _serves(reminder, one[0]))]]


def keeps_alarm(ledger, reminder, due_at):
    """For a new time that has already passed: (what to note, what to say, whether to add what is open about the alarm) if the alarm that is set may still be right. Else None.

    If the new time was for an earlier departure, the owner hears of that now instead of from an alarm, so it counts as rung for."""
    fields, due, rings = reminder["fields"], _instant(due_at), _instant(reminder["fields"].get("due_at"))
    if reminder["status"] != "pending" or not all(isinstance(at, dt.datetime) for at in (due, rings)) or not due <= _now() < rings:
        return None
    if not (missed := for_departure(ledger, reminder)):
        return None
    leaves = _instant(missed[0])
    was = _instant(next(iter(fields.get("for_departure") or []), None)) if isinstance(fields.get("for_departure"), list) else None
    spare = None
    if isinstance(was, dt.datetime):
        # The time to spare of the alarm that rang, not of its repeat.
        rang = as_it_rang(reminder) if fields.get("snoozed") or was in _rang(fields) else None
        spare = _instant(rang["fields"]["for_departure"][0]) - _instant(rang["fields"]["due_at"]) if rang else was - rings
        if spare <= dt.timedelta(0) and not fields.get("after_departure"):
            return None  # It was too late already, so there is nothing to keep.
    if spare is not None and _instant(missed[0]) - spare > _now():
        # With the same time to spare an alarm can still ring for the next departure: a wrong date, more time wanted, or the same passed time once more.
        text = f"{due_at} has already passed, so nothing was changed: the alarm at {fields['due_at']} stays. If the owner has to leave now, tell them now. "
        if _instant(missed[0]) == was:
            return {}, text + "If another time was meant, save that.", True
        zone = ZoneInfo(_booked_flight(ledger, str(fields["booking_action_id"]), str(fields.get("trip_ref") or ""))[1]["origin_timezone"])
        return {}, text + (f"But that alarm is for another departure. For the one at {_instant(missed[0]).astimezone(zone).isoformat()} it would have to ring at {(_instant(missed[0]) - spare).astimezone(rings.tzinfo).isoformat()}, "
                           "with the same time to spare: save that as due_at, or another time that is still ahead."), False
    # Seen as if it had rung for that one. What is noted says that it only was to be told.
    row = _also_told({**reminder, "status": "dismissed", "fields": {**fields, "for_departure": missed, "due_at": due_at, "rang_for": missed}}, *_rang(fields), leaves)
    later = later_departure(ledger, row, alone=True)
    while later and not rings < later[0]:
        # The alarm is too late for this one, too, but it may be right for one after it. This one is asked about by itself afterwards.
        row = _also_told(row, later[0])
        later = later_departure(ledger, row, alone=True)
    if not later:
        return None
    # The alarm stays for the departure it was set for; whether it fits what is open now is checked as always. A repeat goes on belonging to the ring it repeats.
    notes = {"told_for": _also_told(reminder, leaves)["fields"]["told_for"], "for_departure": fields["for_departure"] if isinstance(was, dt.datetime) else for_departure(ledger, row)}
    show = lambda at: at.astimezone(later[0].tzinfo).isoformat()
    return notes, (f"{due_at} has already passed, so nothing can ring for the departure at {show(_instant(missed[0]))}: tell the owner now, with every departure time that is open. "
                   f"The reminder's time wasn't changed: its alarm at {fields['due_at']} stays, because the flight may still leave at {show(later[0])}."), True


def outdated(ledger, reminder):
    """Why a booking reminder may be wrong: its booking is off, or its flight moved after the reminder was last saved. Empty if neither is known."""
    from .trip_facts import facts, reports
    from .trips import _cancelled, _start
    identity, trip_id = (str(reminder["fields"].get(key) or "") for key in ("booking_action_id", "trip_ref"))
    if not identity:
        return ""
    booking = ledger.get("action", identity) or {}
    other = _other(ledger, identity)
    off = booking.get("status") == "cancelled" or bool(booking.get("fields", {}).get("replaced_by"))
    needs, moved, unsettled, twin, time, near = "the earliest departure", "", "", "", lambda value: dt.datetime.fromisoformat(value.replace("Z", "+00:00")), dt.timedelta(minutes=15)
    for trip in filter(None, [ledger.get("trip", trip_id)] if trip_id else ledger.list("trip")):
        events = [event for event in trip["fields"].get("events") or [] if isinstance(event, dict) and event.get("booking_action_id") == identity]
        off |= any(map(_cancelled, events))
        if not events or other:
            continue
        stored = (ledger.get("action", "pa:trip-facts:" + trip["trip_id"]) or {}).get("fields", {}).get("segments") or []
        for event in events:
            try:
                start, found = _start(event), []
                flights = facts(ledger, trip["trip_id"]).get("segments", [])

                def news(flight, raw, *booked):
                    """Whether the flight moved after the reminder was saved, and what isn't settled about an earlier departure."""
                    leaves = time(flight["scheduled_departure"])
                    times = [*booked, *map(time, raw.get("moved_from") or []), *(time(pair.split("/")[0]) for pair in raw.get("refuted") or [])]
                    since = raw.get("timed_at") or raw.get("observed_at") or ""
                    late = any(abs(at - leaves) > near for at in times) and bool(since) and time(reminder["updated_at"]) <= time(since)
                    # Only an earlier departure makes the reminder too late, and only until it has been set anew.
                    early = any(row["status"] != "cancelled" and dt.datetime.now(dt.timezone.utc) < time(row["scheduled_departure"]) < leaves and time(reminder["updated_at"]) <= time(row.get("since") or row["observed_at"]) for row in reports(flight))
                    return late, early

                for flight, raw in zip(flights, stored):
                    leaves, zone = time(flight["scheduled_departure"]), ZoneInfo(flight["origin_timezone"])
                    if (apart := _apart(event, flight, raw)) is not None:
                        late, early = news(flight, raw, *([] if event.get("all_day") else [start]))
                        # Saved for an earlier day, too: what counts is whether the reminder rings before that one leaves.
                        early |= bool(flight.get("twice")) and dt.datetime.now(dt.timezone.utc) < time(flight["twice"]["scheduled_departure"]) <= min(leaves, time(reminder["fields"]["due_at"]))
                        found.append((apart, flight.get("status") == "cancelled", late, leaves.astimezone(zone).isoformat(), _open_text(_linked(flight, flights, _foreign(flights, stored, trip["fields"].get("events") or [], identity))) if early else "", flight["segment_id"]))
                if found:
                    _, cancelled, late, leaves, early, name = min(found)
                    gone = next(flight for flight in flights if flight["segment_id"] == name)
                    if cancelled and (taken := next((flight for flight in flights if flight["segment_id"] == gone.get("other_day")), None)):
                        goes, rings = time(taken["scheduled_departure"]).astimezone(ZoneInfo(taken["origin_timezone"])), reminder["fields"].get("due_at")
                        # Its own time says for which day it is, not when it was last saved.
                        if not rings or not time(rings) < goes or time(leaves) < goes and time(rings) < time(leaves):
                            twin = f"{leaves} is saved as cancelled, but {taken['carrier']} {taken['number']} at {goes.isoformat()} is saved as on"
                        # From now on, what happens to the flight taken is what counts.
                        late, early = news(taken, next(raw for flight, raw in zip(flights, stored) if flight is taken))
                        cancelled, leaves, early = False, goes.isoformat(), _open_text(_linked(taken, flights, _foreign(flights, stored, trip["fields"].get("events") or [], identity))) if early else ""
                    off |= cancelled
                    unsettled = early or unsettled
                    moved = leaves if late else moved
            except (AttributeError, KeyError, TypeError, ValueError):
                continue  # An odd row proves nothing.
    if off:
        return BOOKING_OFF
    meant = reminder["fields"].get("for_departure")
    if isinstance(meant, list) and meant and (found := _booked_flight(ledger, identity, trip_id)) and found[1]:
        # It says which departure it is for, so nothing has to be guessed from when it was saved.
        own, taken, *_ = found
        try:
            (counts, still_open), rings, was = _counts(found, reminder), _instant(reminder["fields"].get("due_at")), _instant(meant[0])
            if counts is None and (told := [at for at in _possible(found, reminder, _open_days(found, reminder)) if _close(at, _told(reminder["fields"])) and not _close(at, _rang(reminder["fields"]))]):
                if isinstance(rings, dt.datetime) and any(rings < at for at in told):
                    return ""  # It hasn't rung for that one: PA only asked for the owner to be told. Once more is better than not at all.
                return (f"{NO_USE}. Set it to dismissed with action_upsert, and cancel its wake if pulse list shows one. If it is ringing now, say nothing about it. Otherwise tell the owner now that this reminder can't ring in time any more "
                        f"for the departure at {' or '.join(at.astimezone(ZoneInfo(taken['origin_timezone'])).isoformat() for at in sorted(told))}.")
            if counts is None:
                return (f"{ALREADY_RUNG} this flight's departure, and no other one is left. Set it to dismissed with action_upsert, and cancel its wake if pulse list shows one. "
                        "If it is ringing now, say nothing about it.")
            fits, late = not (abs(counts - was) > near or still_open and counts < was), isinstance(rings, dt.datetime) and rings >= counts
        except (AttributeError, KeyError, TypeError, ValueError):
            fits = late = None  # A damaged note: what was found without it stays.
        if fits is not None:
            twin = unsettled = moved = ""
        if fits and late and not reminder["fields"].get("after_departure"):
            return (f"{TOO_LATE} {reminder['fields']['due_at']}, but its flight is saved for {counts.astimezone(ZoneInfo(taken['origin_timezone'])).isoformat()}, so that would be too late to leave. "
                    "If the flight moved, save its new time first, with trip_watch_plan action=record_facts and source user, then this due_at again. If it is meant for after the departure, just save the same due_at once more. Until then set no alarm for it.")
        if fits is False:
            show = lambda flight: _instant(flight["scheduled_departure"]).astimezone(ZoneInfo(flight["origin_timezone"])).isoformat()
            if still_open and counts <= _now():
                return ""  # Every departure it hasn't rung for has passed, so no time is left to work out.
            if still_open:
                # Not always the earliest: it may have rung for that one already.
                unsettled, needs = still_open, f"the departure at {counts.astimezone(ZoneInfo(taken['origin_timezone'])).isoformat()}"
            elif own is not taken and abs(_instant(own["scheduled_departure"]) - was) <= near:
                twin = f"{show(own)} is saved as cancelled, but {taken['carrier']} {taken['number']} at {show(taken)} is saved as on"
            else:
                moved = counts.astimezone(ZoneInfo(taken["origin_timezone"])).isoformat()
    if twin:
        return (f"This reminder's flight at {twin}. That may be the same flight, moved or saved twice. Don't cancel the reminder for that: tell the owner both and ask which one they take. If it is the one that is on, "
                "work out the reminder's time for it and save it as due_at with status pending, with action_upsert, and pass the wakes it returns to pulse. If neither, set the reminder to cancelled. "
                "If it is ringing now, tell the owner exactly this.")
    if unsettled:
        return (unsettled + f" This reminder is older than that report, so it may ring too late: work out its time for {needs}, save it as due_at with status pending, with action_upsert, "
                "pass the wakes to pulse that it returns, and tell the owner. If it is ringing now, tell the owner all departure times with it.")
    if moved:
        return (f"This flight now leaves at {moved}, and the reminder is older than that news, so its time may be wrong: set no alarm for it yet. Work out the right "
                "time, save it as due_at with status pending, with action_upsert (the same one if it still fits), pass the wakes to pulse that it returns, or that this action shows when you read it again, and tell the owner. "
                "If it is ringing now, tell the owner the new departure time with it.")
    return ""


def open_question(ledger, reminder):
    """Both departure times, if the flight of this booking reminder has a report that the owner hasn't decided about."""
    from .trip_facts import facts
    identity, trip_id = (str(reminder["fields"].get(key) or "") for key in ("booking_action_id", "trip_ref"))
    if not identity or _other(ledger, identity):
        return ""
    for trip in filter(None, [ledger.get("trip", trip_id)] if trip_id else ledger.list("trip")):
        stored = (ledger.get("action", "pa:trip-facts:" + trip["trip_id"]) or {}).get("fields", {}).get("segments") or []
        for event in trip["fields"].get("events") or []:
            try:
                if event.get("booking_action_id") == identity:
                    flights = facts(ledger, trip["trip_id"]).get("segments", [])
                    near = [(apart, flight["segment_id"], flight) for flight, raw in zip(flights, stored) if (apart := _apart(event, flight, raw)) is not None]
                    if near:
                        flight = min(near, key=lambda item: item[:2])[2]
                        # The owner may have taken the same flight on another day.
                        return _open_text(_linked(next((other for other in flights if other["segment_id"] == flight.get("other_day")), flight), flights, _foreign(flights, stored, trip["fields"].get("events") or [], identity)))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue  # An odd row proves nothing.
    return ""


def reminders_ahead(ledger, trip_id, at):
    """The trip's open booking reminders, also those due in the last three hours: a late one may still be to come. The plan's own arms don't include them."""
    ahead = []
    booked = {str(event.get("booking_action_id")) for event in ((ledger.get("trip", trip_id) or {}).get("fields", {}).get("events") or []) if isinstance(event, dict)} - {"None"}
    for row in ledger.list("action"):
        fields = row["fields"]
        if not isinstance(fields, dict) or row["status"] not in {"pending", *_HANDLED} and not (row["status"] == "cancelled" and fields.get("auto_off")) or fields.get("reminder_kind") != "booking" or fields.get("trip_ref") != trip_id and str(fields.get("booking_action_id")) not in booked:
            continue
        try:
            due = dt.datetime.fromisoformat(fields["due_at"].replace("Z", "+00:00"))
            if row["status"] != "pending":
                if missing := problem_with(ledger, row):
                    ahead.append((due, {"action_id": row["action_id"], "title": fields.get("title"), "due_at": fields["due_at"], "done": True, "problem": missing}))
            elif due > at - dt.timedelta(hours=3):
                problem = problem_with(ledger, row)
                ahead.append((due, {"action_id": row["action_id"], "title": fields.get("title"), "due_at": fields["due_at"], **({"already_due": True} if due <= at else {}), **({"problem": problem} if problem else {})}))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue  # An odd row must not break the status.
    return [row for _, row in sorted(ahead, key=lambda item: item[0])]


def outdated_reminders(ledger, trip_id):
    """The open booking reminders of a trip that its latest flight news makes doubtful."""
    booked = {str(event.get("booking_action_id")) for event in ((ledger.get("trip", trip_id) or {}).get("fields", {}).get("events") or []) if isinstance(event, dict)} - {"None"}
    return [{"action_id": row["action_id"], "title": row["fields"].get("title"), "due_at": row["fields"].get("due_at"), "problem": problem}
            for row in (ledger.list("action") if booked else ())
            if row["fields"].get("reminder_kind") == "booking" and str(row["fields"].get("booking_action_id")) in booked
            and (problem := problem_with(ledger, row))]


def back_on(ledger, trip_id, before, bookings=()):
    """The silent reminders of these bookings and of the flights that were cancelled in `before`, the status by segment id, and are on now."""
    from .trip_facts import facts
    back = {row["segment_id"] for row in facts(ledger, trip_id).get("segments") or [] if before.get(row.get("segment_id")) == "cancelled" and row.get("status") != "cancelled"}
    stored = (ledger.get("action", "pa:trip-facts:" + trip_id) or {}).get("fields", {}).get("segments") or []
    bookings = set(bookings)
    for event in ((ledger.get("trip", trip_id) or {}).get("fields", {}).get("events") or []) if back else []:
        identity = event.get("booking_action_id") if isinstance(event, dict) else None
        if not identity or _other(ledger, identity):
            continue
        try:
            near = [(apart, raw["segment_id"]) for raw in stored if (apart := _apart(event, raw, raw)) is not None]
        except (AttributeError, KeyError, TypeError, ValueError):
            continue  # An odd row proves nothing.
        found = _booked_flight(ledger, identity, trip_id)
        # The booking may name the old day of a flight that has moved to another one.
        if near and min(near)[1] in back or found and found[1] and found[1]["segment_id"] in back:
            bookings.add(identity)
    return silenced(ledger, bookings)


def _fits_now(ledger, reminder):
    """(The departure that counts for a reminder that is off, when it would ring for it with the same time to spare). None if that isn't known."""
    reminder = reminder["fields"].get("snoozed") and as_it_rang(reminder) or reminder  # A repeat has no time to spare of its own.
    reminder = {**reminder, "fields": {**reminder["fields"], "told_for": []}}  # Only told isn't done.
    fields = reminder["fields"]
    try:
        identity = str(fields.get("booking_action_id") or "")
        found = _booked_flight(ledger, identity, str(fields.get("trip_ref") or "")) if identity and not _other(ledger, identity) else None
        leaves = _counts(found, reminder)[0] if found and found[1] and found[1].get("status") not in {"departed", "landed"} else None
        rings = _instant(fields["due_at"])
        return (leaves, (leaves - (_to_spare(fields) or _instant(fields["for_departure"][0]) - rings)).astimezone(rings.tzinfo)) if leaves else None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


def silenced(ledger, bookings):
    """The reminders of these bookings that are off although their time, or their flight, is still to come."""
    rows = [row for row in (ledger.list("action") if bookings else []) if row["status"] == "cancelled" and row["fields"].get("reminder_kind") == "booking"
            and row["fields"].get("booking_action_id") in bookings]
    ahead = lambda due: isinstance(due, dt.datetime) and due > dt.datetime.now(dt.timezone.utc)
    named = []
    for row in rows:
        fits = _fits_now(ledger, row)
        if ahead(_instant(row["fields"].get("due_at"))) or fits and fits[0] > _now():
            named.append({"action_id": row["action_id"], "title": row["fields"].get("title"), "due_at": row["fields"]["due_at"], **({"fits_now": fits[1].isoformat()} if fits else {}),
                          "went_off_with_booking": bool(row["fields"].get("auto_off"))})
    return named


STILL_OFF = ("still_off names this booking's reminders that are off. Set those with went_off_with_booking true again now and tell the owner; the others may be off because "
             "the owner wanted it, so name them and ask. fits_now is the time for the flight as it is now, with the same time to spare; if that has passed, tell the owner now. To set one, check that its time still fits, save status pending and due_at with action_upsert, and pass the wakes it returns to pulse.")


def moves_reminder(existing, fields):
    """Whether this write gives a booking reminder a new time."""
    old = (existing or {}).get("fields", {})
    return old.get("reminder_kind") == "booking" and isinstance(fields.get("due_at"), str) and fields["due_at"] != old.get("due_at")


def _instant(text):
    try:
        due = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return text
    return due if due.utcoffset() is not None else text


def times_before(fields):
    """The times still ahead for which this reminder was set before, the present one included."""
    was = fields.get("was_due") if isinstance(fields.get("was_due"), list) else []
    return [at for at in dict.fromkeys([*was, fields.get("due_at")]) if isinstance(_instant(at), dt.datetime) and _instant(at) > _now()][-5:]


def meant_for(fields):
    """The departure that a reminder is noted for. None if there is no usable note."""
    noted = fields.get("for_departure")
    at = _instant(noted[0]) if isinstance(noted, list) and noted else None
    return at if isinstance(at, dt.datetime) else None


def same_instant(one, other):
    one, other = _instant(one), _instant(other)
    return isinstance(one, dt.datetime) and one == other


def _slots(ledger, identity, reminders):
    """Which saved reminder each new one is, by what it says and when, never by its place in the list: (slot per new one, the saved rows found again, all saved rows)."""
    saved = {n: row for n in range(1, 4) if (row := ledger.get("action", f"{identity}:reminder:{n}"))}
    label = lambda text: " ".join(str(text or "").split()).casefold()
    found, free = {}, dict(saved)
    for alike in (lambda old, new: label(old["title"]) == label(new["label"]) and _instant(old["due_at"]) == _instant(new["due_at"]),
                  lambda old, new: label(old["title"]) == label(new["label"]),
                  lambda old, new: label((said := _said(old)).get("label")) == label(new["label"]) and _instant(said.get("due")) == _instant(new["due_at"]),
                  lambda old, new: _instant(old["due_at"]) == _instant(new["due_at"])):  # Moved and renamed since that readback.
        for i, new in enumerate(reminders):
            n = next((n for n, row in free.items() if alike({"title": None, "due_at": None, **row["fields"]}, new)), None) if i not in found else None
            if n:
                found[i] = n
                del free[n]
    # A new one takes an empty place first, and the place of one the owner cancelled last.
    rank = lambda n: 0 if n not in saved else 3 if saved[n]["status"] == "cancelled" and not saved[n]["fields"].get("auto_off") else 2 if saved[n]["status"] in _HANDLED else 1
    places = sorted((n for n in range(1, 4) if n not in found.values()), key=rank)
    return [found[i] if i in found else places.pop(0) for i in range(len(reminders))], {n: saved[n] for n in found.values()}, saved


def with_wake(row, wake, back=False, before=False):
    """A moved reminder's row, or one that is on again, with the wake it needs. `before`: it was set for this very time once before."""
    if row["status"] != "pending":
        return row
    if back and wake:
        return {**row, "wakes": [wake], "next_step": "It may have no alarm any more: if pulse list shows no active wake whose note names this action_id and this due_at, " + ARM}
    if not wake:
        return {**row, "next_step": "That time has already passed, so nothing will ring: tell the owner now."}
    if before:  # Asked for all the same: a second wake for one time usually finds the reminder done and at worst says it twice, a missing one costs the alarm.
        return {**row, "wakes": [wake], "next_step": "The wake for the time before stays silent now. An older wake for the new time may still be there, but it may also be gone. Set it in any case, a second one does no harm: " + ARM}
    return {**row, "wakes": [wake], "next_step": "Nothing rings at the new time yet, and the old wake now stays silent: " + ARM}


def _said(fields):
    """What a booking said about this reminder when it was read back; empty for an odd or older row."""
    said = fields.get("readback")
    return said if isinstance(said, dict) else {}


def _readback(ledger, identity, item, reminder):
    """What a readback says about one of its reminders. None for anything but a flight with a time."""
    from .state import now
    from .trips import _start
    try:
        return None if _other(ledger, identity) else {"start": _start(item).astimezone(dt.timezone.utc).isoformat(), "due": reminder["due_at"], "label": reminder["label"], "at": now()}
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def complete(ledger, identity, item, reminders, trip_id, loop=None, expense=None, replaces=None):
    from .state import ChangedMeanwhile
    from .trips import add_booked_item, export_booked_item
    from .daily_ops import config

    expense_id = f"{identity}:expense" if expense is not None else None
    if expense is not None:
        stored = ledger.get("action", expense_id)
        expense_trip = trip_id or (stored or {}).get("fields", {}).get("trip_ref")
        save_expense(ledger, expense_id, expense, "provider_readback", identity, expense_trip)
    cancelled_reminders = []
    if replaces is not None:
        # This internal write owns only the replacement link, including on governed rows.
        with ledger.connect() as conn:
            conn.execute("begin immediate")
            row = conn.execute("select fields_json from actions where action_id=?", (replaces,)).fetchone()
            fields = json.loads(row["fields_json"])
            if fields.get("replaced_by") != identity:
                fields["replaced_by"] = identity
                from .state import now
                conn.execute("update actions set fields_json=?,updated_at=? where action_id=?",
                             (json.dumps(fields, ensure_ascii=False), now(), replaces))
        for trip in ledger.list("trip"):
            events = trip["fields"].get("events", [])
            kept = [e for e in events if e.get("booking_action_id") != replaces]
            if len(kept) != len(events):
                invalidated = {e["source_record_id"]: ["status"] for e in events
                               if e.get("booking_action_id") == replaces and e.get("source_record_id")}
                ledger.put("trip", trip["trip_id"], {"events": kept}, invalidate=invalidated)
        for n in range(1, 4):
            reminder_id = f"{replaces}:reminder:{n}"
            old = ledger.get("action", reminder_id)
            if old and old["status"] not in _HANDLED | {"cancelled"}:
                ledger.put("action", reminder_id, {}, status="cancelled")
                cancelled_reminders.append(reminder_id)
    trip_item = add_booked_item(ledger, trip_id, item, identity) if item is not None and trip_id else None
    reminder_ids, wakes, left_off, dropped, again, doubtful, done = [], [], [], [], [], [], []
    slots, known, saved = _slots(ledger, identity, reminders) if item is not None else ([], {}, {})
    for n, old in saved.items():
        while n not in known and old["status"] not in _HANDLED | {"cancelled"}:
            try:
                ledger.put("action", f"{identity}:reminder:{n}", {"auto_off": True, "left_out": True}, old, status="cancelled")  # On purpose, so it isn't missed. Its notes stay, in case it comes back.
            except ChangedMeanwhile:
                old = ledger.get("action", f"{identity}:reminder:{n}")
                continue
            dropped.append({"action_id": f"{identity}:reminder:{n}", "title": old["fields"].get("title"), "due_at": old["fields"].get("due_at")})
            break

    def save_one(n, reminder, old):
        reminder_id = f"{identity}:reminder:{n}"
        fields = {"title": reminder["label"], "due_at": reminder["due_at"],
                  "timezone": item["timezone"], "booking_action_id": identity, "reminder_kind": "booking"}
        said, before = _readback(ledger, identity, item, reminder), _said((old or {"fields": {}})["fields"])
        replayed = bool(said) and before.get("start") == said["start"] and _instant(before.get("due")) == _instant(said["due"])
        if said and not replayed:
            fields.update(readback=said, for_departure=[said["start"]])
        if trip_id:
            fields["trip_ref"] = trip_id
        # A reminder the owner already handled stays handled unless its time changed.
        same = old and _instant(old["fields"].get("due_at")) == _instant(reminder["due_at"])
        # Cancelled by the owner is handled too; cancelled here, because a readback left it out, is not.
        off = same and old["status"] == "cancelled" and not old["fields"].get("auto_off")
        renamed = old and " ".join(str(old["fields"].get("title") or "").split()).casefold() != " ".join(reminder["label"].split()).casefold()
        keep = off or same and old["status"] in _HANDLED
        if old and not keep and (problem := outdated(ledger, old)) and (same or problem == BOOKING_OFF):
            # Its booking is off, or its flight has news since: the old readback, recorded again, doesn't make this time right.
            doubtful.append(f"{reminder['label']} ({reminder_id}): {problem}")
            reminder_ids.append(reminder_id)
            return
        owners_off = bool(old) and old["status"] == "cancelled" and not old["fields"].get("auto_off")
        if replayed and not same and (old["status"] in {"pending", *_HANDLED} or owners_off) and isinstance(_instant(old["fields"].get("due_at")), dt.datetime):  # The same readback once more, and its time was corrected since.
            doubtful.append(f"{reminder['label']} ({reminder_id}): its time was corrected to {old['fields'].get('due_at')} after this readback, " + ("and then it was switched off, so it stays off." if owners_off else "so it stays."))
            reminder_ids.append(reminder_id)
            return
        rings, was = _instant(reminder["due_at"]), _instant((old or {"fields": {}})["fields"].get("due_at"))
        late = said and not keep and isinstance(rings, dt.datetime) and rings < _now() < _instant(said["start"])
        stays = bool(late and old and old["status"] == "pending" and isinstance(was, dt.datetime) and _now() < was < _instant(said["start"]))
        if stays:  # Only the alarm: the booking's own time is the new one.
            fields["due_at"] = old["fields"]["due_at"]
        if late:
            fields["told_for"] = [said["start"]]
            doubtful.append(f"{reminder['label']} ({reminder_id}): {reminder['due_at']} has already passed, so " + (f"its alarm at {old['fields']['due_at']} stays." if stays else "nothing will ring.") + " Tell the owner now.")
        ledger.put("action", reminder_id, fields, old, action_type="commitment", status=None if keep else "pending",
                   remove=["auto_off", "left_out", *([] if trip_id else ["trip_ref"]), *([] if said else ["for_departure", "readback"]), *([] if same else ["after_departure"]), *([] if replayed else ["rang_for", "rang_due", "snoozed", "lead", "waived", "no_wake", *([] if late else ["told_for"])])])
        if off:
            left_off.append(f"{reminder['label']} ({reminder_id}{', before: ' + str(old['fields'].get('title')) if renamed else ''})")
        elif keep and renamed:
            done.append(f"{reminder['label']} ({reminder_id}, before: {old['fields'].get('title')})")
        elif old and old["status"] == "cancelled" and not old["fields"].get("auto_off"):
            again.append(reminder["label"])
        reminder_ids.append(reminder_id)
        if not keep and (wake := reminder_wake(reminder_id, fields["due_at"])):
            wakes.append(wake)

    for n, reminder in zip(slots, reminders):
        old = known.get(n)
        for left in range(9, -1, -1):
            try:
                save_one(n, reminder, old)
                break
            except ChangedMeanwhile:  # Another step changed it in between, maybe to "no more alarms": decide anew.
                if not left:
                    raise
                old = ledger.get("action", f"{identity}:reminder:{n}")
    ics_path = export_booked_item(ledger, identity, item) if item is not None else None
    try:
        # pa-setup writes daily_ops.config.json in the profile; the plugin process does not run from there.
        path = os.environ.get("DAILY_OPS_CONFIG") or str(ledger.root / "daily_ops.config.json")
        cfg = config.load_config(path) if item is not None else {}
        scope = cfg.get("calendar", {}).get("write_scope", {})
        # Only a configuration daily-ops itself accepts grants a write, and only to its consented calendars.
        allowed = scope.get("accepted") is True and not config.validate_config(cfg)
        calendar_ids = list(scope["calendar_ids"]) if allowed else []
    except Exception:
        # A missing, malformed or unreadable config never grants calendar scope.
        allowed = False
        calendar_ids = []
    loop_id = f"{identity}:loop" if loop is not None else None
    tracked = False
    if loop is not None:
        old = ledger.get("action", loop_id)
        fields = old["fields"] if old else {}
        closed = old and ("confirmation" in fields or "loop_cancelled" in fields
                          or old["status"] in {"completed", "cancelled", "dismissed"})
        if not closed and old and old["action_type"] == "transaction":
            # A step prepared on the loop's own row now owns it; refresh only the chase bookkeeping it allows.
            ledger.put_loop_bookkeeping(loop_id, {k: loop[k] for k in ("next_step", "snoozed_until") if k in loop})
            tracked = True
        elif not closed:
            refresh = {**loop, "title": loop.get("title", f"Waiting on {loop['counterparty']}")}
            if not old:
                refresh.update(loop_kind="waiting_on_them", next_actor="them", chase_log=[],
                               opened_at=ledger.get("action", identity)["fields"]["verified_at"], source_action_id=identity)
            ledger.put("action", loop_id, refresh, action_type="commitment", status=None if old else "open",
                       remove=[] if "snoozed_until" in loop else ["snoozed_until"], trip_id=trip_id)
            tracked = True
    result = {
        "trip_item": trip_item, "trip_note": ("no item in this readback" if item is None else
                                             f"added to {trip_id}" if trip_id else "no trip on this action"),
        "reminders": reminder_ids, "wakes": wakes, "ics_path": ics_path, "calendar_write_allowed": allowed, "calendar_ids": calendar_ids,
        "loop_id": loop_id, "expense_id": expense_id,
        "replaced": replaces, "cancelled_reminders": cancelled_reminders,
        "next_step": (
            "If this booking, or the old one it replaces, is on their calendar and theirs alone to change, add nothing here. Otherwise, if the owner said yes to this calendar entry, or this is "
            "a flight or hotel time of a trip and one of calendar_ids is their own private calendar, create one private event there with only title, times and place (no booking "
            "reference, attendees or notifications), read it back, then record it with action_upsert. Otherwise say that it is not on their calendar yet and offer to add it."
            if allowed else
            "No calendar is set for writing here. If the owner said yes to this calendar entry and you have a calendar tool, put one private event on "
            "their own calendar, never a shared or work one, with no attendees and no notifications, and read it back; if this booking is already there, add nothing and ask before you change that event, unless they already said yes to that change. "
            "Otherwise say that it is not on their calendar yet and offer to add it, or the calendar file if you have no such tool. If they want the file, send it with a "
            "line MEDIA:<ics_path>; only where files can't be sent, such as a terminal, give the path instead. It holds the booking reference: "
            "never offer or send it in a group."
        ),
    }
    if item is None:
        result["next_step"] = ""
    if replaces is not None:
        result["next_step"] = (OLD_EVENT + " " + result["next_step"]).strip()
        if (item or {}).get("kind") == "flight" and trip_id and (ledger.get("action", "pa:trip-facts:" + trip_id) or {}).get("fields", {}).get("segments"):
            result["next_step"] += " This trip has stored flights, which still show the old one. Save the new flight with trip_watch_plan action=record_facts, and the old one as cancelled for this trip, unless it is the same flight."
    if left_off:
        result["next_step"] = (f"Cancelled earlier, so still off: {'; '.join(left_off)}. Tell the owner, and set one again only if they want it: status pending with action_upsert, then pass its wakes to pulse. " + result["next_step"]).strip()
    if again:
        result["next_step"] = (f"Cancelled earlier, but on again because the time is new: {'; '.join(again)}. Tell the owner. " + result["next_step"]).strip()
    if done:
        result["next_step"] = (f"Done earlier at this very time, so not set: {'; '.join(done)}. If one is a different reminder, set it: status pending with action_upsert, then pass its wakes to pulse. "
                               + result["next_step"]).strip()
    if doubtful:
        result["next_step"] = (" ".join(doubtful) + " " + result["next_step"]).strip()
    if dropped:
        result["dropped_reminders"] = dropped
        result["next_step"] = ("This readback left out dropped_reminders, so they are cancelled now: tell the owner, and cancel each one's wake if pulse list shows one whose note names that action_id and that due_at. A wake with another time belongs to a reminder that is on. "
                               "If that wasn't meant, record the readback again with them. " + result["next_step"]).strip()
    if wakes:
        result["next_step"] = ("Nothing reminds the owner yet: " + ARM + " " + result["next_step"]).strip()
    if tracked:
        result["next_step"] = (result["next_step"] + " The reply is now tracked and chased on the usual ladder.").strip()
    return result
