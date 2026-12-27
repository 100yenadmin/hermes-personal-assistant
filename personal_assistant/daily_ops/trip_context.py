"""Trip context sourced from the existing PA trip ledger.

Daily-ops never maintains a second itinerary store. Coordinates are optional
facts on a ledger trip and are used only with the customer's explicit geocoder
consent; missing or overlapping origins remain visibly unknown.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any
from zoneinfo import ZoneInfo

from . import geo
from .common import run_calendar
from .config import profile_root
from .gog_collector import DailyOpsError, alias_emails, iter_events, unwrap
from ..state import Ledger, stable_id


def _today_in(cfg: dict, now_utc: dt.datetime) -> str:
    return now_utc.astimezone(ZoneInfo(cfg.get("timezone") or "UTC")).date().isoformat()


def _valid_point(value: Any) -> tuple[float, float] | None:
    if not isinstance(value, dict):
        return None
    try:
        lat, lng = float(value["lat"]), float(value.get("lng", value.get("lon")))
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def _row_fields(row: dict) -> dict:
    fields = row.get("fields", {}) if isinstance(row, dict) else {}
    return fields if isinstance(fields, dict) else {}


def _trip_base(fields: dict, today: str) -> tuple[tuple[float, float] | None, str | None]:
    # These are names already used by PA trip records, not a new file schema.
    for key in ("base", "origin", "current_base", "default_base"):
        point = _valid_point(fields.get(key))
        if point:
            value = fields[key]
            return point, str(value.get("label") or value.get("city") or value.get("base") or "trip base")
    segments = fields.get("segments")
    if isinstance(segments, list):
        matches = []
        for segment in segments:
            if not isinstance(segment, dict) or not (segment.get("start") and segment.get("end")):
                continue
            if segment["start"] <= today <= segment["end"] and _valid_point(segment):
                matches.append(segment)
        if matches:
            selected = sorted(matches, key=lambda value: value["start"])[-1]
            return _valid_point(selected), str(selected.get("label") or selected.get("city") or "trip base")
    return None, None


def load_trip_store(profile: str | None = None) -> list[dict]:
    try:
        root = profile_root() if profile is None else profile
        return Ledger(root).list("trip")
    except (DailyOpsError, OSError, ValueError, RuntimeError) as exc:
        raise DailyOpsError("PA trip store is unavailable; travel context is unknown") from exc


def trip_context(cfg: dict, now_utc: dt.datetime, profile: str | None = None) -> dict:
    """Return bounded, redacted context from active PA trip-store records."""
    today = _today_in(cfg, now_utc)
    rows = load_trip_store(profile)
    active = [row for row in rows if row.get("status", "active") == "active"]
    candidates = []
    for row in active:
        fields = _row_fields(row)
        point, label = _trip_base(fields, today)
        events = fields.get("events") if isinstance(fields.get("events"), list) else []
        if point or events:
            candidates.append((row, point, label, events))
    if len(candidates) != 1:
        reason = "no active trip" if not candidates else "multiple active trip origins or no usable origin"
        return {"source": "pa_trip_store", "date": today, "status": "unknown", "reason": reason}
    row, point, label, events = candidates[0]
    data = {
        "source": "pa_trip_store",
        "date": today,
        "status": "known" if point else "unknown",
        "trip_id": row.get("trip_id"),
        "title": alias_emails(str(row.get("title") or "trip"))[0],
        "source_revision": row.get("updated_at"),
        "events": len(events),
    }
    data["base"] = {"label": label, "coordinates": {"lat": point[0], "lng": point[1]}} if point else None
    if not point:
        data["reason"] = "active PA trip has no unambiguous coordinate origin"
    return data


def physical_location(event: dict) -> str | None:
    location = unwrap(str(event.get("location") or "")).strip()
    if not location:
        return None
    lowered = location.lower()
    if any(marker in lowered for marker in ("http", "zoom.us", "meet.google", "teams.microsoft")):
        return None
    return alias_emails(location.split("·")[0].strip(" ,"))[0] or None


def _event_identity(event: dict, start: str, revision: str | None) -> str:
    raw = event.get("id") or event.get("uid") or event.get("iCalUID")
    return stable_id("pa-leave-by", str(raw or "event"), start, str(revision or event.get("sequence") or "none"))


def leave_by_alerts(cfg: dict, events: list[dict], now_utc: dt.datetime, route_minutes, *, base=None, departures=()) -> list[dict]:
    travel = cfg.get("travel") or {}
    geocoder = travel.get("geocoder") or {}
    watched = []
    for item in departures:
        try:
            times = [dt.datetime.fromisoformat(item[key].replace("Z", "+00:00")) for key in ("departure_at", "reported_departure_at") if item.get(key)]
            leave = dt.datetime.fromisoformat((item.get("leave_by_at") or item["at_airport_by_at"]).replace("Z", "+00:00"))
            days = [times[0], dt.datetime.fromisoformat(item["other_day_at"].replace("Z", "+00:00"))] if item.get("other_day_at") else []
            known = (leave, bool(item.get("leave_by_at")), times if len(times) > 1 else [], bool(item.get("reported_cancelled")), days, item)
            watched += [(at, *known, False) for at in times]  # The calendar may show either.
            watched += [(days[1], *known, True)] if days else []  # On the other day only an entry that names the flight is this flight.
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if travel.get("leave_by") is not True or (not watched and (geocoder.get("consent") is not True or not base)):
        return []
    try:
        heads_up = int(travel.get("heads_up_min", 45))
        buffer_min = int(travel.get("buffer_min", 15))
    except (TypeError, ValueError):
        raise DailyOpsError("travel window settings must be integers")
    alerts, said = [], set()

    def around(event, starts):
        return sorted(((abs((starts - at).total_seconds()), *known) for at, *known, named in watched
                       if at.tzinfo and known[0].tzinfo and abs((starts - at).total_seconds()) <= 90 * 60 and (not named or _names(event, known[5]))), key=lambda row: row[:2])

    home = ZoneInfo(cfg.get("timezone") or "UTC")

    def airport(item):
        """The zone of the airport: its clocks are the ones the owner sees there."""
        try:
            return ZoneInfo(item["timezone"])
        except (KeyError, OSError, TypeError, ValueError):
            return home

    def open_points(times, off, days, item, leave):
        """What isn't settled about this departure, the same with and without a calendar entry."""
        zone = airport(item)
        local, text = lambda at, form: at.astimezone(zone).strftime(form), ""
        if times:
            form = "%H:%M" if len({local(at, "%Y-%m-%d") for at in times}) == 1 else "%d %b %H:%M"
            form += " %Z" if len({local(at, form) for at in times}) < len(times) else ""  # The hour that comes twice when the clocks go back.
            text += f" · departure not settled: saved {local(times[0], form)}, newer report {local(times[1], form)}; check the airline"
        if days:
            one, other = (local(at, "%d %b %H:%M") for at in sorted(days))
            text += f" · day not settled: saved for {one} and for {other}; check the airline"
        abroad = leave.astimezone(zone).utcoffset() != leave.astimezone(home).utcoffset()
        return text + (" · a newer report says cancelled; check the airline" if off else "") + (f" · {zone.key.split('/')[-1].replace('_', ' ')} time" if abroad else "")

    ordered = list(iter_events(events or []))
    if any(row[5] or row[6].get("moved_day") for row in watched):  # One line per departure then, and it should be the flight's own.
        ordered.sort(key=lambda event: not any((row[5] or row[6].get("moved_day")) and _names(event, row[6]) for row in watched))
    for event in ordered:
        start_data = event.get("start")
        if not isinstance(start_data, dict) or not isinstance(start_data.get("dateTime"), str):
            continue  # all-day events have no exact leave time
        iso = start_data["dateTime"]
        try:
            starts = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        except ValueError:
            continue
        if starts.tzinfo is None:
            continue
        delta, matched = starts - now_utc, around(event, starts)
        # With a time that isn't settled, the hour to leave can come long before the event.
        if delta < dt.timedelta(0) or delta > dt.timedelta(hours=6) and not any(
                (times or days) and min((*times, *days)) - now_utc <= dt.timedelta(hours=6) for _, _, _, times, _, days, _ in matched):
            continue
        if matched:
            leave_at = matched[0][1]  # The flight closest to the event, not the earliest leave time.
        else:
            if geocoder.get("consent") is not True or not base:
                continue
            origin, label = base
            address = physical_location(event)
            if not address:
                continue
            try:
                destination = geo.geocode(address, geocoder)
                minutes = route_minutes(origin, destination) if destination else None
            except (DailyOpsError, OSError, ValueError, TypeError):
                continue
            if minutes is None:
                continue
            leave_at = starts - dt.timedelta(minutes=int(minutes) + buffer_min)
        remaining = round((leave_at - now_utc).total_seconds() / 60)
        # A 15–20-minute tick can miss a five-minute departure window.
        # Keep the stable `now` phase eligible through event start; the
        # earlier delta check excludes past events and the state key dedups.
        if remaining > heads_up:
            continue
        local = starts.astimezone(ZoneInfo(cfg.get("timezone") or "UTC")).strftime("%H:%M")
        title = alias_emails(unwrap(str(event.get("summary") or "")).strip() or "(untitled)")[0]
        phase = "now" if remaining <= 0 else "heads"
        revision = event.get("etag") or event.get("updated") or event.get("sequence")
        occurrence = _event_identity(event, iso, revision)
        if matched:
            occurrence = stable_id(occurrence, leave_at.isoformat())
        airport_time = leave_at.astimezone(airport(matched[0][6]) if matched else home).strftime("%H:%M")
        line = (f"✈️ {'LEAVE NOW' if phase == 'now' else f'leave in {remaining}m'} — {title} · airport leave-by {airport_time}" if matched else
                f"🚗 {'LEAVE NOW' if phase == 'now' else f'leave in {remaining}m'} — {title} "
                f"at {local} · {int(minutes)}m drive + {buffer_min}m buffer · from {label}")
        if matched and not matched[0][2]:
            line = f"✈️ airport by {airport_time} — {title} (transfer time unknown)"
        if matched:
            _, _, _, times, off, days, item = matched[0]
            if (days or item.get("moved_day")) and (leave_at, item.get("trip_id")) in said:
                continue  # The calendar has the flight on both days: one departure, one line.
            said.add((leave_at, item.get("trip_id")))
            line += open_points(times, off, days, item, leave_at)
        alerts.append({
            "line": line,
            "key": stable_id(occurrence, phase),
            "occurrence": occurrence,
            "phase": phase,
            "start": iso,
        })
    for at, leave, known, times, off, days, item, _ in watched:
        # The calendar may have only the other day's entry, so nothing in it speaks up for this one.
        first, remaining = min(days or [at]), round((leave - now_utc).total_seconds() / 60)
        if (days or item.get("moved_day")) and (leave, item.get("trip_id")) not in said and remaining <= heads_up and now_utc <= first:
            said.add((leave, item.get("trip_id")))
            phase, clock = "now" if remaining <= 0 else "heads", leave.astimezone(airport(item)).strftime("%H:%M")
            title = f"flight {item['carrier']} {item['number']}"
            occurrence = stable_id("pa-leave-by", title, first.isoformat(), leave.isoformat())
            line = f"✈️ {'LEAVE NOW' if phase == 'now' else f'leave in {remaining}m'} — {title} · airport leave-by {clock}" if known else f"✈️ airport by {clock} — {title} (transfer time unknown)"
            alerts.append({"line": line + open_points(times, off, days, item, leave), "key": stable_id(occurrence, phase), "occurrence": occurrence, "phase": phase, "start": first.isoformat()})
    return alerts


