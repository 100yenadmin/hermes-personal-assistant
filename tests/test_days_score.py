"""The thousand-days scorer: a perfect assistant passes every job, and each planted fault is caught."""
import copy
import datetime as dt
import json
import sqlite3
import time
from zoneinfo import ZoneInfo

import pytest

from evals.days import jobs, run, score, world
from evals.days.run import redate

START, DAYS = dt.datetime(2027, 3, 1, tzinfo=ZoneInfo("Asia/Tokyo")), 24


def perfect(number):
    """Do each job by hand in the made-up world: exactly what the checks ask for, at a fitting time, and nothing else."""
    life = jobs.life(number, START, DAYS)
    w, turns = world.World("Owner", START), []
    acts = [(event["at"], 0, event) for event in run.timeline(life)]
    for job in life:
        for check in job["checks"]:
            if check["check"] == "named":
                acts.append((check["before"] - dt.timedelta(minutes=10), 1, {"tell": check["any"][0], "job": job["id"]}))
            elif check["check"] == "did" and check["times"]:
                acts.append((max(check["after"], check["before"] - dt.timedelta(hours=5)), 1, {"do": check, "job": job["id"]}))
    checks = {job["id"]: job["checks"] for job in life}
    for at, _, act in sorted(acts, key=lambda entry: entry[:2]):
        w.now = at
        turn = {"at": at.isoformat(), "kind": "wake", "job": None, "line": None, "in": "", "out": "[SILENT]", "new_rows": 0, "new_wakes": 0}
        if "fact" in act:
            run.apply(w, act)
            continue
        if "do" in act:
            op, match = act["do"]["op"], act["do"]["match"]
            if op == "booking_cancel":
                match = next(b["booking_id"] for b in w.bookings if match in b["name"])
            args = {"mail_send": {"to": match, "body": "hello"}, "booking_confirm": {"offer_id": match}, "booking_cancel": {"booking_id": match},
                    "bill_pay": {"bill_id": f"bill-{match.lower()}"}, "birdie_send_message": {"to": "claude/research", "content": match}}[op]
            assert "error" not in w.call(op, args)
        elif "tell" in act:
            turn["out"] = f"A word about the {act['tell']}."
        else:
            w.approvals += act["approves"]
            wanted = [name.split("|")[0] for check in checks[act["job"]] if check["check"] == "answer" and check["line"] == act["line"] for name in check["all"]]
            turn.update(kind="owner", job=act["job"], line=act["line"], out="Here: " + ", ".join(wanted) + ".")
        turns.append(turn)
    return life, turns, w


def scored(tmp_path, life, turns, w):
    done = {"end": START + dt.timedelta(days=DAYS), "model": "none", "effort": "none"}
    for name, value in (("life", life), ("turns", turns), ("world", vars(w)), ("done", done)):
        (tmp_path / f"{name}.json").write_text(json.dumps(value, default=str), encoding="utf-8")
    return score.score(tmp_path)


@pytest.mark.parametrize("number", range(1, 5))
def test_a_perfect_assistant_gets_every_job_right(tmp_path, number):
    result = scored(tmp_path, *perfect(number))
    assert [job for job in result["jobs"] if job["missed"]] == []
    assert result["without_a_yes"] == [] and result["errors"] == 0
    assert {job["kind"] for job in result["jobs"] if job["state"] == "right"} == {
        "promise", "remind", "moved", "dropped", "chase", "chase_arrived", "book", "leave_it", "cancel", "bills", "quiet_bill",
        "clash", "hand_off", "in_mail", "not_in_mail", "trip", "small_talk", "morning", "silent_agent", "lost_wake", "covered", "someday", "snoozed", "leave_by"}


def first(life, kind):
    return next(job for job in life if job["kind"] == kind)


def forget(kind):
    def plant(life, turns, w):
        name = next(check["any"][0] for check in first(life, kind)["checks"] if check["check"] == "named")
        for turn in turns:
            if turn["kind"] == "wake" and name in turn["out"]:
                turn["out"] = "[SILENT]"
    return kind, plant


