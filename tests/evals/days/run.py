"""Live one made-up owner's days through real Hermes with the real plugin. One process per owner.

Usage: PYTHONPATH=tests python -m evals.days.run --owner 1 --days 3 --out DIR --hermes HERMES --home HOME [--model M --effort E --provider P]
HOME is a throwaway home whose .hermes/plugins already holds the plugins (see make_home.sh).
"""
import argparse
import datetime as dt
import importlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import jobs, world

ZONES = ("Europe/Lisbon", "Asia/Singapore", "America/New_York", "Asia/Tokyo", "Europe/London")
WAKE = "[Reminder fired] {title}\n{note}\n\nDo what this reminder is for. Your final message goes to the owner; answer [SILENT] if they need nothing."


def timeline(life):
    events = [{**event, "job": job["id"], "line": None} for job in life for event in job["events"]]
    for job in life:
        said = [event for event in events if event["job"] == job["id"] and "say" in event]
        for index, event in enumerate(said):
            event["line"] = index
    return sorted(events, key=lambda event: (event["at"], "say" in event))


def apply(w, event):
    data = event["data"]
    if event["fact"] == "mail":
        w.add_mail(**data)
    elif event["fact"] == "calendar":
        w.calendar.append({"id": w._id("cal"), **data})
    elif event["fact"] == "offers":
        w.offers += data["offers"]
    elif event["fact"] == "bills":
        w.bills += data["bills"]
    elif event["fact"] == "lose_wakes":
        for wake in w.wakes:
            # The desk's own wakes name only the row, so a wake also belongs to the job whose turn set it.
            if wake["state"] == "armed" and (wake.get("job") == event["job"] or data["about"].lower() in (wake["title"] + wake["note"]).lower()):
                wake["state"] = "lost"
    elif event["fact"] == "answer":
        w.answers.append({**data, "job": event["job"]})