def _names(event, flight):
    from ..trips import names_flight
    return names_flight({"summary": unwrap(str(event.get("summary") or ""))}, flight)


def run_calendar_events(cfg: dict, profile: str | None = None):
    account = (cfg.get("accounts") or {}).get("work")
    if not account:
        raise DailyOpsError("accounts.work is required for leave-by calendar reads")
    return run_calendar(cfg, 1, profile=profile)


def collect_trip(cfg: dict, now_utc: dt.datetime, route_minutes, profile: str | None = None) -> tuple[dict, list[dict], bool, bool]:
    context = trip_context(cfg, now_utc, profile)
    if cfg.get("travel", {}).get("leave_by") is not True:
        return context, [], True, False
    calendar = run_calendar_events(cfg, profile)
    context = dict(context)
    context["calendar_coverage"] = calendar.coverage
    events = calendar.items
    base_data = context.get("base")
    base = None
    if isinstance(base_data, dict) and isinstance(base_data.get("coordinates"), dict):
        point = _valid_point(base_data["coordinates"])
        if point:
            base = (point, base_data.get("label") or "trip base")
    try:
        from .. import trip_watch
        departures = trip_watch.departures(Ledger(profile if profile is not None else profile_root()))
    except Exception:
        departures = ()
    return context, leave_by_alerts(cfg, events, now_utc, route_minutes, base=base, departures=departures), calendar.complete, calendar.truncated


def trip_sections(cfg: dict, now_utc: dt.datetime, route_minutes, profile: str | None = None):
    """Compatibility entrypoint returning only leave-by alerts."""
    return collect_trip(cfg, now_utc, route_minutes, profile)[1]
