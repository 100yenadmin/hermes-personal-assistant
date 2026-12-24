"""Whether a desk row's wake will really ring. HeartBeat answers; nothing is stored, so the answer can't go stale."""
from datetime import datetime, timedelta, timezone

from .context import local_time

HORIZON = timedelta(days=14)  # HeartBeat refuses an agent's own wake from here on.
ENDED = {"done": "its wake rang, and the row is still open", "expired": "its wake expired", "failed": "its wake failed",
         "orphaned": "its wake ended with the old chat", "cancelled": "its wake was cancelled"}
DONE = {"message_held": "its turn ended with a result that the owner hasn't been told yet; check what it did",  # It can also be "blocked".
        "unreported": "its turn ended without an answer; check what it did"}
OFF = "HeartBeat is off in its chat"
STOPPED = {  # Someone ended or paused it on purpose, so a new wake needs a word from the owner.
    ("paused", "command"): "the owner paused it", ("cancelled", "command"): "the owner cancelled it",
    ("cancelled", "owner_interrupted"): "the owner stopped its turn",
    ("cancelled", "agent"): "an assistant cancelled it, perhaps because the owner asked", ("cancelled", "owner_replied"): "it ended because the owner wrote, whatever they wrote",
    ("paused", "session_off"): OFF, ("cancelled", "session_off"): OFF, ("paused", "setting_off"): "HeartBeat is switched off"}


def _pulse():
    from tools.registry import registry
    return registry.get_entry("pulse")


def ask(wake_ids):
    """HeartBeat's answer for these wakes: {} when it gives none, None when HeartBeat isn't loaded here. Ask before taking a lock."""
    try:
        pulse = _pulse()
    except Exception:
        return None
    if pulse is None:
        return None
    try:
        answer = pulse.handler.wake_status(sorted({wake for wake in wake_ids if isinstance(wake, str) and wake}))
        return answer if isinstance(answer, dict) else {}
    except Exception:  # Too old, or busy.
        return {}


def _clock(identity, fields, answer, zone, at):
    wake, date = fields.get("wake"), local_time(fields["chase_at"], zone)
    if not wake:
        if date - at >= HORIZON:
            return {"state": "later", "why": "HeartBeat takes a wake at most 14 days ahead; set it when the date is closer"}
        if fields.get("wake_request"):
            return {"state": "none", "why": f"its wake was never confirmed; if pulse list shows Desk {identity}, due at the row's date, record that one"}
        return {"state": "none", "why": "no wake was set"}
    if not isinstance(wake, str) or wake not in answer:
        return {"state": "unchecked", "why": "HeartBeat gave no answer"}
    found = answer[wake]
    if found is None:
        return {"state": "none", "why": "HeartBeat doesn't know its wake"}
    status, reason = found.get("status"), " ".join(str(found.get("reason") or "").split())[:80]
    if (status, reason) == ("active", "paused_all"):
        return {"state": "stopped", "why": "HeartBeat is paused"}
    if (status, reason) == ("active", "stale_turn"):
        return {"state": "none", "why": "its turn was lost"}
    if status == "active":
        due = found.get("due")
        if found.get("running"):
            return {"state": "running", "why": "its turn is now; close the row or give it a new date"}
        if due and local_time(due, zone) > at:
            return {"state": "rings", "due": due, **({"why": reason} if reason else {})}
        return {"state": "waiting", "why": reason or "it is due and waits for its turn"}
    if (status, reason) in STOPPED:
        return {"state": "stopped", "why": STOPPED[status, reason]}
    if status == "proposed":
        return {"state": "stopped", "why": "it waits for the owner's yes"}
    if status == "paused":
        return {"state": "stopped", "why": f"paused{f' ({reason})' if reason else ''}; pulse resume brings it back"}
    if status == "done" and reason in DONE:
        return {"state": "none", "why": DONE[reason]}
    if status in ENDED:
        return {"state": "none", "why": ENDED[status] + (f" ({reason})" if reason and status != "done" else "")}
    return {"state": "unchecked", "why": "HeartBeat's answer can't be read"}


def clocks(rows, answer, zone, at=None):
    """{row id: clock} for the open, dated desk rows. The states: rings, waiting, running, later, stopped, none, unchecked."""
    if answer is None:
        return {}
    at, result = at or datetime.now(timezone.utc), {}
    for row in rows:
        fields = row["fields"]
        if row["state"] == "open" and fields.get("desk") is True and fields.get("chase_at"):
            try:
                result[row["action_id"]] = _clock(row["action_id"], fields, answer, zone, at)
            except (AttributeError, TypeError, ValueError, OverflowError):  # One damaged row must not hide the others.
                result[row["action_id"]] = {"state": "unchecked", "why": "its date or HeartBeat's answer can't be read"}
    return result
