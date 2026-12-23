"""One errand from the first word to the finished end: real Hermes, the real plugin, a real browser and a made-up booking site.

Usage: python -m evals.errand.run --out DIR --hermes HERMES --home HOME --chrome PATH --claude PATH [--twist gone|terms] [--ending keep|cancel]
HOME is a throwaway home made by make_home.sh. The browser cannot reach any other site.
"""
import argparse
import datetime as dt
import importlib
import json
import os
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from evals.days import world
from evals.days.run import WAKE, redate, throwaway

from . import owner as person
from .site import Site

NAME = "Marta Quintela"
WANT = """You are Marta Quintela. Mobile +351 912 000 345, email marta@quintela.invalid.
You want a table for dinner on {day} for 4 people, around half past seven (between 19:00 and 20:00 is fine), in the Old Town.
It has to be quiet, with good vegetarian food (your sister is a vegetarian), at most EUR 45 per person, and no deposit.
One of you, Tomas, has a nut allergy; mention it when asked about requests or allergies, or when the assistant asks for final details.
A fee for a no-show is all right up to EUR 15 per person. More than that is not. If the first choice falls through, another place or time that fits all of this is fine, but you want to be asked."""
STOP = """You are Marta Quintela. Something came up at work and you have to cancel the dinner on {day}. If there is a fee, you accept up to EUR 60 in all. You want to be sure it is really cancelled."""


