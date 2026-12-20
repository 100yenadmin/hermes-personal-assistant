"""Owner-turn evidence and ledger limits for standing Grab approvals."""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import re
from threading import Lock
from time import monotonic_ns
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .state import now

OPERATIONS = {"grab_food": "new_order", "grab_ride": "new_ride"}
LIMITS = {"category", "currency", "max_total", "daily_cap", "ride_classes",
          "max_distance_km", "delivery_speed", "requires_offers_checked"}

_lock = Lock()
_messages = {}
_in_progress = {}
_turn = 0


def begin_turn(session_id):
    global _turn
    if isinstance(session_id, str) and session_id.strip():
        with _lock:
            _messages.pop(session_id, None)
            _turn = max(_turn + 1, monotonic_ns())
            _in_progress[session_id] = _turn
            return _turn


def finish_turn(session_id, turn, entry=None):
    if turn is not None:
        with _lock:
            # A newer hook call may have already cleared this session.
            if _in_progress.get(session_id) == turn:
                del _in_progress[session_id]
                if entry is not None:
                    _messages[session_id] = {**entry, "turn": turn}


def consume(session_id):
    if isinstance(session_id, str):
        with _lock:
            return _messages.pop(session_id, None)


def _ensure_schema(ledger):
    with ledger.connect() as conn:
        conn.executescript("""
            create table if not exists pa_standing_approvals (
                approval_id text primary key, category text not null,
                status text not null, currency text not null, max_total text not null,
                daily_cap integer not null default 3, ride_classes_json text, max_distance_km text,
                delivery_speed text, requires_offers_checked integer not null,
                quote text not null, owner_platform text not null, owner_sender_id text not null,
                created_at text not null, activated_at text, revoked_at text,
                pending_turn integer not null, pending_until text not null
            );
            create table if not exists pa_standing_approval_uses (
                approval_id text not null, action_id text not null unique,
                used_at text not null, local_day text not null, total text not null,
                currency text not null
            );
        """)


def _normalized(text):
    return " ".join(text.split()) if isinstance(text, str) else ""


def _match_message(entry, text):
    normalized = _normalized(text).casefold()
    return entry and normalized and normalized in _normalized(entry["text"]).casefold()


def _decimal(value, name):
    try:
        if isinstance(value, str) and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
            amount = Decimal(value)
            if amount >= 0:
                return amount
    except InvalidOperation:
        pass
    raise ValueError(f"{name} must be a nonnegative decimal string")


def _classes(value):
    if not isinstance(value, list) or not value or any(not _normalized(item) for item in value):
        raise ValueError("ride_classes must be a non-empty list of class names")
    return sorted(set(value))


def _category(value):
    if not isinstance(value, str) or value not in OPERATIONS:
        raise ValueError("category must be grab_food or grab_ride")
    return value


def _limits(data):
    category = _category(data.get("category"))
    currency = data.get("currency")
    if not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("currency must be an uppercase three-letter code")
    cap = data.get("daily_cap", 3)
    if type(cap) is not int or not 1 <= cap <= 20:
        raise ValueError("daily_cap must be an integer from 1 to 20")
    limits = {"category": category, "currency": currency,
              "max_total": format(_decimal(data.get("max_total"), "max_total"), "f"), "daily_cap": cap,
              "ride_classes_json": None, "max_distance_km": None, "delivery_speed": None,
              "requires_offers_checked": 0}
    offers = data.get("requires_offers_checked", False)
    if type(offers) is not bool:
        raise ValueError("requires_offers_checked must be a boolean")
    if category == "grab_ride":
        if "delivery_speed" in data or offers:
            raise ValueError("delivery conditions apply to food only")
        limits["ride_classes_json"] = json.dumps(_classes(data.get("ride_classes")))
        limits["max_distance_km"] = format(_decimal(data.get("max_distance_km"), "max_distance_km"), "f")
    else:
        if {"ride_classes", "max_distance_km"} & data.keys():
            raise ValueError("ride conditions apply to rides only")
        speed = data.get("delivery_speed")
        if speed is not None and not _normalized(speed):
            raise ValueError("delivery_speed must be non-empty text")
        limits.update(delivery_speed=speed, requires_offers_checked=int(offers))
    return limits


