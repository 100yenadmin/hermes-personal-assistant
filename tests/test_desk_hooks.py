import json
from pathlib import Path

import pytest

from personal_assistant.desk_hooks import DeskHooks, register_desk_hooks


def make(tmp_path, mode="shadow", **desk):
    plans = tmp_path / "workspace" / ".hermes" / "plans"
    plans.mkdir(parents=True)
    config = {"desk_hooks": mode, "desk": {"owner_names": ["Fixture Owner"], **desk}}
    return DeskHooks(tmp_path, lambda key, default: config.get(key, default), plans_dir=plans), plans


def events(hooks):
    if not hooks.log_path.exists():
        return []
    return [json.loads(line) for line in hooks.log_path.read_text().splitlines()]


class Ctx:
    def __init__(self):
        self.hooks = []

    def register_hook(self, name, cb, **_):
        self.hooks.append(name)


def test_off_registers_nothing(tmp_path):
    ctx = Ctx()
    assert register_desk_hooks(ctx, tmp_path, lambda k, d: d) is None
    assert ctx.hooks == []


def test_shadow_registers_four_hooks(tmp_path):
    ctx = Ctx()
    assert register_desk_hooks(ctx, tmp_path, lambda k, d: "shadow" if k == "desk_hooks" else d)
    assert sorted(ctx.hooks) == ["post_compaction", "post_tool_call", "pre_llm_call", "pre_tool_call"]


def test_inbox_capture_birdie_and_completions(tmp_path):
    hooks, _ = make(tmp_path)
    msg = ('<birdie-message from="Fixture Sender" message_id="msg_1" thread_id="thr_9" kind="decision">x</birdie-message>\n'
           "[ASYNC DELEGATION BATCH COMPLETE — deleg_ab12cd]\n"
           "Background process proc_77aa completed normally (exit code 0).")
    assert hooks.on_pre_llm_call(user_message=msg) is None
    caps = [e for e in events(hooks) if e["event"] == "inbox_capture"]
    assert {c["source"] for c in caps} == {"birdie", "delegation", "background"}
    assert caps[0]["thread_id"] == "thr_9"


def _history(reply, tool_names=()):
    calls = [{"function": {"name": n, "arguments": "{}"}} for n in tool_names]
    return [{"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": calls},
            {"role": "assistant", "content": reply}]


@pytest.mark.parametrize("host_shaped", [False, True])
def test_promise_unrecorded_shadow_logs_only(tmp_path, host_shaped):
    hooks, _ = make(tmp_path)
    history = _history("I'll check tomorrow.")
    if host_shaped:
        history.append({"role": "user", "content": "ok"})
    assert hooks.on_pre_llm_call(user_message="ok", conversation_history=history) is None
    assert any(e["event"] == "promise_unrecorded" for e in events(hooks))


def test_promise_recorded_is_quiet(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    assert hooks.on_pre_llm_call(conversation_history=_history("I'll check tomorrow.", ["pulse"])) is None
    assert not events(hooks)


def test_promise_enforce_injects(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    out = hooks.on_pre_llm_call(conversation_history=_history("I'll tell you tomorrow."))
    assert out and "Desk check" in out["context"]


def test_dispatch_gate(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    args = {"tasks": [{"goal": "map the fixture"}]}
    verdict = hooks.on_pre_tool_call("delegate_task", args)
    assert verdict["action"] == "block"
    assert "pa_desk operation task" in verdict["message"]
    assert "desk:<action_id>" in verdict["message"]
    assert "pa:desk:" in verdict["message"]
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "desk:pa:desk:fixture1 map"}]}) is None
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec -m x 'hi'"})["action"] == "block"
    assert hooks.on_pre_tool_call("terminal", {"command": "ls"}) is None
    assert hooks.on_pre_tool_call("delegate_task", {"action": "list"}) is None


@pytest.mark.parametrize("desk", [{}, {"enabled": False}, {"enabled": 1}])
def test_enforce_logs_dispatch_when_desk_is_disabled(tmp_path, desk):
    hooks, _ = make(tmp_path, "enforce", **desk)
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "fixture"}]}) is None
    assert [e["event"] for e in events(hooks)] == ["dispatch_unregistered"]


