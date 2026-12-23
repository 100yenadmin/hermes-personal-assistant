"""Whether a desk row's wake will really ring. HeartBeat answers; nothing is stored, so the answer can't go stale."""
from datetime import datetime, timedelta, timezone

from .context import local_time

AFTER = timedelta(hours=1)  # A wake's own turn gets this long to close or move the row.
PAUSED = {"paused": "paused; pulse resume brings it back", "proposed": "waits for the owner's yes"}
UNCHECKED = "HeartBeat can't be asked here"


def ask(wake_ids):
    """HeartBeat's answer for these wakes, or None when it can't be asked: not loaded, too old, or busy."""
    try:
        from tools.registry import registry
        answer = registry.get_entry("pulse").handler.wake_status(list(wake_ids))
        return answer if isinstance(answer, dict) else None
    except Exception:
        return None


def loaded():
    try:
        from tools.registry import registry
        return registry.get_entry("pulse") is not None
    except Exception:
        return False


def _clock(row, answer, zone, at):
    fields = row["fields"]
    wake, date = fields.get("wake"), fields.get("chase_at")
    if not wake:
        return {"state": "none", "why": "its wake was never confirmed" if fields.get("wake_request") else "no wake was set"}
    if wake not in (answer or {}):
        return {"state": "unchecked", "why": UNCHECKED}
    found = answer[wake]
    if not isinstance(found, dict):
        return {"state": "none", "why": "HeartBeat doesn't know its wake"}
    status, reason = found.get("status"), found.get("reason") or None
    if status == "active":
        due = found.get("due")
        if due and local_time(str(due), zone) > at:
            return {"state": "rings", "due": due, **({"why": reason} if reason else {})}
        return {"state": "waiting", "why": reason or "it is due and waits for its turn"}
    if status in PAUSED:
        return {"state": "paused", "why": PAUSED[status]}
    if status == "done":
        since = at - local_time(str(date), zone)
        if timedelta(0) <= since < AFTER:
            return {"state": "rang"}
        return {"state": "none", "why": "its wake rang, and the row is still open" if since >= AFTER else "its wake rang before this date"}
    return {"state": "none", "why": f"its wake ended: {status}" + (f" ({reason})" if reason else "")}


def clocks(rows, zone, at=None):
    """{row id: clock} for the open, dated desk rows. A clock's state is rings, waiting, paused, rang, none or unchecked."""
    rows = [row for row in rows if row["state"] == "open" and row["fields"].get("desk") is True and row["fields"].get("chase_at")]
    if not rows or not loaded():
        return {}
    at = at or datetime.now(timezone.utc)
    answer = ask({row["fields"]["wake"] for row in rows if row["fields"].get("wake")})
    result = {}
    for row in rows:
        try:
            result[row["action_id"]] = _clock(row, answer, zone, at)
        except (AttributeError, TypeError, ValueError, OverflowError):  # One damaged date must not hide the other rows.
            result[row["action_id"]] = {"state": "unchecked", "why": "its date or HeartBeat's answer can't be read"}
    return result