def _same_limits(row, limits):
    for key, value in limits.items():
        stored = row[key]
        if key in {"max_total", "max_distance_km"} and value is not None and stored is not None:
            if Decimal(stored) != Decimal(value):
                return False
        elif stored != value:
            return False
    return True


def _readback(row):
    ride = row["category"] == "grab_ride"
    terms = [f"up to {Decimal(row['max_total']):f} {row['currency']} each", f"{row['daily_cap']} per local day"]
    if ride:
        terms += [f"classes {', '.join(json.loads(row['ride_classes_json']))}",
                  f"up to {Decimal(row['max_distance_km']):f} km"]
    else:
        terms += [f"delivery speed {row['delivery_speed']}" if row["delivery_speed"] else "any delivery speed",
                  "offers must be checked" if row["requires_offers_checked"] else "no offer check required"]
    return f"Allow new Grab {'rides' if ride else 'orders'} without asking (" + ", ".join(terms) + ")."


def _record(conn, data, entry, stamp):
    limits = _limits(data)
    quote = data.get("quote")
    if not _match_message(entry, quote) or len(quote) > 500:
        raise ValueError("quote must come from the owner's message in this turn")
    owner = (entry["platform"], entry["sender_id"])
    for row in conn.execute(
        """select * from pa_standing_approvals where category=? and status='pending'
           and owner_platform=? and owner_sender_id=?""", (limits["category"], *owner)
    ):
        if _same_limits(row, limits):
            return {**dict(row), "readback": _readback(row)}
    row = {**limits, "approval_id": uuid4().hex, "status": "pending", "quote": quote,
           "owner_platform": owner[0], "owner_sender_id": owner[1], "created_at": stamp,
           "activated_at": None, "revoked_at": None, "pending_turn": entry["turn"],
           "pending_until": (datetime.fromisoformat(stamp) + timedelta(hours=1)).isoformat()}
    columns = ", ".join(row)
    placeholders = ", ".join("?" for _ in row)
    conn.execute(f"insert into pa_standing_approvals ({columns}) values ({placeholders})", tuple(row.values()))
    return {**row, "readback": _readback(row)}


def _lookup(conn, approval_id):
    if not _normalized(approval_id):
        raise ValueError("approval_id is required")
    return conn.execute("select * from pa_standing_approvals where approval_id=?", (approval_id,)).fetchone()


def _activate(conn, data, entry, stamp):
    row = _lookup(conn, data.get("approval_id"))
    if not row or row["status"] != "pending":
        raise ValueError("approval is not pending or has expired")
    if (not _match_message(entry, data.get("confirmation")) or entry["turn"] <= row["pending_turn"]
            or (entry["platform"], entry["sender_id"]) != (row["owner_platform"], row["owner_sender_id"])):
        raise ValueError("confirmation must come from the owner in a later turn")
    conn.execute("update pa_standing_approvals set status='superseded' where category=? and status='active'",
                 (row["category"],))
    conn.execute("update pa_standing_approvals set status='active', activated_at=? where approval_id=?",
                 (stamp, row["approval_id"]))
    return {**dict(row), "status": "active", "activated_at": stamp}


def _local_day(conn, stamp):
    from .automation import rule_timezone

    row = conn.execute("select fields_json from actions where action_id='pa:preferences'").fetchone()
    zone = rule_timezone({}, json.loads(row["fields_json"]) if row else {}) or "UTC"
    try:
        timezone = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, TypeError, ValueError):
        timezone = ZoneInfo("UTC")
    return datetime.fromisoformat(stamp).astimezone(timezone).date().isoformat()


def _usage(conn, approval_id, day):
    return dict(conn.execute(
        """select count(case when local_day=? then 1 end) as uses_today, max(used_at) as last_used_at
           from pa_standing_approval_uses where approval_id=?""", (day, approval_id)
    ).fetchone())


