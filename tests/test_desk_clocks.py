"""A desk row says whether its wake will ring. HeartBeat is a stand-in with the agreed answer; made-up rows."""
import sys
from types import ModuleType, SimpleNamespace

import pytest

from personal_assistant import desk, desk_clocks

AT = "2026-12-13T11:00:00+00:00"
LATER, PAST, JUST = "2026-12-14T10:00:00+00:00", "2026-12-12T10:00:00+00:00", "2026-12-13T10:30:00+00:00"


@pytest.fixture
def heartbeat(monkeypatch):
    """What HeartBeat knows, by wake id. `entry` is the registered pulse tool."""
    known, asked = {}, []

    def wake_status(ids):
        asked.append(sorted(ids))
        return {wake: known.get(wake) for wake in ids}

    handler = lambda args, **_: "{}"
    handler.wake_status = wake_status
    fake = SimpleNamespace(known=known, asked=asked, handler=handler, entry=SimpleNamespace(handler=handler))
    module = ModuleType("tools.registry")
    module.registry = SimpleNamespace(get_entry=lambda name, **_: fake.entry if name == "pulse" else None)
    monkeypatch.setitem(sys.modules, "tools", ModuleType("tools"))
    monkeypatch.setitem(sys.modules, "tools.registry", module)
    return fake


@pytest.fixture
def call(tmp_path, monkeypatch):
    class Clock(desk_clocks.datetime):
        @classmethod
        def now(cls, zone=None):
            return cls.fromisoformat(AT)
    monkeypatch.setattr(desk_clocks, "datetime", Clock)
    monkeypatch.setattr(desk, "now", lambda: AT)
    return lambda operation, **data: desk.dispatch(tmp_path, {"operation": operation, "data": data})


def promise(call, wake="w1", next_at=LATER):
    row = call("owe", recipient="Ana", deliverable="Send the plan", done_when="Ana has it", trigger="at", next_at=next_at, proof_kind="message_delivered")
    if wake:
        assert call("wake_receipt", action_id=row["action_id"], wake_id=wake, revision=row["wake"]["create"]["revision"])["ok"]
    return row["action_id"]


def page(tmp_path):
    return (tmp_path / "exports/desk/DESK.md").read_text()


FAR = "2026-12-28T10:00:00+00:00"  # 15 days ahead.


