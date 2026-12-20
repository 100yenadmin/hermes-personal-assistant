import json
from pathlib import Path

from personal_assistant.desk_hooks import DeskHooks, register_desk_hooks


def make(tmp_path, mode="shadow"):
    plans = tmp_path / "workspace" / ".hermes" / "plans"
    plans.mkdir(parents=True)
    config = {"desk_hooks": mode, "desk": {"owner_names": ["Sam"]}}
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
    msg = ('<birdie-message from="claude" message_id="msg_1" thread_id="thr_9" kind="decision">x</birdie-message>\n'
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


def test_promise_unrecorded_shadow_logs_only(tmp_path):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_llm_call(user_message="hi", conversation_history=_history("I'll check tomorrow.")) is None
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
    hooks, _ = make(tmp_path, "enforce")
    args = {"tasks": [{"goal": "map the app"}]}
    assert hooks.on_pre_tool_call("delegate_task", args)["action"] == "block"
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "desk:d_ab12 map"}]}) is None
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec -m x 'hi'"})["action"] == "block"
    assert hooks.on_pre_tool_call("terminal", {"command": "ls"}) is None
    assert hooks.on_pre_tool_call("delegate_task", {"action": "list"}) is None


def test_dispatch_shadow_never_blocks(tmp_path):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "x"}]}) is None
    assert events(hooks)[0]["event"] == "dispatch_unregistered"


def test_delivery_check(tmp_path):
    hooks, _ = make(tmp_path)
    hooks.on_post_tool_call("terminal", {"command": "eva-speak audio < f"},
                            json.dumps({"output": "Expected text or audio up to 16MB", "exit_code": 0}))
    hooks.on_post_tool_call("terminal", {"command": "eva-speak audio < f"},
                            json.dumps({"output": "Audio played by reSpeaker", "exit_code": 0}))
    hooks.on_post_tool_call("birdie_send_message", {}, json.dumps({"error": "recipient_session_ended"}))
    fails = [e for e in events(hooks) if e["event"] == "delivery_failed"]
    assert len(fails) == 2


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
    assert out is None  # log-only even in enforce (false-surface rate too high to inject)
    assert any(e["event"] == "ask_unrecorded" for e in events(hooks))


def test_untracked_wake_cancel_logged(tmp_path):
    hooks, _ = make(tmp_path)
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "w_abc", "reason": "bundled"})
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "w_def", "note": "pa:ask-1"})
    assert [e["wake_id"] for e in events(hooks) if e["event"] == "wake_change_untracked"] == ["w_abc"]


def test_plan_guard_owed_line_dropped(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "eva-plan.md"
    plan.write_text("# Plan\n## NOW\n- Pocket fix: tell Sam it's flashed\n- crash cause: tell Sam at next contact\n")
    hooks.on_pre_tool_call("patch", {"path": str(plan)}, tool_call_id="t1")
    plan.write_text("# Plan\n## NOW\n- Pocket fix: tell Sam it's flashed\n")
    hooks.on_post_tool_call("patch", {"path": str(plan)}, "{}", tool_call_id="t1")
    drops = [e for e in events(hooks) if e["event"] == "owed_line_dropped"]
    assert drops and "crash cause" in drops[0]["lines"][0]
    assert Path(drops[0]["before_copy"]).read_text().count("tell Sam") == 2


def test_plan_guard_linked_line_ok_and_outside_ignored(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "eva-plan.md"
    plan.write_text("## NOW\n- tell Sam X (pa:ask-1)\n")
    hooks.on_pre_tool_call("write_file", {"path": str(plan)}, tool_call_id="t2")
    plan.write_text("## NOW\n")
    hooks.on_post_tool_call("write_file", {"path": str(plan)}, "{}", tool_call_id="t2")
    other = tmp_path / "notes.md"
    hooks.on_pre_tool_call("write_file", {"path": str(other)}, tool_call_id="t3")
    assert not [e for e in events(hooks) if e["event"] == "owed_line_dropped"]


def test_plan_guard_section_loss(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "p.md"
    plan.write_text("".join(f"## S{i}\ntext\n" for i in range(5)))
    hooks.on_pre_tool_call("write_file", {"path": str(plan)}, tool_call_id="t4")
    plan.write_text("## S0\ntext\n")
    hooks.on_post_tool_call("write_file", {"path": str(plan)}, "{}", tool_call_id="t4")
    assert any(e["event"] == "plan_shrunk" for e in events(hooks))
