"""Read-only timezone evidence from recorded flights and the owner's home zone."""
import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .trip_facts import SCHEDULE, _time, facts


def _zone(value):
    try:
        return ZoneInfo(value) if isinstance(value, str) else None
    except (ValueError, ZoneInfoNotFoundError):
        return None


def _hermes_zone():
    """The Hermes timezone the owner configured (HERMES_TIMEZONE or config `timezone`); None when unset (server-local) or unavailable."""
    try:
        # get_timezone() is on every supported Hermes; get_timezone_name() is not (6e2b8e0 lacks it).
        from hermes_time import get_timezone
        return _zone(getattr(get_timezone(), "key", None))
    except Exception:
        return None


def timezone_check(ledger, moment) -> dict | None:
    """Suggest a zone only when nearby evidence disagrees with the stored clock."""
    moment = moment.astimezone(dt.timezone.utc)
    prefs = (ledger.get("action", "pa:preferences") or {}).get("fields", {})
    stored, home = _zone(prefs.get("timezone")), _zone(prefs.get("home_timezone"))
    segments = []
    for action in ledger.list("action"):
        if not action["action_id"].startswith("pa:trip-facts:"):
            continue
        fields = action.get("fields", {})
        raw = fields.get("segments") if isinstance(fields, dict) else None
        if isinstance(raw, list) and all(isinstance(seg, dict) for seg in raw):
            raw = facts(ledger, action["action_id"].removeprefix("pa:trip-facts:"))["segments"] if raw else raw
        for seg in raw if isinstance(raw, list) else []:
            if not isinstance(seg, dict) or seg.get("status") == "cancelled" or seg.get("source") == "simulated":
                continue
            try:
                if any(not isinstance(seg.get(k), str) or not seg[k] for k in (*SCHEDULE, "segment_id")):
                    continue
                origin, destination = _zone(seg["origin_timezone"]), _zone(seg["destination_timezone"])
                departure = _time(seg.get("estimated_departure", seg["scheduled_departure"]))
                if "estimated_arrival" in seg:
                    arrival = _time(seg["estimated_arrival"])
                else:  # A delay with no new arrival time moves the arrival by the same amount.
                    arrival = _time(seg["scheduled_arrival"]) + (departure - _time(seg["scheduled_departure"]))
                if origin is None or destination is None or arrival < departure:
                    continue
            except (ValueError, TypeError, AttributeError, OverflowError):
                continue
            segments.append((seg, departure, arrival, origin, destination))
    if any(departure <= moment < arrival for _, departure, arrival, _, _ in segments):
        return None
    landed = max((s for s in segments if s[2] <= moment), key=lambda s: s[2], default=None)
    if landed and landed[0].get("status") == "diverted":
        landed = None  # It did not reach its planned destination, and the owner has left the earlier stop too.
    if landed and any(s is not landed and landed[2] <= s[1] <= landed[2] + dt.timedelta(hours=24)
                      and s[1] > moment and (s[0]["origin"] == landed[0]["destination"]
                      or s[3] == landed[4]) for s in segments):
        return None  # Still between connecting legs; do not adopt the stopover's clock.
    departing = min((s for s in segments if s[1] > moment), key=lambda s: s[1], default=None)
    candidates = []
    for kind, segment, index in (("landed", landed, 2), ("departing", departing, 1)):
        if segment:
            distance = abs(moment - segment[index])
            if distance <= dt.timedelta(days=30):
                candidates.append((distance, kind, segment))
    if candidates:
        _, kind, (seg, departure, arrival, origin, destination) = min(candidates, key=lambda s: s[0])
        zone = destination if kind == "landed" else origin
        at, airport = (arrival, seg["destination"]) if kind == "landed" else (departure, seg["origin"])
        key = kind + ":" + seg["segment_id"]
        evidence = {"kind": kind, "segment_id": seg["segment_id"], "flight": seg["carrier"] + seg["number"],
                    "airport": airport, "at": at.astimezone(zone).isoformat()}
    elif (hermes := _hermes_zone()):
        zone, key, evidence = hermes, "hermes:" + str(hermes), {"kind": "hermes_setting"}
    elif home:
        zone, key, evidence = home, "home:" + str(home), {"kind": "home"}
    else:
        return None
    if (stored and moment.astimezone(stored).utcoffset() == moment.astimezone(zone).utcoffset()
            or prefs.get("timezone_kept") == key):
        return None
    return {"radar_kind": "timezone_check", "action_id": "pa:preferences",
            "stored": str(stored) if stored else None, "suggested": str(zone),
            "evidence": evidence, "evidence_key": key, "surfaced": True,
            # Switch without asking only on a confirmed, fresh landing: a past arrival time alone is not proof the
            # owner flew, and older evidence may predate the owner's own correction.
            "switch": (evidence["kind"] == "landed" and seg.get("status") == "landed"
                       and moment - arrival <= dt.timedelta(hours=48))}