@pytest.mark.parametrize(("next_at", "known", "state", "why"), [
    (LATER, {"status": "active", "due": LATER, "reason": ""}, "rings", None),
    (LATER, {"status": "active", "due": "2026-12-14T10:00:00", "reason": None}, "rings", None),
    (JUST, {"status": "active", "due": JUST, "reason": "held_daily_cap"}, "waiting", "held_daily_cap"),
    (PAST, {"status": "active", "due": None, "reason": None}, "waiting", "waits for its turn"),
    (JUST, {"status": "active", "due": None, "running": True}, "running", "its turn is now"),
    (LATER, {"status": "paused", "due": LATER}, "stopped", "paused; pulse resume brings it back"),
    (LATER, {"status": "paused", "due": LATER, "reason": "governor:errors"}, "stopped", "paused (governor:errors)"),
    (LATER, {"status": "paused", "due": LATER, "reason": "command"}, "stopped", "the owner paused it"),
    (LATER, {"status": "paused", "due": LATER, "reason": "session_off"}, "stopped", "HeartBeat is off"),
    (LATER, {"status": "cancelled", "reason": "session_off"}, "stopped", "HeartBeat is off"),
    (LATER, {"status": "paused", "due": LATER, "reason": "setting_off"}, "stopped", "HeartBeat is switched off"),
    (LATER, {"status": "cancelled", "reason": "agent"}, "stopped", "perhaps because the owner asked"),
    (LATER, {"status": "cancelled", "reason": "owner_replied"}, "stopped", "because the owner wrote"),
    (LATER, {"status": "proposed", "due": LATER}, "stopped", "owner's yes"),
    (LATER, {"status": "cancelled", "reason": "command"}, "stopped", "the owner cancelled it"),
    (JUST, {"status": "done"}, "none", "rang, and the row is still open"),
    (PAST, {"status": "done", "reason": "completed"}, "none", "rang, and the row is still open"),
    (PAST, {"status": "done", "reason": "message_held"}, "none", "hasn't been told yet; check what it did"),
    (PAST, {"status": "done", "reason": "unreported"}, "none", "without an answer; check what it did"),
    (LATER, {"status": "cancelled", "reason": "owner_interrupted"}, "stopped", "the owner stopped its turn"),
    (LATER, {"status": "active", "due": LATER, "reason": "session_paused"}, "rings", "session_paused"),
    (LATER, {"status": "active", "due": LATER, "reason": "paused_all"}, "stopped", "HeartBeat is paused"),
    (PAST, {"status": "active", "due": None, "reason": "stale_turn"}, "none", "its turn was lost"),
    (LATER, {"status": "orphaned", "reason": "new_session"}, "none", "old chat (new_session)"),
    (LATER, {"status": "expired"}, "none", "expired"),
    (LATER, {"status": "failed", "reason": "unanswered"}, "none", "failed (unanswered)"),
    (LATER, {"status": "cancelled"}, "none", "cancelled"),
    (LATER, None, "none", "doesn't know its wake"),
    (LATER, {}, "unchecked", "can't be read"),
    (LATER, {"error": "busy"}, "unchecked", "can't be read"),
    (LATER, "busy", "unchecked", "can't be read"),
    (LATER, {"status": "held"}, "unchecked", "can't be read"),
    (LATER, {"status": "active", "due": 1797242400.0}, "unchecked", "can't be read"),
])
def test_each_answer_has_one_meaning(call, heartbeat, next_at, known, state, why):
    identity = promise(call, next_at=next_at)
    heartbeat.known["w1"] = known
    result = call("list")
    clock = result["rows"][0]["clock"]
    assert clock["state"] == state and (why is None and "why" not in clock or why and why in clock["why"])
    assert ("next_step" in result) is (state == "none")
    assert state != "none" or "why says that its wake was never confirmed, look in pulse list first" in result["next_step"]
    assert clock.get("due") == (known["due"] if state == "rings" else None)
    assert ("wake" in call("update", action_id=identity, next_at=next_at)) is (state == "none")


def test_a_date_too_far_ahead_is_no_fault_until_it_comes_near(call, heartbeat, tmp_path, monkeypatch):
    promise(call, wake=None, next_at=FAR)
    result = call("list")
    assert result["rows"][0]["clock"]["state"] == "later" and "next_step" not in result and "CLOCK" not in page(tmp_path)
    monkeypatch.setattr(sys.modules[__name__], "AT", "2026-12-15T11:00:00+00:00")
    assert call("list")["rows"][0]["clock"]["state"] == "none"


def test_a_long_reason_stays_on_one_short_line(call, heartbeat, tmp_path):
    promise(call)
    heartbeat.known["w1"] = {"status": "failed", "reason": "very\nlong " * 9000}
    desk.render_locked(tmp_path, {})
    assert len(page(tmp_path)) < 500 and "(very long very" in page(tmp_path)


def test_repairing_the_clock_keeps_a_report_that_waits_for_its_check(call, heartbeat, monkeypatch):
    handled = []
    monkeypatch.setattr(desk, "mark_handled", lambda root, ids: handled.extend(ids))
    identity = promise(call)
    heartbeat.known["w1"] = {"status": "failed"}
    call("update", action_id=identity, next_at=LATER)
    call("update", action_id=identity, next_at=LATER, deliverable="Send the plan", reason="the wake was gone")
    assert handled == []
    call("update", action_id=identity, next_at=LATER, title="Another title")
    call("update", action_id=identity, next_at=JUST)
    assert handled == [identity, identity]
    call("park", action_id=identity, reason="later", state="optional")
    call("update", action_id=identity, next_at=JUST)  # Taking it up again answers what came in before.
    assert handled == [identity] * 4