@pytest.mark.parametrize(("command", "dispatch"), [
    ("pgrep -f 'codex exec'", False),
    ("pkill -f 'codex exec'", False),
    ('rg -n "claude -p" docs/', False),
    ("git log --grep='codex exec'", False),
    ("printf '%s' 'fixture && codex exec'", False),
    ("printf fixture # comment; codex exec fixture", False),
    ("printf fixture >| codex exec", False),
    ('codex exec -p x "fixture"', True),
    ("  nohup codex exec fixture", True),
    ('cd x && claude -p "fixture"', True),
    ("printf fixture; agy -p fixture", True),
    ("false || claude -p fixture", True),
    ("printf fixture | codex exec fixture", True),
    ("( codex exec fixture )", True),
    ('env FIXTURE="two words" OPTION=x exec claude -p fixture', True),
])
def test_dispatch_command_position(tmp_path, command, dispatch):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_tool_call("terminal", {"command": command}) is None
    assert bool(events(hooks)) is dispatch


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_dispatch_preserves_computed_verdict_when_logging_raises(tmp_path, monkeypatch, mode):
    hooks, _ = make(tmp_path, mode, enabled=True)

    def broken_log(*args, **kwargs):
        raise RuntimeError("fixture logging failure")

    monkeypatch.setattr(hooks, "log", broken_log)
    verdict = hooks.on_pre_tool_call("terminal", {"command": "codex exec fixture"})
    assert (verdict["action"] if verdict else None) == ("block" if mode == "enforce" else None)


def test_dispatch_shadow_never_blocks(tmp_path):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "x"}]}) is None
    assert events(hooks)[0]["event"] == "dispatch_unregistered"


def test_dispatch_tasks_as_dict_and_command_with_surrogate(tmp_path):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": {"goal": "fixture"}}) is None
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec \ud800"}) is None
    assert [e["event"] for e in events(hooks)] == ["dispatch_unregistered", "dispatch_unregistered"]
    assert events(hooks)[1]["summary"] == "codex exec \ud800"


def test_log_truncates_fields_and_preserves_json(tmp_path):
    hooks, _ = make(tmp_path)
    detail = '"\\' * 5000
    hooks.log("fixture", detail=detail, lines=[detail])
    record, = events(hooks)
    assert record["detail"] == detail[:4000]
    assert record["lines"] == [detail[:4000]]


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_hooks_fail_open_if_config_raises(tmp_path, monkeypatch, mode):
    hooks, _ = make(tmp_path, mode)

    def broken_config(key, default):
        raise RuntimeError("fixture config failure")

    monkeypatch.setattr(hooks, "get_config", broken_config)
    assert hooks.on_pre_llm_call() is None
    assert hooks.on_pre_tool_call() is None
    assert hooks.on_post_tool_call() is None
    assert hooks.on_post_compaction() is None
    hooks.log("fixture")


def test_delivery_check(tmp_path):
    hooks, _ = make(tmp_path)
    hooks.on_post_tool_call("terminal", {"command": "speak-tool audio < f"},
                            json.dumps({"output": "Expected text or audio up to 16MB", "exit_code": 0}))
    hooks.on_post_tool_call("terminal", {"command": "speak-tool audio < f"},
                            json.dumps({"output": "Audio played", "exit_code": 0}))
    hooks.on_post_tool_call("birdie_send_message", {}, json.dumps({"error": "recipient_session_ended"}))
    fails = [e for e in events(hooks) if e["event"] == "delivery_failed"]
    assert len(fails) == 2


def test_delivery_tools_from_config(tmp_path):
    hooks, _ = make(tmp_path, delivery_tools=["fixture-delivery"])
    for command in ("speak-tool fixture", "fixture-delivery fixture"):
        hooks.on_post_tool_call("terminal", {"command": command}, '{"exit_code": 1}')
    assert [e["event"] for e in events(hooks)] == ["delivery_failed"]


def test_pa_desk_wake_failure_is_a_delivery_failure(tmp_path):
    hooks, _ = make(tmp_path)
    hooks.on_post_tool_call("pulse", {"action": "create", "note": "pa:ask-1 follow up"},
                            json.dumps({"ok": False, "error": "cap reached"}))
    hooks.on_post_tool_call("pulse", {"action": "create", "note": "unrelated"},
                            json.dumps({"ok": False, "error": "cap reached"}))
    assert len([e for e in events(hooks) if e["event"] == "delivery_failed"]) == 1