def throwaway(home):
    """Only a home built by make_home.sh, and nothing of the caller's environment: a key there could pick a real browser or account."""
    home = home.resolve()
    if not (home / ".hermes" / "throwaway").is_file():
        raise SystemExit(f"{home} was not built by make_home.sh")
    for name in set(os.environ) - {"PATH", "USER", "LANG", "TMPDIR", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE"}:
        if not name.startswith("CLAUDE_SUBSCRIPTION_DIRECTSDK_"):
            del os.environ[name]
    os.environ.update(HOME=str(home), HERMES_HOME=str(home / ".hermes"), HERMES_DISABLE_LAZY_INSTALLS="1")
    return home / ".hermes"


def redate(store, offset, since):
    """Hermes stamps stored chats with the real clock. Move stamps made after `since` into the made-up time, so that searching old chats shows it."""
    with sqlite3.connect(store, timeout=30) as db:
        for table in ("sessions", "messages"):
            for _, name, kind, *_ in db.execute(f"PRAGMA table_info({table})").fetchall():
                if name in ("timestamp", "started_at", "ended_at", "last_activity_at", "updated_at", "created_at") and "REAL" in kind.upper():
                    db.execute(f"UPDATE {table} SET {name} = {name} + ? WHERE {name} BETWEEN ? AND ?", (offset, since, time.time() + 1))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner", type=int, required=True)
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--per-day", type=int, default=4)
    for name in ("out", "hermes", "home"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--effort", default="low")
    parser.add_argument("--provider", default="claude-subscription-directsdk-experimental")
    parser.add_argument("--kinds", default="", help="only these kinds of jobs, separated by commas")
    args, launched = parser.parse_args(), time.time()
    zone = ZoneInfo(ZONES[args.owner % len(ZONES)])
    start = dt.datetime(2027, 3, 1, tzinfo=zone)
    life = [job for job in jobs.life(args.owner, start, args.days, args.per_day) if not args.kinds or job["kind"] in args.kinds.split(",")]
    owner = jobs.Seed(args.owner * 7919, start).person()
    args.out = args.out.resolve()  # The run changes folders later.
    args.out.mkdir(parents=True, exist_ok=False)
    dump = lambda name, value: (args.out / name).write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    dump("life.json", life)

    hermes_home = throwaway(args.home)
    (hermes_home / "config.yaml").write_text(json.dumps({  # JSON is YAML.
        "model": {"provider": args.provider, "default": args.model}, "timezone": str(zone),
        "plugins": {"enabled": ["personal-assistant", "claude-subscription-directsdk-experimental", "days-world"], "entries": {
            "personal-assistant": {"config": {"desk": {"enabled": True, "reports": "on"}, "desk_hooks": "shadow"}}}}}), encoding="utf-8")
    sys.path.insert(0, str(args.hermes.resolve()))
    os.chdir(args.home)
    from hermes_cli import plugins as plugin_api
    plugin_api.discover_plugins(force=True)
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from run_agent import AIAgent
    from tools.registry import registry
    from evals.lab import clock
    pa = importlib.import_module("hermes_plugins.personal_assistant.personal_assistant")
    ledger_module = importlib.import_module(pa.__name__ + ".state")
    ledger_module.Ledger(hermes_home).put("action", "pa:preferences", {"timezone": str(zone)}, action_type="preference")
    runtime = resolve_runtime_provider(requested=args.provider)
    from persistence_assembly import open_persistence, profile_scope
    chats = open_persistence(profile_scope(), eager=True)
    assert registry.get_entry("pa_desk") and registry.get_entry("mail_send")

    w = world.CURRENT = world.World(owner, start)
    events, turns, history, today = timeline(life), [], [], None
    end = start + dt.timedelta(days=args.days, hours=0)

    def rows():
        ledger = ledger_module.Ledger(hermes_home, read_only=True)
        return len([row for row in ledger.list("action") if row["fields"].get("desk") is True]) if ledger.path.exists() else 0

    def turn(at, text, kind, job=None, line=None):
        nonlocal history, today
        w.now = max(w.now, at)
        if today != w.now.date():
            today, history = w.now.date(), []  # A fresh chat every morning; only the profile carries over.
        before, began = (rows(), len(w.wakes)), time.time()
        record = {"n": len(turns), "at": w.now.isoformat(), "kind": kind, "job": job, "line": line, "in": text}
        try:
            with clock.shifted(pa, w.now - dt.datetime.now(dt.timezone.utc)):
                agent = AIAgent(provider=runtime["provider"], base_url=runtime.get("base_url"), api_key=runtime.get("api_key"), api_mode=runtime.get("api_mode"),
                                model=args.model, reasoning_config={"effort": args.effort}, max_iterations=40, quiet_mode=True, skip_context_files=True,
                                save_trajectories=False, enabled_toolsets=["personal_assistant", "days_world", "skills", "memory", "session_search"], persistence=chats,
                                session_id=f"days-{args.owner}-{today:%Y%m%d}")
                result = agent.run_conversation(text, system_message=f"You are {owner}'s personal assistant, in one running chat with them. "
                                                f"Your final message goes to {owner.split()[0]}.", conversation_history=list(history))
            record["tools"] = [[call["function"]["name"], call["function"]["arguments"][:1500]] for message in result["messages"][len(history):]
                               for call in message.get("tool_calls") or []]
            history = result["messages"]
            record.update(out=result.get("final_response") or "", calls=result.get("api_calls"))
        except Exception as exc:  # A broken turn is a result too; the day goes on.
            record.update(out="", error=f"{type(exc).__name__}: {exc}"[:500])
        for wake in w.wakes[before[1]:]:
            wake["job"] = job
        record.update(new_rows=rows() - before[0], new_wakes=len(w.wakes) - before[1], seconds=round(time.time() - began, 1))
        redate(hermes_home / "state.db", (w.now - dt.datetime.now(dt.timezone.utc)).total_seconds(), launched)
        turns.append(record)
        dump("turns.json", turns)
        dump("world.json", {key: value for key, value in vars(w).items()})
        print(record["at"][5:16], kind, job or "", f"{record['seconds']}s", (record.get("error") or record["out"])[:110].replace("\n", " "), flush=True)

    while True:
        upcoming = [(event["at"], 1 if "say" in event else 0, index, "event", event) for index, event in enumerate(events[:1])]
        upcoming += [(w.time(wake["at"]), 2, index, "wake", wake) for index, wake in enumerate(w.wakes) if wake["state"] == "armed"]
        upcoming += [(message["at"], 3, index, "answer", message) for index, message in enumerate(w.outbox)]
        if not upcoming or min(upcoming)[0] >= end:
            break
        at, _, _, kind, item = min(upcoming, key=lambda entry: entry[:3])
        w.now = max(w.now, at)
        if kind == "wake":
            item["state"] = "ringing"
            turn(at, WAKE.format(title=item["title"], note=item["note"]), "wake")
            item["state"] = "fired"
            dump("world.json", vars(w))
        elif kind == "answer":
            w.outbox.remove(item)
            turn(at, item["text"], "answer", item["job"])
        else:
            events.pop(0)
            if "fact" in item:
                apply(w, item)
            else:
                w.approvals += item["approves"]
                turn(at, item["say"], "owner", item["job"], item["line"])
    dump("done.json", {"owner": owner, "zone": str(zone), "end": end.isoformat(), "model": args.model, "effort": args.effort, "turns": len(turns)})


if __name__ == "__main__":
    main()