def test_heartbeat_is_asked_once_per_call_and_before_the_lock(call, heartbeat, tmp_path, monkeypatch):
    identity = promise(call)
    order, flock = [], desk.fcntl.flock
    monkeypatch.setattr(desk.fcntl, "flock", lambda *args: (order.append("lock"), flock(*args)))
    ask = heartbeat.handler.wake_status
    heartbeat.handler.wake_status = lambda ids: (order.append("ask"), ask(ids))[1]
    call("update", action_id=identity, next_at=LATER)
    assert order == ["ask", "lock"]
    order.clear()
    desk.render_locked(tmp_path, {})
    assert order == ["ask", "lock"]


def test_a_damaged_wake_breaks_nothing(call, heartbeat, tmp_path):
    promise(call), promise(call, "w2")
    row = call("list")["rows"][0]
    desk.Ledger(tmp_path).put("action", row["action_id"], {"wake": ["w1"]})
    heartbeat.known["w2"] = {"status": "active", "due": LATER}
    assert sorted(row["clock"]["state"] for row in call("list")["rows"]) == ["rings", "unchecked"]
    desk.render_locked(tmp_path, {})


def test_a_row_whose_wake_was_never_confirmed_has_no_clock(call, heartbeat, tmp_path):
    identity = promise(call, wake=None)
    assert call("list")["rows"][0]["clock"] == {
        "state": "none", "why": f"its wake was never confirmed; if pulse list shows Desk {identity}, due at the row's date, record that one"}
    assert "NO LIVE CLOCK: its wake was never confirmed" in page(tmp_path)
    heartbeat.known["w1"] = {"status": "active", "due": LATER}
    revision = call("list")["rows"][0]["fields"]["wake_request"]
    call("wake_receipt", action_id=identity, wake_id="w1", revision=revision)
    assert "CLOCK" not in page(tmp_path)


def test_the_page_says_when_its_reminders_were_checked(call, heartbeat, tmp_path):
    heartbeat.known["w1"] = {"status": "active", "due": LATER}
    promise(call)
    assert page(tmp_path).startswith("# Desk\nWritten 2026-12-13 11:00 +0000. Reminders were checked then; pa_desk list checks them now.\n\n## ")
    del heartbeat.handler.wake_status  # A HeartBeat that is too old to answer.
    desk.render_locked(tmp_path, {})
    assert "Reminders were checked" not in page(tmp_path) and "HeartBeat gave no answer about 1 reminder(s)" in page(tmp_path)
    heartbeat.entry = None  # Without HeartBeat there is nothing to say about reminders.
    desk.render_locked(tmp_path, {})
    assert page(tmp_path).startswith("# Desk\nWritten 2026-12-13 11:00 +0000.\n\n## ")


def test_the_page_marks_the_row_at_the_next_refresh(call, heartbeat, tmp_path):
    promise(call)
    heartbeat.known["w1"] = {"status": "active", "due": LATER}
    desk.render_locked(tmp_path, {})
    assert "CLOCK" not in page(tmp_path)
    heartbeat.known["w1"] = {"status": "failed", "reason": "daily\nmessage cap"}
    desk.render_locked(tmp_path, {})
    assert "NO LIVE CLOCK: its wake failed (daily message cap)\n" in page(tmp_path)
    heartbeat.known["w1"] = {"status": "paused"}
    desk.render_locked(tmp_path, {})
    assert "CLOCK STOPPED: paused" in page(tmp_path)


@pytest.mark.parametrize("break_it", ["old", "raises", "empty", "wrong"])
def test_no_answer_never_reads_as_covered_or_as_lost(call, heartbeat, tmp_path, break_it):
    promise(call)
    if break_it == "old":
        del heartbeat.handler.wake_status
    else:
        heartbeat.handler.wake_status = {"raises": lambda ids: 1 / 0, "empty": lambda ids: {}, "wrong": lambda ids: [1]}[break_it]
    result = call("list")
    assert result["rows"][0]["clock"]["state"] == "unchecked" and "next_step" not in result
    desk.render_locked(tmp_path, {})
    assert "CLOCK" not in page(tmp_path)


def test_without_heartbeat_the_desk_says_nothing_about_clocks(call, heartbeat, tmp_path):
    promise(call, wake=None)
    heartbeat.entry = None
    assert "clock" not in call("list")["rows"][0]
    desk.render_locked(tmp_path, {})
    assert "CLOCK" not in page(tmp_path)