def test_promise_recorded_by_pa_desk(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    assert hooks.on_pre_llm_call(conversation_history=_history("I'll tell you tomorrow.", ["pa_desk"])) is None


def test_compaction_render_skipped_when_desk_disabled(tmp_path):
    hooks, _ = make(tmp_path)
    hooks.on_post_compaction(kind="summarize")
    ev = [e for e in events(hooks) if e["event"] == "compaction"]
    assert ev and ev[0]["rendered"] is False


def test_unrecorded_question_to_owner(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    out = hooks.on_pre_llm_call(conversation_history=_history("Done.\nDid the delivery arrive today?"))
    assert out is None  # Log-only even in enforce.
    assert any(e["event"] == "ask_unrecorded" for e in events(hooks))


def test_untracked_wake_cancel_logged(tmp_path):
    hooks, _ = make(tmp_path)
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "w_abc", "reason": "bundled"})
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "w_def", "note": "pa:ask-1"})
    assert [e["wake_id"] for e in events(hooks) if e["event"] == "wake_change_untracked"] == ["w_abc"]


def test_plan_guard_owed_line_dropped(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "plan.md"
    plan.write_text("# Plan\n## NOW\n- Fixture widget fix: tell Fixture Owner it passed\n- Fixture report: tell Fixture Owner it is ready\n")
    hooks.on_pre_tool_call("patch", {"path": str(plan)}, tool_call_id="t1")
    assert not hooks.history_dir.exists()
    plan.write_text("# Plan\n## NOW\n- Fixture widget fix: tell Fixture Owner it passed\n")
    hooks.on_post_tool_call("patch", {"path": str(plan)}, "{}", tool_call_id="t1")
    drops = [e for e in events(hooks) if e["event"] == "owed_line_dropped"]
    assert drops and "Fixture report" in drops[0]["lines"][0]
    assert Path(drops[0]["before_copy"]).read_text().count("tell Fixture Owner") == 2


def test_plan_guard_linked_line_ok_and_outside_ignored(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "plan.md"
    plan.write_text("## NOW\n- tell Fixture Owner X (pa:ask-1)\n")
    hooks.on_pre_tool_call("write_file", {"path": str(plan)}, tool_call_id="t2")
    plan.write_text("## NOW\n")
    hooks.on_post_tool_call("write_file", {"path": str(plan)}, "{}", tool_call_id="t2")
    other = tmp_path / "notes.md"
    hooks.on_pre_tool_call("write_file", {"path": str(other)}, tool_call_id="t3")
    assert not [e for e in events(hooks) if e["event"] == "owed_line_dropped"]
    assert not hooks.history_dir.exists()


def test_plan_guard_section_loss(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "p.md"
    plan.write_text("".join(f"## S{i}\ntext\n" for i in range(5)))
    hooks.on_pre_tool_call("write_file", {"path": str(plan)}, tool_call_id="t4")
    plan.write_text("## S0\ntext\n")
    hooks.on_post_tool_call("write_file", {"path": str(plan)}, "{}", tool_call_id="t4")
    assert any(e["event"] == "plan_shrunk" for e in events(hooks))


@pytest.mark.parametrize("path", ["~draft.md", "~$lock.docx", "~nosuchuser/x.md"])
def test_plan_guard_invalid_home_paths_fail_open(tmp_path, path):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_tool_call("patch", {"path": path}) is None
    assert hooks.on_post_tool_call("patch", {"path": path}) is None


def test_plan_guard_non_utf8_fails_open_before_and_after_write(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "plan.md"
    args = {"path": str(plan)}
    plan.write_bytes(b"\xff")
    assert hooks.on_pre_tool_call("patch", args) is None
    plan.write_text("# Fixture plan\n")
    assert hooks.on_pre_tool_call("patch", args) is None
    plan.write_bytes(b"\xff")
    assert hooks.on_post_tool_call("patch", args) is None
    assert not hooks.history_dir.exists()
