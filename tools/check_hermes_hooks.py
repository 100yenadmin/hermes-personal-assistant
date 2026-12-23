"""Load the installed plugin in real Hermes and fire its desk hooks with made-up turns.

Run it with the Hermes interpreter and a throwaway HERMES_HOME that has the plugin installed.
It writes that profile's config.yaml, so it refuses a profile that already has one.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path(os.environ["HERMES_HOME"])
DATA = HOME / "plugin-data" / "personal-assistant"
CONFIG = """\
plugins:
  enabled: [personal-assistant]
  entries:
    personal-assistant:
      config:
        desk_hooks: shadow
        desk: {enabled: true, judge_capture: true, judge_keep_days: keep, reports: on}
"""
KEY = "sk-" + "a1B2c3D4" * 5  # Made up.


def main():
    if not HOME.is_absolute():  # Hermes reads a blank HERMES_HOME as the real ~/.hermes.
        raise SystemExit("set HERMES_HOME to the full path of a throwaway profile")
    for path in (DATA, HOME / "config.yaml"):
        if path.exists():
            raise SystemExit(f"{path} exists; use a throwaway profile")
    (HOME / "config.yaml").write_text(CONFIG, encoding="utf-8")

    from agent.compaction_events import fire_post_compaction
    from agent.turn_finalizer import _invoke_hook_safely
    from hermes_cli.plugins import discover_plugins, resolve_pre_tool_block
    from tools.calls import _emit_post_tool_call_hook
    from tools.registry import registry

    discover_plugins(force=True)
    logger = logging.getLogger("check_hermes_hooks")

    def fire(name, **fields):
        return _invoke_hook_safely(name, logger, session_id="check-session", platform="cli", **fields)

    row = json.loads(registry.dispatch("pa_desk", {"operation": "owe", "data": {
        "recipient": "Fixture Recipient", "deliverable": "Send the synthetic report",
        "done_when": "Fixture Recipient has the synthetic report", "trigger": "at",
        "next_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), "proof_kind": "message_delivered",
    }}))
    assert row.get("action_id"), row

    reply = f"The test value is {KEY}. I'll check the harbour schedule tomorrow."
    turn = [{"role": "user", "content": "Fixture question"}, {"role": "assistant", "content": reply}]
    fire("post_llm_call", turn_id="check-turn-1", task_id="check", user_message="Fixture question",
         assistant_response=reply, conversation_history=turn, model="fixture")
    fire("pre_llm_call", turn_id="check-turn-2", task_id="check", user_message="ok", model="fixture",
         conversation_history=[*turn, {"role": "user", "content": "ok"}], is_first_turn=False)
    blocked = resolve_pre_tool_block("terminal", {"command": "codex exec 'Do the fixture work'"},
                                     session_id="check-session", turn_id="check-turn-2")
    assert not blocked, f"shadow mode blocked a tool: {blocked}"

    _emit_post_tool_call_hook(function_name="birdie_send_message", function_args={"to": "fixture"},
                              result=json.dumps({"success": False, "error": "fixture failure"}),
                              session_id="check-session", turn_id="check-turn-2", tool_call_id="check-call")
    short_id = "desk:" + row["action_id"].split(":")[-1][:8]
    _emit_post_tool_call_hook(function_name="birdie_send_message",
                              function_args={"to": "fixture", "kind": "question", "content": f"Please do this. {short_id}"},
                              result=json.dumps({"status": "queued", "thread_id": "thr_f1f1f1f1"}),
                              session_id="check-session", turn_id="check-turn-2", tool_call_id="check-call-2")
    report = ('<birdie-message from="fixture" message_id="msg_f1" thread_id="thr_f1f1f1f1" kind="result">\n'
              f"All good.\n{short_id} done: report sent | proof: https://example.invalid/1\n</birdie-message>")
    fire("pre_llm_call", turn_id="check-turn-3", task_id="check", user_message=report, model="fixture",
         conversation_history=[*turn, {"role": "user", "content": report}], is_first_turn=False)
    fire_post_compaction(session_id="check-session", kind="fixture", reason="fixture",
                         before_tokens=2, after_tokens=1, messages_removed=1)

    log = [json.loads(line) for line in (DATA / "desk-shadow.jsonl").read_text(encoding="utf-8").splitlines()]
    events = [entry["event"] for entry in log]
    assert any(entry["event"] == "compaction" and entry["rendered"] is True for entry in log), log
    for event in ("judge_prune", "promise_unrecorded", "dispatch_unregistered", "delivery_failed",
                  "report_linked", "report_matched"):
        assert event in events, (event, events)
    page = (HOME / "exports" / "desk" / "DESK.md").read_text(encoding="utf-8")
    assert "## Reported done, check it" in page and 'fixture reported done: "report sent"' in page, page
    files = list((DATA / "desk-judge").iterdir())
    assert len(files) == 1 and files[0].stat().st_mode & 0o777 == 0o600, files
    text = files[0].read_text(encoding="utf-8")
    turns = [json.loads(line) for line in text.splitlines()]
    assert len(turns) == 1 and turns[0]["turn_id"] == "check-turn-1", turns
    assert KEY not in text and "harbour schedule tomorrow" in turns[0]["reply"], turns
    assert [r["id"] for r in turns[0]["open_rows"]] == [row["action_id"]], turns
    print(json.dumps({"ok": True, "events": sorted(set(events))}))


if __name__ == "__main__":
    main()