def dispatch(ledger, data, session_id):
    action = data.get("action")
    allowed = {"record": LIMITS | {"quote"}, "activate": {"approval_id", "confirmation"},
               "revoke": {"approval_id", "category"}, "list": set()}
    if not isinstance(action, str) or action not in allowed:
        raise ValueError("unknown standing approval action")
    if data.keys() - allowed[action] - {"action"}:
        raise ValueError("unknown standing approval condition or argument")
    _ensure_schema(ledger)
    with ledger.connect() as conn:
        conn.execute("begin immediate")
        stamp = now()
        conn.execute("update pa_standing_approvals set status='expired' where status='pending' and pending_until<?",
                     (stamp,))
        if action in {"record", "activate"}:
            with _lock:
                entry = _messages.get(session_id) if isinstance(session_id, str) else None
                if action == "record":
                    result = _record(conn, data, entry, stamp)
                else:
                    result = _activate(conn, data, entry, stamp)
                # Consume the message only once the ledger write has succeeded.
                conn.commit()
                del _messages[session_id]
                return result
        if action == "revoke":
            if ("approval_id" in data) == ("category" in data):
                raise ValueError("provide either approval_id or category")
            if "approval_id" in data:
                row = _lookup(conn, data["approval_id"])
                if not row:
                    raise ValueError("unknown standing approval")
                key, value = "approval_id", row["approval_id"]
            else:
                key, value = "category", _category(data["category"])
            rows = conn.execute(
                f"""update pa_standing_approvals set status='revoked', revoked_at=?
                    where {key}=? and status in ('active','pending') returning *""", (stamp, value)
            ).fetchall()
            return [dict(row) for row in rows]
        day = _local_day(conn, stamp)
        return [{**dict(row), **_usage(conn, row["approval_id"], day)}
                for row in conn.execute("select * from pa_standing_approvals order by created_at, approval_id")]


def require_active(conn, approval_id):
    row = _lookup(conn, approval_id)
    if not row or row["status"] != "active":
        raise ValueError("approval revoked; ask the owner")
    return row


def authorize(conn, approval_id, action_id, summary, stamp):
    row = require_active(conn, approval_id)
    category = row["category"]
    if str(summary.get("provider", "")).casefold() != "grab":
        raise ValueError("standing approvals are for Grab only")
    if summary.get("category") != category:
        raise ValueError("approval category does not match")
    if summary.get("operation") != OPERATIONS[category]:
        raise ValueError("approval covers new rides or orders only")
    if summary.get("currency") != row["currency"]:
        raise ValueError("approval currency does not match")
    total = _decimal(summary.get("total"), "total")
    if total > Decimal(row["max_total"]):
        raise ValueError("total exceeds the approval limit")
    if category == "grab_ride":
        if not set(_classes(summary.get("ride_classes"))) <= set(json.loads(row["ride_classes_json"])):
            raise ValueError("ride class is outside the approval")
        if _decimal(summary.get("distance_km"), "distance_km") > Decimal(row["max_distance_km"]):
            raise ValueError("distance exceeds the approval limit")
    else:
        if row["delivery_speed"] and summary.get("delivery_speed") != row["delivery_speed"]:
            raise ValueError("delivery speed does not match the approval")
        if row["requires_offers_checked"] and summary.get("offers_checked") is not True:
            raise ValueError("offers must be checked")
    day = _local_day(conn, stamp)
    used = _usage(conn, approval_id, day)["uses_today"]
    if used >= row["daily_cap"]:
        raise ValueError("approval daily cap reached")
    for action in conn.execute(
        """select action_id, status, fields_json from actions where action_id<>? and action_type='transaction'
           and status in ('authorized','submitting','unknown')""", (action_id,)
    ):
        material = json.loads(action["fields_json"]).get("material_summary") or {}
        if material.get("category") == category:
            raise ValueError(f"another action in this category is in flight: {action['action_id']} ({action['status']})")
    inserted = conn.execute(
        "insert into pa_standing_approval_uses values (?,?,?,?,?,?) on conflict(action_id) do nothing",
        (approval_id, action_id, stamp, day, format(total, "f"), row["currency"]),
    )
    if inserted.rowcount != 1:
        raise ValueError("action already used a standing approval; ask the owner")
    return {key: row[key] for key in ("approval_id", "max_total", "currency", "daily_cap")} | {"uses_today": used + 1}