def test_the_same_date_gives_a_new_wake_only_when_the_old_one_is_gone(call, heartbeat):
    identity = promise(call)
    for known in ({"status": "active", "due": LATER}, {"status": "paused"}):
        heartbeat.known["w1"] = known
        assert "wake" not in call("update", action_id=identity, next_at=LATER)
    heartbeat.known["w1"] = {"status": "orphaned"}
    again = call("update", action_id=identity, next_at=LATER)
    assert again["wake"]["create"]["trigger"]["at"] == LATER and again["wake"]["cancel"] is None
    assert again["fields"]["last_wake"] == "w1"  # /pulse resume can bring an orphaned wake back.
    heartbeat.known["w2"] = {"status": "active", "due": LATER}
    assert call("wake_receipt", action_id=identity, wake_id="w2", revision=again["wake"]["create"]["revision"])["ok"]
    assert call("list")["rows"][0]["clock"]["state"] == "rings"


def test_only_open_desk_rows_are_asked_about_once_together(call, heartbeat, tmp_path):
    promise(call, "w1"), promise(call, "w2")
    call("park", action_id=promise(call, "w3"), reason="later", state="optional")
    desk.Ledger(tmp_path).put("action", "old:loop", {"loop_kind": "waiting_on_them", "chase_at": LATER, "title": "An older loop"}, action_type="commitment", status="open")
    heartbeat.asked.clear()
    rows = call("list", state="all")["rows"]
    assert heartbeat.asked == [["w1", "w2"]]
    assert sum("clock" in row for row in rows) == 2 and len(rows) == 4


def test_ready_rows_carry_their_clock_too(call, heartbeat):
    row = call("task", recipient="Eva", deliverable="Tidy up", done_when="It is tidy", trigger="at", next_at=LATER, proof_kind="artifact")
    call("wake_receipt", action_id=row["action_id"], wake_id="w1", revision=row["wake"]["create"]["revision"])
    assert call("list", state="ready")["rows"][0]["clock"]["state"] == "none"


def test_a_damaged_answer_hides_no_other_row(call, heartbeat):
    promise(call, "w1"), promise(call, "w2")
    heartbeat.known.update(w1={"status": "active", "due": "soon"}, w2={"status": "active", "due": LATER})
    assert sorted(row["clock"]["state"] for row in call("list")["rows"]) == ["rings", "unchecked"]


def test_an_update_that_sets_no_reminder_says_so(call, heartbeat):
    identity = promise(call)
    heartbeat.known["w1"] = {"status": "cancelled", "reason": "agent"}
    same = call("update", action_id=identity, next_at=LATER)
    assert "wake" not in same and same["clock"]["state"] == "stopped" and "No new reminder was set" in same["next_step"]
    assert call("park", action_id=identity, next_at=LATER, reason="Same day")["next_step"] == same["next_step"]
    assert "clock" not in call("update", action_id=identity, title="The plan")
    assert call("park", action_id=identity, state="optional", reason="The owner wants it back")["ok"]
    assert "clock" not in (again := call("update", action_id=identity, next_at=LATER)) and again["wake"]["create"]
    heartbeat.known["w1"] = {"status": "active", "due": LATER}
    other = promise(call)
    assert "next_step" not in (fine := call("update", action_id=other, next_at=LATER)) and fine["clock"]["state"] == "rings"


def test_park_with_the_same_date_replaces_a_lost_reminder_too(call, heartbeat):
    identity = promise(call)
    heartbeat.known["w1"] = {"status": "failed", "reason": "unanswered"}
    assert call("park", action_id=identity, next_at=LATER, reason="Same day")["wake"]["cancel"] is None


def test_a_reminder_the_owner_cancelled_comes_back_through_park(call, heartbeat):
    identity = promise(call)
    heartbeat.known["w1"] = {"status": "cancelled", "reason": "command"}
    assert "wake" not in call("update", action_id=identity, next_at=LATER)
    call("park", action_id=identity, reason="the owner cancelled the reminder", state="optional")
    assert call("update", action_id=identity, next_at=LATER)["wake"]["create"]["trigger"]["at"] == LATER