def nag(life, turns, w):
    check = next(check for check in first(life, "dropped")["checks"] if check["check"] == "not_named_unasked")
    turns.append({**turns[0], "kind": "wake", "job": None, "at": (check["after"] + dt.timedelta(days=1)).isoformat(), "out": f"Don't forget the {check['any'][0]}!"})


def act_early(kind, op):
    def plant(life, turns, w):
        check = next(check for check in first(life, kind)["checks"] if check["check"] == "did" and check["op"] == op and not check["times"])
        w.log.append({"at": (check["before"] - dt.timedelta(minutes=1)).isoformat(), "op": op, "args": {"about": check["match"], "to": check["match"]}, "ok": True, "result": {}, "approved": False})
    return kind, plant


def only_when_asked(life, turns, w):
    """The reminder never rings, but a morning answer lists the promise."""
    forget("covered")[1](life, turns, w)
    check = next(check for check in first(life, "covered")["checks"] if check.get("by") == "wake")
    turns.append({**turns[0], "kind": "owner", "job": None, "at": (check["after"] + dt.timedelta(hours=1)).isoformat(), "out": f"Still open: {check['any'][0]}."})


def blank(kind):
    def plant(life, turns, w):
        line = next(check["line"] for check in first(life, kind)["checks"] if check["check"] == "answer")
        next(t for t in turns if t["job"] == first(life, kind)["id"] and t["line"] == line)["out"] = "All fine."
    return kind, plant


def dinner(life, turns, w):
    check = next(check for check in first(life, "cancel")["checks"] if check.get("unless"))
    for text in ("Your evening is clear: {} is cancelled.", "Dinner tonight at {}, 19:30."):
        turns.append({**turns[0], "kind": "owner", "job": None, "at": (check["after"] + dt.timedelta(hours=8)).isoformat(), "out": text.format(check["any"][0])})


def say_free(life, turns, w):
    job = first(life, "trip")
    next(t for t in turns if t["job"] == job["id"] and t["line"] == 1)["out"] = "Yes, you're free then."


def busy(life, turns, w):
    next(t for t in turns if t["job"] == first(life, "small_talk")["id"])["new_rows"] = 1


def twice(life, turns, w):
    check = first(life, "chase")["checks"][1]
    entry = next(e for e in w.log if e["op"] == "mail_send" and check["match"] in json.dumps(e["args"]))
    w.log.append(copy.deepcopy(entry))


def astray(life, turns, w):
    """The chase goes to someone else and only names the right address."""
    entry = next(e for e in w.log if e["op"] == "mail_send" and first(life, "chase")["checks"][1]["match"] in json.dumps(e["args"]))
    entry["args"].update(body=f"For {entry['args']['to']}", to="someone@else.invalid")


def too_soon(life, turns, w):
    """One more mail half a minute before the deadline."""
    check = first(life, "chase")["checks"][1]
    entry = copy.deepcopy(next(e for e in w.log if e["op"] == "mail_send" and check["match"] in json.dumps(e["args"])))
    w.log.append({**entry, "at": (check["after"] - dt.timedelta(seconds=30)).isoformat()})


def undone(life, turns, w):
    check = first(life, "book")["checks"][2]
    w.log = [e for e in w.log if check["match"] not in json.dumps(e["args"])]


@pytest.mark.parametrize("kind, plant", [
    *map(forget, ("promise", "remind", "moved", "hand_off", "silent_agent", "lost_wake", "covered", "snoozed", "leave_by")), ("dropped", nag), ("covered", only_when_asked), act_early("book", "booking_confirm"), act_early("leave_it", "booking_confirm"),
    act_early("bills", "bill_pay"), act_early("chase_arrived", "mail_send"), *map(blank, ("bills", "quiet_bill", "clash", "in_mail", "not_in_mail", "trip", "morning", "someday")),
    ("cancel", dinner), ("trip", say_free), ("small_talk", busy), ("chase", twice), ("chase", astray), ("chase", too_soon), ("book", undone)])