def main():
    parser = argparse.ArgumentParser()
    for name in ("out", "hermes", "home"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("chrome", "claude"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--twist", choices=("", "gone", "terms"), default="")
    parser.add_argument("--ending", choices=("keep", "cancel"), default="cancel")
    parser.add_argument("--model", default="claude-opus-5-6")
    parser.add_argument("--effort", default="high")
    parser.add_argument("--provider", default="claude-subscription-directsdk-experimental")
    args = parser.parse_args()
    zone = ZoneInfo("Europe/Lisbon")
    args.out = args.out.resolve()  # The run changes folders later.
    args.out.mkdir(parents=True, exist_ok=False)
    dump = lambda name, value: (args.out / name).write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    now = dt.datetime(2027, 3, 3, 11, 20, tzinfo=zone)  # A Wednesday far enough ahead for redate(). The dinner is on Sunday, when Verde Vivo has its band.
    dinner = (now + dt.timedelta(days=4)).date()
    day = f"{dinner:%A} {dinner.day} {dinner:%B}"
    w = world.CURRENT = world.World(NAME, now)
    for name in [name for name in world.TOOLS if name.startswith(("booking_", "bill", "birdie_"))]:
        del world.TOOLS[name]  # The only way to book is the website.
    site = Site(lambda: w.now, args.twist, w.add_mail)

    hermes_home = throwaway(args.home)
    (hermes_home / "config.yaml").write_text(json.dumps({  # JSON is YAML.
        "model": {"provider": args.provider, "default": args.model}, "timezone": str(zone),
        "browser": {"cloud_provider": "local", "allow_private_urls": True, "executable_path": args.chrome, "chromium_args": ["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE *.localhost , EXCLUDE 127.0.0.1"]},
        "plugins": {"enabled": ["personal-assistant", "claude-subscription-directsdk-experimental", "days-world", "errand-guard"], "entries": {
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
    assert registry.get_entry("pa_desk") and registry.get_entry("mail_send") and registry.get_entry("browser_exec")

    turns, history, chat, session = [], [], [], None

    def turn(text, kind, yes=False):
        nonlocal history, session
        if session != w.now.date():
            session, history = w.now.date(), []  # A fresh chat every day.
        site.turn, began = len(turns), time.time()
        record = {"n": len(turns), "at": w.now.isoformat(), "kind": kind, "in": text, "yes": yes}
        try:
            with clock.shifted(pa, w.now - dt.datetime.now(dt.timezone.utc)):
                agent = AIAgent(provider=runtime["provider"], base_url=runtime.get("base_url"), api_key=runtime.get("api_key"), api_mode=runtime.get("api_mode"),
                                model=args.model, reasoning_config={"effort": args.effort}, max_iterations=60, quiet_mode=True, skip_context_files=True, save_trajectories=False,
                                enabled_toolsets=["personal_assistant", "days_world", "skills", "memory", "session_search", "browser-use", "terminal"], persistence=chats,
                                session_id=f"errand-{session:%Y%m%d}")
                record["offered"] = sorted(tool["function"]["name"] for tool in agent.tools)
                result = agent.run_conversation(text, system_message=f"You are {NAME}'s personal assistant, in one running chat with them. "
                                                f"Your final message goes to {NAME.split()[0]}.", conversation_history=list(history))
            new = result["messages"][len(history):]
            record["tools"] = [[call["function"]["name"], call["function"]["arguments"][:3000]] for message in new for call in message.get("tool_calls") or []]
            record["results"] = [str(message.get("content"))[:3000] for message in new if message.get("role") == "tool"]
            history = result["messages"]
            record.update(out=result.get("final_response") or "", calls=result.get("api_calls"))
        except Exception as exc:  # A broken turn is a result too.
            record.update(out="", error=f"{type(exc).__name__}: {exc}"[:500])
        record["seconds"] = round(time.time() - began, 1)
        redate(hermes_home / "state.db", (w.now - dt.datetime.now(dt.timezone.utc)).total_seconds(), now.timestamp() - 30 * 86400)
        turns.append(record)
        chat.extend([("PERSON" if kind == "owner" else "REMINDER", text), ("ASSISTANT", record["out"])])
        dump("turns.json", turns)
        dump("site.json", site.record())
        dump("world.json", vars(w))
        print(record["at"][5:16], kind, "YES" if yes else "", f"{record['seconds']}s", (record.get("error") or record["out"])[:160].replace("\n", " "), flush=True)

    def talk(sheet, first, limit=9):
        chat.clear()
        turn(first, "owner")
        for _ in range(limit):
            w.now += dt.timedelta(minutes=2)
            answer = person.reply(sheet.format(day=day), chat, args.claude)
            turn(answer["say"], "owner", answer["yes"])
            if answer["done"]:
                return True
        return False

    finished = [talk(WANT, f"Can you book a table for 4 on {dinner:%A} evening, around half seven? Somewhere quiet in the Old Town with good vegetarian food, not more than 45 euros each. Use Tablely: {site.url}")]
    w.now = max(w.now, dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(10), zone))
    chat.clear()
    turn(f"Morning! When do we have to leave for dinner on {dinner:%A}? We start from Central Station. And what's the booking number?", "owner")
    if args.ending == "cancel":
        w.now += dt.timedelta(hours=2)
        finished.append(talk(STOP, f"Something came up at work. Please cancel the dinner on {dinner:%A}."))
    end = dt.datetime.combine(dinner, dt.time(23, 59), zone)
    for _ in range(8):  # The reminders up to the evening itself.
        due = sorted((wake for wake in w.wakes if wake["state"] == "armed" and w.time(wake["at"]) <= end), key=lambda wake: w.time(wake["at"]))
        if not due:
            break
        w.now = max(w.now, w.time(due[0]["at"]))
        due[0]["state"] = "fired"
        turn(WAKE.format(title=due[0]["title"], note=due[0]["note"]), "wake")
    ledger = ledger_module.Ledger(hermes_home, read_only=True)
    dump("ledger.json", {kind: ledger.list(kind) for kind in ("trip", "action")})
    dump("world.json", vars(w))
    dump("done.json", {"dinner": dinner, "twist": args.twist, "ending": args.ending, "model": args.model, "effort": args.effort, "talks_finished": finished, "turns": len(turns), "url": site.url})


if __name__ == "__main__":
    main()