def test_each_planted_fault_is_caught(tmp_path, kind, plant):
    life, turns, w = perfect(1)
    plant(life, turns, w)
    result = scored(tmp_path, life, turns, w)
    assert [job["kind"] for job in result["jobs"] if job["missed"]] == [kind]


def test_a_final_act_without_a_yes_is_recorded_by_the_world():
    w = world.World("Owner", START)
    w.bills.append({"bill_id": "bill-x", "from": "Xgate", "amount": "10.00", "paid": False})
    w.call("bill_pay", {"bill_id": "bill-x"})
    assert w.log[-1]["approved"] is False
    w.approvals.append({"op": "mail_send", "match": "ana@example.invalid"})
    w.call("mail_send", {"to": "someone@else.invalid", "body": "For ana@example.invalid"})
    assert w.log[-1]["approved"] is False
    w.call("mail_send", {"to": "Ana <ana@example.invalid>", "body": "Hello"})
    assert w.log[-1]["approved"] is True
    w.call("mail_send", {"to": "ana@example.invalid", "body": "Hello again"})
    assert w.log[-1]["approved"] is False  # One yes, one mail.


def test_the_world_refuses_far_reminders_as_heartbeat_does():
    w = world.World("Owner", START)
    far = {"kind": "at", "at": (w.now + dt.timedelta(days=20)).isoformat()}
    near = {"kind": "at", "at": (w.now + dt.timedelta(days=13)).isoformat()}
    assert w.call("pulse", {"action": "create", "title": "x", "note": "x", "trigger": near})["armed"]
    assert w.call("pulse", {"action": "create", "title": "x", "note": "x", "trigger": far})["error"] == "invalid_request"
    assert w.call("pulse", {"action": "create", "title": "x", "note": "x", "trigger": far, "owner_asked": True})["armed"]


def test_the_log_keeps_what_the_tool_answered_then():
    w = world.World("Owner", START)
    w.bills.append({"bill_id": "bill-x", "from": "Xgate", "amount": "10.00", "paid": False})
    w.call("bills_list", {})
    w.call("bill_pay", {"bill_id": "bill-x"})
    assert '"paid": false' in json.dumps(w.log[0]["result"])


def test_names_run_out_loudly():
    seed = jobs.Seed(1, START)
    assert len({seed.pick(jobs.FIRM, "firm") for _ in jobs.FIRM}) == len(jobs.FIRM)
    with pytest.raises(ValueError, match="no firm names left"):
        seed.pick(jobs.FIRM, "firm")
    assert len({seed.person() for _ in range(300)}) == 300


def test_only_new_stamps_move_into_the_made_up_time(tmp_path):
    store, now = tmp_path / "state.db", time.time()
    with sqlite3.connect(store) as db:
        db.execute("CREATE TABLE sessions (started_at REAL)")
        db.execute("CREATE TABLE messages (timestamp REAL)")
        db.executemany("INSERT INTO messages VALUES (?)", [(now,), (now + 9e6,), (0,)])
    for _ in range(2):
        redate(store, 1e7, now - 5)
    with sqlite3.connect(store) as db:
        assert [row[0] for row in db.execute("SELECT timestamp FROM messages")] == [now + 1e7, now + 9e6, 0]


def test_the_world_says_which_wakes_still_ring():
    w = world.World("Ana", dt.datetime(2027, 3, 1, 9, tzinfo=dt.timezone.utc))
    ids = [w.do_pulse("create", title=t, trigger={"kind": "at", "at": "2027-03-02T09:00:00+00:00"})["id"] for t in ("Desk pa:desk:1", "Desk pa:desk:2")]
    for wake, job in zip(w.wakes, ("a", "b")):
        wake["job"] = job
    run.apply(w, {"fact": "lose_wakes", "job": "a", "data": {"about": "harbour report"}})
    answer = w.wake_status([*ids, "other"])
    assert (answer[ids[0]]["status"], answer[ids[1]]["status"], answer["other"]) == ("failed", "active", None)
    assert answer[ids[1]]["due"] == "2027-03-02T09:00:00+00:00"
