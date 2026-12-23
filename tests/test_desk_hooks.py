import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter

import pytest

from personal_assistant import desk, desk_hooks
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


@pytest.mark.parametrize("exit_code", [None, 0, 1])
def test_inbox_capture_birdie_and_completions(tmp_path, exit_code):
    hooks, _ = make(tmp_path)
    msg = ('<birdie-message from="Fixture Sender" message_id="msg_1" thread_id="thr_9" kind="decision">x</birdie-message>\n'
           "[ASYNC DELEGATION BATCH COMPLETE — deleg_ab12cd]\n"
           "Background process proc_77aa completed normally")
    if exit_code is not None:
        msg += f" (exit code {exit_code})."
    assert hooks.on_pre_llm_call(user_message=msg) is None
    caps = [e for e in events(hooks) if e["event"] == "inbox_capture"]
    assert {c["source"] for c in caps} == {"birdie", "delegation", "background"}
    assert caps[0]["thread_id"] == "thr_9"
    assert caps[-1]["exit_code"] == (None if exit_code is None else str(exit_code))


def _history(reply):
    return [{"role": "user", "content": "q"}, {"role": "assistant", "content": reply}]


@pytest.mark.parametrize("host_shaped", [False, True])
def test_promise_unrecorded_shadow_logs_only(tmp_path, host_shaped):
    hooks, _ = make(tmp_path)
    history = _history("I'll check tomorrow.")
    if host_shaped:
        history.append({"role": "user", "content": "ok"})
    assert hooks.on_pre_llm_call(user_message="ok", conversation_history=history) is None
    assert any(e["event"] == "promise_unrecorded" for e in events(hooks))


@pytest.mark.parametrize(("tool", "op", "result", "result_id", "recorded"), [
    *[("pa_desk", op, '{"ok": true}', "tc1", True) for op in ("owe", "ask", "wait", "task", "update")],
    ("pa_desk", "list", '{"ok": true}', "tc1", False),
    ("pa_desk", "wake_receipt", '{"ok": true}', "tc1", False),
    ("pa_desk", "owe", '{"ok": false}', "tc1", False),
    ("pa_desk", "owe", '{"ok": true}', "other", False),
    ("pa_desk", "owe", None, "tc1", False),
    ("pulse", "owe", '{"ok": true}', "tc1", False),
    ("pa", "update", '{"ok": true}', "tc1", False),
])
def test_promise_requires_successful_desk_write(tmp_path, tool, op, result, result_id, recorded):
    hooks, _ = make(tmp_path, "enforce")
    history = _history("I'll check tomorrow.")
    history.insert(1, {"role": "assistant", "tool_calls": [
        {"id": "tc1", "function": {"name": tool, "arguments": json.dumps({"operation": op})}},
    ]})
    if result is not None:
        history.insert(2, {"role": "tool", "tool_call_id": result_id, "content": result})
    assert (hooks.on_pre_llm_call(conversation_history=history) is None) is recorded
    assert [entry["event"] for entry in events(hooks)] == ([] if recorded else ["promise_unrecorded"])


@pytest.mark.parametrize("shape", ["direct", "list", "dict", "json-list", "json-dict"])
@pytest.mark.parametrize("outer_json", [False, True])
@pytest.mark.parametrize("inner_json", [False, True])
@pytest.mark.parametrize(("op", "ok", "recorded"), [
    ("owe", True, True), ("list", True, False), ("owe", False, False),
])
def test_promise_recognizes_desk_write_through_tool_call(
    tmp_path, shape, outer_json, inner_json, op, ok, recorded
):
    hooks, _ = make(tmp_path, "enforce")
    args = {"operation": op}
    desk_call = {"name": "pa_desk", "arguments": json.dumps(args) if inner_json else args}
    calls = [desk_call] if shape.endswith("list") else desk_call
    bridge_args = desk_call if shape == "direct" else {
        "calls": json.dumps(calls) if shape.startswith("json-") else calls,
    }
    history = _history("I'll check tomorrow.")
    history[1:1] = [
        {"role": "assistant", "tool_calls": [{"id": "tc1", "function": {
            "name": "tool_call", "arguments": json.dumps(bridge_args) if outer_json else bridge_args,
        }}]},
        {"role": "tool", "tool_call_id": "tc1", "content": json.dumps({"ok": ok})},
    ]
    assert (hooks.on_pre_llm_call(conversation_history=history) is None) is recorded
    assert [entry["event"] for entry in events(hooks)] == ([] if recorded else ["promise_unrecorded"])


def test_promise_enforce_injects(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    out = hooks.on_pre_llm_call(conversation_history=_history("I'll tell you tomorrow."))
    assert out and "Desk check" in out["context"]
    assert "no pa_desk create or update was recorded this turn" in out["context"]


def _tool_messages(call_id, name, args, result="{}"):
    messages = [{"role": "assistant", "tool_calls": [
        {"id": call_id, "function": {"name": name, "arguments": json.dumps(args)}},
    ]}]
    if result is not None:
        messages.append({"role": "tool", "tool_call_id": call_id, "content": result})
    return messages


@pytest.mark.parametrize(("kind", "priority", "send_result", "watch", "logged"), [
    ("decision", "p3", "{}", None, True),
    ("Question", "p3", "{}", None, True),
    ("fyi", "P1", "{}", None, True),
    ("fyi", "p3", "{}", None, False),
    ("decision", "p3", '{"error": "failed"}', None, False),
    ("decision", "p3", None, None, False),
    ("decision", "p3", "{}", ("pa_desk", {"operation": "wait"}, '{"ok": true}'), False),
    ("decision", "p3", "{}", ("pa_desk", {"operation": "wait"}, '{"ok": false}'), True),
    ("decision", "p3", "{}", ("pulse", {"action": "Create"}, '{"success": true}'), False),
    ("decision", "p3", "{}", ("pulse", {"action": "create"}, '{"success": false}'), True),
    ("decision", "p3", "{}", ("birdie_wait_for_reply", {}, '{"success": true}'), False),
    ("decision", "p3", "{}", ("birdie_wait_for_reply", {}, '{"success": false}'), True),
])
def test_awaited_unwatched(tmp_path, kind, priority, send_result, watch, logged):
    hooks, _ = make(tmp_path)
    history = _history("Message sent.")
    history[1:1] = _tool_messages("send", "birdie_send_message", {
        "kind": kind, "priority": priority, "to": "fixture",
    }, send_result)
    if watch:
        history[-1:-1] = _tool_messages("watch", *watch)
    assert hooks.on_pre_llm_call(conversation_history=history) is None
    records = events(hooks)
    assert len(records) == int(logged)
    if logged:
        assert records[0] == {
            "at": records[0]["at"], "mode": "shadow", "event": "awaited_unwatched",
            "tool": "birdie_send_message", "to": "fixture", "kind": kind, "priority": priority,
            "would": "register a pa_desk wait or a pulse create for the reply",
        }


@pytest.mark.parametrize(("kind", "priority", "reply_args", "logged"), [
    ("fyi", "p1", {"in_reply_to": "msg_fixture"}, False),
    ("fyi", "p1", {"reply_to": "msg_fixture"}, False),
    ("fyi", "p1", {"in_reply_to": "", "reply_to": ""}, True),
    ("question", "p3", {"in_reply_to": "msg_fixture"}, True),
    ("decision", "p1", {"in_reply_to": "msg_fixture"}, False),
    ("Decision", "p3", {"reply_to": "msg_fixture"}, False),
])
def test_awaited_unwatched_reply(tmp_path, kind, priority, reply_args, logged):
    hooks, _ = make(tmp_path)
    history = _history("Message sent.")
    history[1:1] = _tool_messages("send", "birdie_send_message", {
        "kind": kind, "priority": priority, **reply_args,
    })
    hooks.on_pre_llm_call(conversation_history=history)
    assert [entry["event"] for entry in events(hooks)] == (["awaited_unwatched"] if logged else [])


@pytest.mark.parametrize("field", ["content", "message"])
@pytest.mark.parametrize(("text", "logged"), [
    ("DECISION: use A\nWAIT: none from me", False),
    ("DECISION: use A\r\n- **WAIT:** none.\r\nThanks", False),
    ("FYI only. No reply needed.", False),
    ("**No reply is needed**.\nDetails follow.", False),
    ("Done, no answer needed!", False),
    ("FYI \u2014 No reply needed", False),
    ("(No reply needed)", False),
    ("\u2022 No reply needed.", False),
    ("Done? No reply needed.", False),
    ("DECISION: A or B\nWAIT: no rush, tomorrow is fine", True),
    ("DECISION: A or B\nWAIT: holding until you reply", True),
    ("WAIT: none of these work. Send another.", True),
    ("WAIT: none. Item 2: A or B?", True),
    ("WAIT: none (once you answer A or B)", True),
    ("WAIT:\n\nNone of these fit.", True),
    ("Can you approve?\n> WAIT: none", True),
    ("Can you approve?\n- > Status: No reply needed.", True),
    ("Can you approve?\n```text\nWAIT: none\n```", True),
    ("```text\nexample\n```\nWAIT: none", False),
    ("No reply needed. Item 2: A or B", True),
    ("Tell me if no reply needed.", True),
    ("Is that right, no reply needed?", True),
])
def test_awaited_unwatched_no_answer_wording(tmp_path, field, text, logged):
    hooks, _ = make(tmp_path)
    history = _history("Message sent.")
    history[1:1] = _tool_messages("send", "birdie_send_message", {"kind": "question", field: text})
    hooks.on_pre_llm_call(conversation_history=history)
    assert [entry["event"] for entry in events(hooks)] == (["awaited_unwatched"] if logged else [])


@pytest.mark.parametrize(("setting", "tool", "logged"), [
    ([None, "fixture_wait"], "fixture_wait", False),
    ([None, "fixture_wait"], "birdie_wait_for_reply", True),
    ("fixture_wait", "birdie_wait_for_reply", False),
])
def test_awaited_unwatched_reply_wait_setting(tmp_path, setting, tool, logged):
    hooks, _ = make(tmp_path, reply_wait_tools=setting)
    history = _history("Message sent.")
    history[1:1] = _tool_messages("send", "birdie_send_message", {"kind": "question"})
    history[-1:-1] = _tool_messages("watch", tool, {}, '{"ok": true}')
    hooks.on_pre_llm_call(conversation_history=history)
    assert [entry["event"] for entry in events(hooks)] == (["awaited_unwatched"] if logged else [])


@pytest.mark.parametrize(("operation", "logged"), [
    ("wait", False), ("task", True), ("owe", True), ("ask", True), (None, False),
])
def test_awaited_unwatched_pulse_must_watch_a_wait_row(tmp_path, operation, logged):
    hooks, _ = make(tmp_path)
    row_id = "pa:desk:0123456789abcdef"
    if operation:
        row_id = desk.dispatch(tmp_path, {"operation": operation, "data": {
            "recipient": "Fixture", "deliverable": "Fixture plan", "trigger": "at",
            "done_when": "Plan arrives", "proof_kind": "artifact", "next_at": "2030-01-01"}})["action_id"]
    history = _history("Message sent.")
    history[1:1] = _tool_messages("send", "birdie_send_message", {"kind": "decision"})
    history[-1:-1] = _tool_messages("wake", "pulse", {
        "action": "create", "note": f"Check:\n{row_id}"}, '{"success": true}')
    hooks.on_pre_llm_call(conversation_history=history)
    assert [entry["event"] for entry in events(hooks)] == (["awaited_unwatched"] if logged else [])


def test_awaited_unwatched_pulse_naming_a_task_and_a_wait(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path)
    task, wait = "pa:desk:0123456789abcdef", "pa:desk:fedcba9876543210"
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [
        {"id": task, "loop_kind": "task"}, {"id": wait, "loop_kind": "waiting_on_them"}])
    calls = [(0, "pulse", {"action": "create", "note": f"Check:\n{task}\n{wait}"}, "", True)]
    assert hooks._reply_watched(calls)


def test_awaited_unwatched_enforce_override_with_promise(tmp_path):
    hooks, _ = make(tmp_path, "enforce", awaited_send_tools=[None, "fixture_send"])
    history = _history("I'll check tomorrow.")
    history[1:1] = _tool_messages("wrapped", "tool_call", {"calls": [
        {"name": "birdie_send_message", "arguments": {"kind": "decision", "to": "ignored"}},
        {"name": "fixture_send", "arguments": {"priority": "p1"}},
    ]})
    out = hooks.on_pre_llm_call(conversation_history=history)
    promise, awaited = out["context"].splitlines()
    assert "no pa_desk create or update was recorded this turn" in promise
    assert awaited == (
        "Desk check: you sent a message that expects an answer (to someone, p1) but set no wait "
        "(pa_desk wait or pulse create). Register one, or say why none is needed."
    )
    promise_record, awaited_record = events(hooks)
    assert promise_record["event"] == "promise_unrecorded"
    assert awaited_record["event"] == "awaited_unwatched"
    assert awaited_record["tool"] == "fixture_send"
    assert "to" not in awaited_record


def test_awaited_unwatched_caps_logs_and_uses_one_warning(tmp_path):
    hooks, _ = make(tmp_path, "enforce", awaited_send_tools=("fixture_send",))
    history = _history("Messages sent.")
    for index in range(6):
        history[-1:-1] = _tool_messages(str(index), "birdie_send_message", {
            "kind": "question", "to": f"fixture-{index}",
        })
    out = hooks.on_pre_llm_call(conversation_history=history)
    assert len(out["context"].splitlines()) == 1
    assert "(to fixture-0, question)" in out["context"]
    assert [entry["to"] for entry in events(hooks)] == [f"fixture-{index}" for index in range(4)]


def test_new_turn_check_failure_preserves_promise_warning(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce")

    def broken(*args):
        raise RuntimeError("fixture failure")

    monkeypatch.setattr(hooks, "_turn_calls", broken)
    assert "no pa_desk create or update was recorded" in hooks.on_pre_llm_call(
        conversation_history=_history("I'll check tomorrow."),
    )["context"]


@pytest.mark.parametrize(("reply", "speech", "stale"), [
    ("MEDIA:/fixture/voice.ogg", "/fixture/voice.ogg", []),
    ("MEDIA:/fixture/voice.ogg", "Saved voice.ogg", []),
    ("MEDIA:/fixture/voice.ogg", "/fixture/not-voice.ogg", ["/fixture/voice.ogg"]),
    ("MEDIA:/fixture/voice.ogg", None, ["/fixture/voice.ogg"]),
    ("MEDIA:/fixture/voice.ogg", '{"error": "failed voice.ogg"}', ["/fixture/voice.ogg"]),
    ("MEDIA:/fixture/voice.mp3 MEDIA:/fixture/voice.ogg.bak", None, []),
    ("MEDIA:/fixture/voice.ogg/notes.mp3 MEDIA:/x/a.ogg", None, ["/x/a.ogg"]),
    ("MEDIA:/fixture/voice.ogg\nMEDIA:/fixture/other.OGG", "voice.ogg", ["/fixture/other.OGG"]),
    ("MEDIA:/fixture/voice.ogg MEDIA:/fixture/voice.ogg", None, ["/fixture/voice.ogg"]),
    ("MEDIA:/x/a.ogg.", None, ["/x/a.ogg"]),
    ("`MEDIA:/x/a.ogg`", None, ["/x/a.ogg"]),
    ("MEDIA:/x/a.ogg?x=1", None, ["/x/a.ogg"]),
    ('MEDIA: "/x/a.ogg#part".', None, ["/x/a.ogg"]),
    ("```text\nMEDIA:/x/a.ogg\n```", None, []),
])
@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_stale_voice(tmp_path, mode, reply, speech, stale):
    hooks, _ = make(tmp_path, mode)
    history = _history(reply)
    if speech is not None:
        history[1:1] = _tool_messages("speech", "text_to_speech", {}, speech)
    assert hooks.on_pre_llm_call(conversation_history=history) is None
    assert [(e["event"], e["paths"], e["would"]) for e in events(hooks)] == (
        [("stale_voice", stale, "generate a fresh voice note for this reply")] if stale else []
    )


def test_stale_voice_override_and_cap(tmp_path):
    hooks, _ = make(tmp_path, speech_tools=["fixture_speech", None])
    history = _history(" ".join(f"MEDIA:/fixture/voice-{i}.ogg" for i in range(7)))
    history[1:1] = _tool_messages("ignored", "text_to_speech", {}, "voice-1.ogg")
    history[1:1] = _tool_messages("speech", "fixture_speech", {}, "voice-0.ogg")
    hooks.on_pre_llm_call(conversation_history=history)
    assert events(hooks)[0]["paths"] == [f"/fixture/voice-{i}.ogg" for i in range(1, 5)]


def test_stale_voice_bounds_speech_result_search(tmp_path):
    hooks, _ = make(tmp_path)
    paths = [f"/fixture/voice-{i}.ogg" for i in range(33)]
    attachments = [paths[i % 31] for i in range(19_998)] + paths[31:]
    history = _history(" ".join(f"MEDIA:{path}" for path in attachments))
    names = " ".join(paths[:31])
    speech = "x" * (2_000_000 - len(names) - 1) + " " + names
    history[1:1] = _tool_messages("speech", "text_to_speech", {}, speech)
    started = perf_counter()
    hooks.on_pre_llm_call(conversation_history=history)
    assert perf_counter() - started < 0.5
    assert [e["paths"] for e in events(hooks)] == [[paths[31]]]


def _file_events(hooks):
    return [entry for entry in events(hooks) if entry["event"] == "file_unattached"]


@pytest.mark.parametrize("mode", ["off", "shadow", "enforce"])
def test_file_unattached_modes(tmp_path, mode):
    hooks, _ = make(tmp_path, mode)
    missing = tmp_path / "notes.md"
    result = hooks.on_pre_llm_call(
        conversation_history=_history(f"See {missing}"), platform="Telegram",
    )
    assert result == ({"context": (
        "Desk check: your last reply named a file the owner did not receive "
        f"({missing}: no file on disk). Attach it with a MEDIA: line, fix the path, or say why not."
    )} if mode == "enforce" else None)
    assert [{key: entry[key] for key in ("paths", "reasons", "platform", "would")}
            for entry in _file_events(hooks)] == (
        [] if mode == "off" else [{
            "paths": [str(missing)], "reasons": ["missing_on_disk"], "platform": "Telegram",
            "would": "attach each file with a MEDIA: line, or say why not",
        }]
    )


@pytest.mark.parametrize(("reply", "paths"), [
    ("See /Users/fixture/notes.md\nMEDIA:/Users/fixture/notes.md", []),
    ('See /x/a.md\nMEDIA: `/x/a.md?x=1`.', []),
    ("See /x/a.md\n**MEDIA:/x/a.md**", []),
    ("See /x/a.md\n__MEDIA:__/x/a.md__", []),
    ("See /x/a.md\n```\nMEDIA:/x/a.md\n```", ["/x/a.md"]),
    ("```text\n/Users/fixture/notes.md\n```", []),
    ("- Example\n  ```text\n  /hidden.md\n   ```\n/visible.md", ["/visible.md"]),
    ("~~~~text\n/a.md\n~~~\n/b.md\n```\n/c.md\n~~~~\n/d.md", ["/d.md"]),
    ("~~~text\n/a.md", []),
    ("See `/Users/fixture/notes.md`", ["/Users/fixture/notes.md"]),
    ("[SILENT]\nSee /Users/fixture/notes.md", []),
    ("See /Users/fixture/video.mp4", []),
    ("See https://example.invalid/a.png?record=/fixture/report.md or word/a.md", []),
    ("See (/Users/fixture/a.md.)", ["/Users/fixture/a.md"]),
    ("See **/fixture/a.md** and __/fixture/b.md__", ["/fixture/a.md", "/fixture/b.md"]),
    ("See /a.MD /a.MD /b.md /c.md /d.md /e.md", ["/a.MD", "/b.md", "/c.md", "/d.md"]),
    ("", []),
])
def test_file_unattached_paths(tmp_path, reply, paths):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_llm_call(conversation_history=_history(reply), platform="telegram") is None
    assert [entry["paths"] for entry in _file_events(hooks)] == ([paths] if paths else [])


def test_file_unattached_triple_backtick_span(tmp_path):
    hooks, _ = make(tmp_path)
    path = "/Users/fixture/missing.md"
    hooks.on_pre_llm_call(conversation_history=_history(f"```{path}```"), platform="telegram")
    event, = _file_events(hooks)
    assert event["paths"] == [path]
    assert event["reasons"] == ["inline_code"]


def test_file_unattached_existing_file(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    path = tmp_path / "notes.md"
    path.touch()
    for reply in (f"See {path}", f"See `{path}", f"See `{path}\n`", f"See ``{path}``"):
        assert hooks.on_pre_llm_call(conversation_history=_history(reply), platform="telegram") is None
    assert _file_events(hooks) == []

    missing = tmp_path / "missing.md"
    reply = f"See `notes {path}` and {missing}"
    result = hooks.on_pre_llm_call(conversation_history=_history(reply), platform="telegram")
    assert f"({path}: in code)" in result["context"]
    event, = _file_events(hooks)
    assert event["paths"] == [str(path), str(missing)]
    assert event["reasons"] == ["inline_code", "missing_on_disk"]


@pytest.mark.parametrize("tilde_in_media", [True, False])
def test_file_unattached_expands_home(tmp_path, monkeypatch, tilde_in_media):
    hooks, _ = make(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    prose, media = str(tmp_path / "x.md"), "~/x.md"
    if not tilde_in_media:
        prose, media = media, prose
    reply = f"See `{prose}`\nMEDIA:{media}"
    hooks.on_pre_llm_call(conversation_history=_history(reply), platform="telegram")
    assert _file_events(hooks) == []


def test_file_unattached_skips_paths_quoted_from_owner(tmp_path):
    hooks, _ = make(tmp_path)
    quoted = tmp_path / "quoted.md"
    new = tmp_path / "new.md"
    history = _history(f"See `{quoted}` and {new}")
    history[0]["content"] = [{"type": "text", "text": f"Can you open {quoted}?"}]
    hooks.on_pre_llm_call(conversation_history=history, platform="telegram", user_message=f"Thanks for {new}")
    assert [entry["paths"] for entry in _file_events(hooks)] == [[str(new)]]


def test_file_unattached_warns_once_per_path_per_session(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    path = tmp_path / "missing.md"
    history = _history(f"See {path}")
    assert hooks.on_pre_llm_call(conversation_history=history, platform="telegram", session_id="first")
    history += _history(f"See `{path}`")
    assert hooks.on_pre_llm_call(conversation_history=history, platform="telegram", session_id="first") is None
    assert hooks.on_pre_llm_call(conversation_history=history, platform="telegram", session_id="second")
    assert [entry["reasons"] for entry in _file_events(hooks)] == [["missing_on_disk"], ["inline_code"]]


def test_file_unattached_evicts_oldest_warning(tmp_path):
    hooks, _ = make(tmp_path, "enforce")

    def check(*indices):
        reply = " ".join(f"`{tmp_path / f'{index}.md'}`" for index in indices)
        return hooks.on_pre_llm_call(conversation_history=_history(reply), platform="telegram", session_id="fixture")

    for first in range(0, 512, 4):
        assert check(*range(first, first + 4))
    assert check(0) is None
    assert check(512)
    assert check(1) is None
    assert check(0)


@pytest.mark.parametrize(("settings", "kwargs", "path", "logged"), [
    ({}, {"platform": "cli"}, "/a.md", False),
    ({}, {"parent_session_id": "fixture-parent"}, "/a.md", False),
    ({"file_attach_senders": [42]}, {"sender_id": "42"}, "/a.md", True),
    ({"file_attach_senders": [42]}, {"sender_id": "43"}, "/a.md", False),
    ({"file_attach_check": False}, {}, "/a.md", False),
    ({"file_attach_check": 0}, {}, "/a.md", True),
    ({"file_attach_extensions": ["MP4"]}, {}, "/a.mp4", True),
    ({"file_attach_extensions": ["MP4"]}, {}, "/a.md", False),
    ({"file_attach_platforms": ["CLI"]}, {"platform": "cli"}, "/a.md", True),
    ({"file_attach_platforms": ["CLI"]}, {}, "/a.md", False),
    ({"file_attach_extensions": "mp4", "file_attach_platforms": "cli",
      "file_attach_senders": "another-sender"}, {}, "/a.md", True),
])
def test_file_unattached_settings(tmp_path, settings, kwargs, path, logged):
    hooks, _ = make(tmp_path, **settings)
    kwargs = {"platform": "telegram", **kwargs}
    hooks.on_pre_llm_call(conversation_history=_history(f"See {path}"), **kwargs)
    assert bool(_file_events(hooks)) is logged


def test_file_unattached_candidate_limit(tmp_path):
    hooks, _ = make(tmp_path)
    candidates = [f"/fixture/a{i}.md" for i in range(32)]
    attachments = "\n".join(f"MEDIA:{path}" for path in candidates[:-1])
    reply = " ".join([candidates[0]] * 40 + candidates + ["/fixture/outside.md"])
    hooks.on_pre_llm_call(conversation_history=_history(f"{reply}\n{attachments}"), platform="telegram")
    assert [entry["paths"] for entry in _file_events(hooks)] == [[candidates[-1]]]


def test_file_unattached_stat_limit_and_failure(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path)
    paths = [str(tmp_path / f"{i}.md") for i in range(33)]
    checked = []

    def isfile(path):
        checked.append(path)
        if path == paths[31]:
            raise OSError("fixture stat failure")
        return True

    with monkeypatch.context() as patch:
        patch.setattr("personal_assistant.desk_hooks.os.path.isfile", isfile)
        hooks.on_pre_llm_call(conversation_history=_history(" ".join(paths)), platform="telegram")
    assert checked == paths[:32]
    event, = _file_events(hooks)
    assert event["paths"] == [paths[31]]
    assert event["reasons"] == ["missing_on_disk"]


def test_file_unattached_warning_order(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    history = _history("I'll check tomorrow. See /fixture/a.md")
    history[1:1] = _tool_messages("send", "birdie_send_message", {"kind": "question"})
    result = hooks.on_pre_llm_call(conversation_history=history, platform="telegram")
    promise, awaited, file_warning = result["context"].splitlines()
    assert "no pa_desk create or update" in promise
    assert "expects an answer" in awaited
    assert "(/fixture/a.md: no file on disk)" in file_warning


def test_file_unattached_large_reply_timing(tmp_path):
    hooks, _ = make(tmp_path)
    paths = " ".join(f"/{index}.md" for index in range(100_000))
    reply = f"{paths}\n" + "```text\n/hidden.md\n~~~text\n" * 1000
    assert len(reply) >= 1_000_000
    history = _history(reply)
    started = perf_counter()
    hooks.on_pre_llm_call(conversation_history=history, platform="telegram")
    assert perf_counter() - started < 2.0
    assert [entry["paths"] for entry in _file_events(hooks)] == [["/0.md", "/1.md", "/2.md", "/3.md"]]


TRUNCATED = "[ASYNC DELEGATION BATCH COMPLETE — deleg_ab12cd]\nTruncated: hit MAX_ITERATIONS"


@pytest.mark.parametrize(("result", "followup", "reply", "logged"), [
    (TRUNCATED, None, "Finished.", True),
    (TRUNCATED, "spawn", "Finished.", False),
    (TRUNCATED, "status", "Finished.", True),
    (TRUNCATED, None, "Implemented partial refunds. Everything is complete.", True),
    (TRUNCATED, None, "The result is partial.", False),
    (TRUNCATED, None, "partially done", False),
    (TRUNCATED, None, None, False),
    ("Finished.", None, "Finished.", False),
])
def test_truncated_helper_delegate(tmp_path, result, followup, reply, logged):
    hooks, _ = make(tmp_path, "enforce")
    history = _history(reply) if reply is not None else _history("")[:1]
    history[1:1] = _tool_messages("helper", "delegate_task", {"action": "spawn"}, result)
    if followup:
        history[-1:-1] = _tool_messages("followup", "delegate_task", {"action": followup})
    assert hooks.on_pre_llm_call(conversation_history=history) is None
    assert [(e["event"], e["source"], e["key"], e["would"]) for e in events(hooks)] == (
        [("truncated_helper", "delegate_task", "deleg_ab12cd",
          "re-dispatch the remainder or tell the owner the result is partial")] if logged else []
    )


@pytest.mark.parametrize(("result", "logged"), [
    ({"results": [{"truncated": True, "exit_reason": "max_iterations"}]}, True),
    ({"truncated": True}, True),
    ({"exit_reason": "max_iterations"}, True),
    ({"results": [None, {"truncated": False}, {"truncated": True}]}, True),
    ({"results": [None, {"exit_reason": "max_iterations"}]}, True),
    ({"truncated": 1, "results": [{"truncated": "true", "exit_reason": "complete"}]}, False),
    ({"results": {"truncated": True}}, False),
])
def test_truncated_helper_delegate_json(tmp_path, result, logged):
    hooks, _ = make(tmp_path)
    history = _history("Finished.")
    history[1:1] = _tool_messages("helper", "delegate_task", {}, json.dumps(result))
    hooks.on_pre_llm_call(conversation_history=history)
    assert [(e["event"], e["source"], e["key"]) for e in events(hooks)] == (
        [("truncated_helper", "delegate_task", None)] if logged else []
    )


def test_truncated_helper_async_opening_not_incoming_message(tmp_path):
    hooks, _ = make(tmp_path)
    history = _history("Finished.")
    history[0]["content"] = TRUNCATED
    history.append({"role": "user", "content": "Thanks."})
    assert hooks.on_pre_llm_call(conversation_history=history) is None
    assert [(e["event"], e["source"], e["key"]) for e in events(hooks)] == [
        ("truncated_helper", "async", "deleg_ab12cd"),
    ]


@pytest.mark.parametrize("opening_async", [False, True])
@pytest.mark.parametrize("retry_truncated", [False, True])
def test_truncated_helper_uses_latest_marker(tmp_path, opening_async, retry_truncated):
    hooks, _ = make(tmp_path)
    history = _history("Finished.")
    if opening_async:
        history[0]["content"] = TRUNCATED
    else:
        history[1:1] = _tool_messages("helper", "delegate_task", {"action": "spawn"}, TRUNCATED)
    retry_result = TRUNCATED.replace("deleg_ab12cd", "deleg_ef34ab") if retry_truncated else "Finished."
    history[-1:-1] = _tool_messages("retry", "delegate_task", {"action": "spawn"}, retry_result)
    hooks.on_pre_llm_call(conversation_history=history)
    assert [(e["event"], e["source"], e["key"]) for e in events(hooks)] == (
        [("truncated_helper", "delegate_task", "deleg_ef34ab")] if retry_truncated else []
    )


def test_truncated_helper_does_not_count_dispatch_before_tool_result(tmp_path):
    hooks, _ = make(tmp_path)
    call, result = _tool_messages("helper", "delegate_task", {}, "TRUNCATED: hit max_iterations")
    other_call, other_result = _tool_messages("other", "delegate_task", {})
    call["tool_calls"].extend(other_call["tool_calls"])
    history = _history("Finished.")
    history[1:1] = [call, other_result, result]
    hooks.on_pre_llm_call(conversation_history=history)
    assert [(e["event"], e["key"]) for e in events(hooks)] == [("truncated_helper", None)]


def test_turn_checks_large_turn_timing(tmp_path):
    hooks, _ = make(tmp_path)
    reply = "MEDIA:" * 166_667 + "\n< MEDIA:/fixture/voice.ogg"
    history = _history(reply)
    call_messages = []
    for index in range(10_000):
        call_messages.extend(_tool_messages(f"call-{index}", "fixture_tool", {}))
    history[1:1] = call_messages
    started = perf_counter()
    hooks.on_pre_llm_call(conversation_history=history)
    elapsed = perf_counter() - started
    assert elapsed < 2.0
    assert [e["paths"] for e in events(hooks)] == [["/fixture/voice.ogg"]]


def test_dispatch_gate(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    args = {"tasks": [{"goal": "map the fixture"}]}
    verdict = hooks.on_pre_tool_call("delegate_task", args)
    assert verdict["action"] == "block"
    assert "pa_desk operation task" in verdict["message"]
    assert "desk:<action_id>" in verdict["message"]
    assert "pa:desk:" in verdict["message"]
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "desk:pa:desk:0123456789abcdef map"}]}) is None
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec -m x 'hi'"})["action"] == "block"
    assert hooks.on_pre_tool_call("terminal", {"command": "ls"}) is None
    assert hooks.on_pre_tool_call("delegate_task", {"action": "list"}) is None


PROBE = "codex exec 'Reply with exactly: OK!' </dev/null"


@pytest.mark.parametrize(("tool", "command", "probe"), [
    ("terminal", PROBE, True),
    ("terminal", PROBE + '; claude -p "Respond back with just: YES 2" < /dev/null', True),
    ("terminal", 'nice -n 19 codex -m fixture exec --ephemeral < /dev/null "SAY only: yes."', True),
    ("terminal", "printf fixture | cat; " + PROBE, True),
    ("terminal", PROBE + "; codex exec 'Do the fixture work' </dev/null", False),
    ("terminal", "claude -p 'Do the fixture work'; " + PROBE, False),
    ("terminal", PROBE + "; bash -c 'codex exec fixture'", False),
    ("terminal", "printf fixture | " + PROBE, False),
    ("terminal", "printf fixture | # fixture\n\n " + PROBE, False),
    ("terminal", PROBE + " | cat", True),
    ("terminal", "cd fixture && timeout 60 agy -p \"Reply with exactly: ok\" --model fixture </dev/null 2>&1 | tail -3", True),
    ("terminal", "cd fixture && timeout 90 codex exec --skip-git-repo-check -m fixture \"Reply with exactly: ok\" "
     "</dev/null 2>&1 | tail -4; echo ===; timeout 90 claude -p --model fixture \"Reply with exactly: ok\" "
     "</dev/null 2>&1 | tail -3", True),
    ("terminal", PROBE + " | codex exec 'Do the fixture work'", False),
    ("terminal", PROBE + " | " + PROBE, False),
    ("terminal", PROBE + " 2>&1 | tail -3 | claude -p 'Reply with exactly: ok' </dev/null", False),
    ("terminal", "codex exec 'Answer fix the bug' </dev/null", False),
    ("terminal", "claude -p 'Respond only to issue 42' </dev/null", False),
    ("terminal", "codex -c developer_instructions=work exec 'Reply with exactly: OK' </dev/null", False),
    ("terminal", "codex -p fixture exec 'Reply with exactly: OK' </dev/null", False),
    ("terminal", "xargs -a fixture codex exec 'Reply with exactly: OK' </dev/null", False),
    ("terminal", "CODEX_HOME=/fixture codex exec 'Reply with exactly: OK' </dev/null", False),
    ("terminal", "(" + PROBE + ";)", False),
    ("terminal", PROBE + "; c'odex' exec 'Do the fixture work'", False),
    ("terminal", PROBE + "; c\\odex exec 'Do the fixture work'", False),
    ("terminal", "co\\\ndex exec 'Reply with exactly: OK' </dev/null; ! codex exec work", False),
    ("terminal", "codex exec \\\n  'Reply with exactly: OK' </dev/null", True),
    ("terminal", PROBE + "; if claude -p 'Do the fixture work'; then echo done; fi", False),
    ("terminal", PROBE + " && < /dev/null claude -p 'Do the fixture work'", False),
    ("terminal", PROBE + " # note \\\ncodex exec 'Do the fixture work'", False),
    ("terminal", PROBE + "; zsh -c \"codex exec 'Do the fixture work'\"", False),
    ("terminal", "codex exec 'Say hello' </dev/null", False),
    ("terminal", """codex exec "Reply with exactly: $(cat x)" </dev/null""", False),
    ("terminal", """codex exec "Reply with exactly: `cat x`" </dev/null""", False),
    ("terminal", PROBE + " <(cat x)", False),
    ("terminal", PROBE + " <<EOF\nfixture\nEOF", False),
    ("terminal", "codex exec 'Reply with exactly: OK'", False),
    ("terminal", "codex exec 'Reply with exactly: one two three four' </dev/null", False),
    ("terminal", "codex exec 'Reply with exactly: abcdefghi abcdefghi abcde' </dev/null", False),
    ("terminal", "codex exec 'Reply with exactly: OK' extra </dev/null", False),
    ("terminal", "codex exec 'Reply with exactly: 'OK </dev/null", False),
    ("terminal", "codex exec resume --last 'Reply with exactly: OK' </dev/null", False),
    ("terminal", "codex exec --image fixture.png 'Reply with exactly: OK' </dev/null", False),
    ("terminal", "claude -p 'Reply with exactly: OK' --system-prompt-file fixture.txt </dev/null", False),
    ("terminal", PROBE + "; `printf 'cod%s' ex` exec 'Do the fixture work'", False),
    ("terminal", PROBE + "; $RUNNER exec 'Do the fixture work'", False),
    ("terminal", PROBE + "; $'\\x63odex' exec 'Do the fixture work'", False),
    ("terminal", PROBE + "; c=cod; $c'ex' exec 'Do the fixture work'", False),
    ("terminal", PROBE + "; co${X:+}dex exec 'Do the fixture work'", False),
    ("delegate_task", PROBE, False),
])
def test_dispatch_probe_gate(tmp_path, tool, command, probe):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    verdict = hooks.on_pre_tool_call(tool, {"command": command})
    assert verdict is None if probe else verdict["action"] == "block"
    assert [event["event"] for event in events(hooks)] == [
        "dispatch_probe" if probe else "dispatch_unregistered",
    ]


@pytest.mark.parametrize("comment", ["#" * 4000, "# " * 4000])
def test_probe_check_stays_fast_after_a_long_comment(comment):
    started = perf_counter()
    assert list(desk_hooks._shell_launches("cat f |\n" + comment + "\nsort\n" + PROBE, check_probes=True)) == [True]
    assert perf_counter() - started < 1


@pytest.mark.parametrize(("reference", "registered"), [
    ("pa:desk:0123456789abcdef", True),
    ("desk:pa:desk:0123456789abcdef", True),
    ("fixture\npa:desk:0123456789abcdef\nfixture", True),
    ("fixture\tpa:desk:0123456789abcdef", True),
    ("fixture\ndesk:pa:desk:0123456789abcdef", True),
    ("desk id handling", False),
    ("desk identity map", False),
    ("desk:fixture", False),
    ("d_fixture", False),
    ("pa:desk:0123456789abcde", False),
    ("pa:desk:0123456789abcdef0", False),
    ("pa:desk:0123456789abcdeg", False),
    ("pa:desk:0123456789ABCDEF", False),
    ("fixturepa:desk:0123456789abcdef", False),
])
def test_dispatch_requires_issued_id_shape(tmp_path, reference, registered):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    for args in ({"desk_id": reference}, {"message": reference}, {"tasks": [[{"goal": reference}]]}):
        assert (hooks.on_pre_tool_call("delegate_task", args) is None) is registered


def test_dispatch_desk_id_in_key_does_not_count(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    verdict = hooks.on_pre_tool_call("delegate_task", {"pa:desk:0123456789abcdef": "fixture"})
    assert verdict["action"] == "block"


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
    ("#/fixture/bin/codex exec", False),
    ("printf '%s' 'line one\ncodex exec fixture'", False),
    (r'bash -c "printf \"codex exec fixture\""', False),
    ("sh -c 'pgrep -f \"codex exec\"'", False),
    ("echo then codex exec fixture", False),
    ("printf fixture >| codex exec", False),
    ("cat <<EOF\ncodex exec fixture\nEOF", False),
    ("x=\"$(grep \"don't\" f)\"\ncat <<EOF\nclaude -p literal\nEOF", False),
    ("git commit -F - <<'EOF'\nclaude -p fixture\nEOF", False),
    ('cat <<~"EOF"\nagy -p fixture\nEOF', False),
    ("cat <<-EOF\nEOF suffix\nclaude -p fixture\nEOF", False),
    ("cat <<FIRST <<SECOND\ncodex exec fixture\nFIRST\nclaude -p fixture\nSECOND", False),
    ("codex exec fixture <<'EOF'\nfixture body\nEOF", True),
    ("cat <<EOF\nfixture body\nEOF\ncodex exec fixture", True),
    ("cat <<-EOF\ncodex exec literal\n\tEOF", False),
    ("cat <<-EOF\nfixture\n\tEOF\ncodex exec fixture", True),
    ("cat <<EOF\r\nfixture\r\nEOF\r\ncodex exec fixture", True),
    ("cat <<EOF\ncat <<INNER\ncodex exec fixture\nINNER", False),
    ("cat <<EOF\ncodex exec literal\n EOF", False),
    ("cat <<EOF\n$(codex exec fixture)", True),
    ("cat <<EOF\n\x60codex exec fixture\x60", True),
    ("cat <<'EOF'\n$(codex exec literal)\n\x60codex exec literal\x60", False),
    ('cat <<"E F"\ncodex exec literal\nE F', False),
    ("cat <<'E F'\ncodex exec literal\nE F\ncodex exec fixture", True),
    ("echo $((1 << SHIFT))\ncodex exec fixture\nSHIFT", True),
    ("cat <<<EOF\ncodex exec fixture\nEOF", True),
    ("cat <<EOF\nsome text $(codex exec fixture)\nEOF", True),
    ("cat <<END-OF-TEXT\nsome text \x60codex exec fixture\x60\nEND-OF-TEXT", True),
    ("cat <<'EOF'\n$(codex exec literal)\nEOF", False),
    ('cat <<"EOF"\n\x60codex exec literal\x60\nEOF', False),
    (r"cat <<EOF" + "\n" + r"\$(codex exec literal)" + "\nEOF", False),
    ("cat <<EOF\n$(printf 'codex exec literal')\nEOF", False),
    ("printf '%s' '<<EOF'\ncodex exec fixture", True),
    ("printf fixture # <<EOF\ncodex exec fixture", True),
    ('codex exec -p x "fixture"', True),
    ("  nohup codex exec fixture", True),
    ('cd x && claude -p "fixture"', True),
    ("printf fixture; agy -p fixture", True),
    ("false || claude -p fixture", True),
    ("printf fixture | codex exec fixture", True),
    ("( codex exec fixture )", True),
    ('env FIXTURE="two words" OPTION=x exec claude -p fixture', True),
    ("printf fixture\ncodex exec fixture", True),
    ("printf fixture # comment\ncodex exec fixture", True),
    ("printf fixture & codex exec fixture", True),
    ("if true; then agy -p fixture; fi", True),
    ("while true; do agy -p fixture; done", True),
    ("if false; then :; else agy -p fixture; fi", True),
    ("FIXTURE=one codex exec fixture", True),
    ('FIXTURE="two words" OPTION=x claude -p fixture', True),
    ("env codex exec fixture", True),
    ("timeout 10 codex exec fixture", True),
    ("nice agy -p fixture", True),
    ("nice -n 19 claude -p fixture", True),
    ("time codex exec fixture", True),
    ("xargs -0 -P 2 -I '{}' codex exec fixture", True),
    ("tmux new -d 'codex exec fixture'", True),
    ("tmux new-session -d -s fixture 'cd fixture && codex exec fixture'", True),
    ("codex -p prof exec fixture", True),
    ("codex -p a \\\n exec y", True),
    ("echo foo \\\ncodex exec x", False),
    # These three continuation misses are tracked in #398.
    ("# note \\\ncodex exec x", False),
    ("cat <<'EOF'\nline \\\nEOF\ncodex exec x", False),
    ("echo a\\\\\ncodex exec x", False),
    ("echo a" + "\\" * 3 + "\ncodex exec x", False),
    ("echo word#note \\\ncodex exec x", False),
    ("cat <\\\n<'EOF'\ncodex exec literal\nEOF", False),
    ("echo foo \\; codex exec x", False),
    ("codex --profile fixture exec fixture", True),
    ('codex --profile="fixture profile" exec fixture', True),
    ("echo time xargs codex exec fixture", False),
    ("xargs printf 'codex exec fixture'", False),
    ("tmux new-session -d 'printf \"codex exec fixture\"'", False),
    ("codex --profile exec --help", False),
    ("/opt/homebrew/bin/codex exec fixture", True),
    ("./fixture/bin/codex exec fixture", True),
    ("bash -c 'codex exec fixture'", True),
    ('bash -lc "cd fixture && codex exec fixture"', True),
    ("sh -c 'env FIXTURE=one agy -p fixture'", True),
])
def test_dispatch_command_position(tmp_path, command, dispatch):
    hooks, _ = make(tmp_path)
    assert hooks.on_pre_tool_call("terminal", {"command": command}) is None
    assert bool(events(hooks)) is dispatch


def test_dispatch_large_whitespace_command(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    command = "\n" * 20_000 + " \t\n" * 20_000
    start = perf_counter()
    assert hooks.on_pre_tool_call("terminal", {"command": command}) is None
    assert perf_counter() - start < 0.5
    assert not events(hooks)


@pytest.mark.parametrize(("prefix", "line", "suffix"), [
    ("cat <<-EOF\n", "codex exec literal\n", "\tEOF\r\n"),
    ('cat <<"E F"\n', "codex exec literal\n", "E F\n"),
    ("cat <<MISSING\n", "cat <<MISSING\n", ""),
    ("", "echo $((1 << SHIFT)); cat <<<fixture\n", ""),
    ("cat <<EOF\n", "text $(printf fixture) \x60printf fixture\x60\n", "EOF\n"),
    ("", "time xargs -n 1 codex -p prof --help\n", ""),
    ("", "tmux new-session -d -s fixture 'printf \"codex exec\"'\n", ""),
])
def test_dispatch_scanner_100k_lines(tmp_path, prefix, line, suffix):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    command = prefix + line * 100_000 + suffix
    start = perf_counter()
    assert hooks.on_pre_tool_call("terminal", {"command": command}) is None
    assert perf_counter() - start < 2.0
    assert not events(hooks)


def test_dispatch_scanner_unclosed_quote_with_continuations(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    command = "echo '\n" + "xargs -n a\\\n" * 16_000
    start = perf_counter()
    assert hooks.on_pre_tool_call("terminal", {"command": command}) is None
    assert perf_counter() - start < 2.0
    assert not events(hooks)


@pytest.mark.parametrize("line", [
    "codex -c a=b\\\n -c c=d\\\n",
    "xargs -n a\\\n",
    r"xargs -I \; ",
    r"A=\; ",
])
def test_dispatch_scanner_continuations_and_escaped_separators(tmp_path, line):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    command = line * 8000
    start = perf_counter()
    assert hooks.on_pre_tool_call("terminal", {"command": command}) is None
    assert perf_counter() - start < 0.5
    assert not events(hooks)


@pytest.mark.parametrize("line, repeats", [
    ("xargs -n #\\''\n", 16_000),
    ("codex -c #\\''\n", 16_000),
    ("# note \\\n", 100_000),
    ("echo fixture \\\n", 100_000),
])
def test_dispatch_scanner_comment_and_continuation_timing(tmp_path, line, repeats):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    command = line * repeats
    start = perf_counter()
    assert hooks.on_pre_tool_call("terminal", {"command": command}) is None
    assert perf_counter() - start < 0.5
    assert not events(hooks)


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


@pytest.mark.parametrize("field", ["to", "recipient", "chat_id"])
def test_delivery_failure_keeps_target(tmp_path, field):
    hooks, _ = make(tmp_path)
    hooks.on_post_tool_call("birdie_send_message", {field: "fixture-target"}, '{"error":"failed"}')
    record, = events(hooks)
    assert record[field] == "fixture-target"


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


def test_compaction_render_skipped_when_desk_disabled(tmp_path):
    hooks, _ = make(tmp_path)
    hooks.on_post_compaction(kind="summarize")
    ev = [e for e in events(hooks) if e["event"] == "compaction"]
    assert ev and ev[0]["rendered"] is False


def test_compaction_renders_desk_under_dispatch_lock(tmp_path, monkeypatch):
    import fcntl
    from personal_assistant import desk
    from personal_assistant.state import Ledger

    hooks, _ = make(tmp_path, enabled=True)
    rendered = desk.dispatch(tmp_path, {"operation": "owe", "data": {
        "recipient": "Fixture Owner", "deliverable": "Send the fixture report", "trigger": "next_contact",
        "next_at": "2000-01-08", "done_when": "Fixture Owner receives the report", "proof_kind": "message_delivered",
    }})
    assert rendered["ok"]
    output = tmp_path / "exports" / "desk" / "DESK.md"
    output.write_text("stale")
    lock = Ledger(tmp_path, read_only=True).path.with_name(".pa-desk.lock")
    original = desk._render

    def check_lock(*args):
        with lock.open("rb+") as handle, pytest.raises(BlockingIOError):
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original(*args)

    monkeypatch.setattr(desk, "_render", check_lock)
    hooks.on_post_compaction(kind="summarize")
    assert "Send the fixture report" in output.read_text()
    assert events(hooks)[-1]["rendered"] is True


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


def test_patch_guard_checks_all_header_paths(tmp_path, monkeypatch):
    hooks, plans = make(tmp_path)
    for name in ("update.md", "delete.md", "diff.md", "unreadable.md"):
        (plans / name).write_text("- tell Fixture Owner about the fixture\n")
    (plans / "unreadable.md").write_bytes(b"\xff")
    args = {"mode": "patch", "path": str(plans / "update.md"), "workdir": str(plans), "patch": (
        "*** Update File: unreadable.md\n"
        "*** Update File: update.md\n*** Add File: add.md\n*** Delete File: delete.md\n"
        "--- a/diff.md\n+++ b/diff.md\n"
    )}
    resolve = Path.resolve
    resolved = []

    def track_resolve(path, *args, **kwargs):
        resolved.append(path)
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", track_resolve)
    assert [path.name for path in hooks._plan_paths("patch", args)] == [
        "update.md", "unreadable.md", "add.md", "delete.md", "diff.md",
    ]
    assert resolved.count(plans / "diff.md") == 1
    hooks.on_pre_tool_call("patch", args, tool_call_id="fixture-patch")
    (plans / "update.md").write_text("# Fixture\n")
    (plans / "delete.md").unlink()
    (plans / "diff.md").write_text("# Fixture\n")
    (plans / "add.md").write_text("x" * (60 * 1024 + 1))
    hooks.on_post_tool_call("patch", args, "{}", tool_call_id="fixture-patch")
    assert [(e["event"], e["file"]) for e in events(hooks)] == [
        ("owed_line_dropped", "update.md"), ("plan_over_budget", "add.md"),
        ("owed_line_dropped", "delete.md"), ("owed_line_dropped", "diff.md"),
    ]


@pytest.mark.parametrize("relative", [True, False])
def test_plan_guard_other_workspace(tmp_path, relative):
    hooks, _ = make(tmp_path)
    workspace = tmp_path / "other-workspace"
    rel = Path(".hermes/plans/x.md")
    plan = workspace / rel
    plan.parent.mkdir(parents=True)
    plan.write_text("- tell Fixture Owner about the fixture\n")
    args = {"path": str(rel), "cwd": str(workspace)} if relative else {"path": str(plan)}
    hooks.on_pre_tool_call("write_file", args)
    plan.write_text("# Fixture\n")
    hooks.on_post_tool_call("write_file", args, "{}")
    assert [e["event"] for e in events(hooks)] == ["owed_line_dropped"]


def test_plan_over_budget_alone_keeps_no_before_copy(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "plan.md"
    plan.write_text("# Fixture\n")
    args = {"path": str(plan)}
    hooks.on_pre_tool_call("write_file", args)
    plan.write_text("# Fixture\n" + "x" * (60 * 1024))
    hooks.on_post_tool_call("write_file", args, "{}")
    event, = events(hooks)
    assert event["event"] == "plan_over_budget"
    assert "before_copy" not in event
    assert not hooks.history_dir.exists()


def test_plan_pending_evicts_oldest(tmp_path):
    hooks, plans = make(tmp_path)
    plan = plans / "plan.md"
    plan.write_text("- tell Fixture Owner about the fixture\n")
    args = {"path": str(plan)}
    for call_id in range(33):
        hooks.on_pre_tool_call("write_file", args, tool_call_id=str(call_id))
    assert len(hooks._pending) == 32
    plan.write_text("# Fixture\n")
    hooks.on_post_tool_call("write_file", args, "{}", tool_call_id="0")
    assert not events(hooks)
    hooks.on_post_tool_call("write_file", args, "{}", tool_call_id="1")
    assert [e["event"] for e in events(hooks)] == ["owed_line_dropped"]


@pytest.mark.parametrize("sessions, call_id", [
    (("same", "same"), None),
    (("same", "same"), ""),
    (("first", "second"), "shared-call"),
])
def test_interleaved_plan_writes_preserve_both_snapshots(tmp_path, sessions, call_id):
    hooks, plans = make(tmp_path)
    writes = []
    for i, session in enumerate(sessions):
        path = plans / f"plan-{i}.md"
        path.write_text("- tell Fixture Owner about the fixture\n")
        args = {"path": str(path)}
        ids = {"session_id": session}
        if call_id is not None:
            ids["tool_call_id"] = call_id
        hooks.on_pre_tool_call("write_file", args, **ids)
        path.write_text("# Fixture\n")
        writes.append((args, ids))

    for args, ids in reversed(writes):
        hooks.on_post_tool_call("write_file", args, "{}", **ids)

    assert [(e["event"], e["file"]) for e in events(hooks)] == [
        ("owed_line_dropped", "plan-1.md"), ("owed_line_dropped", "plan-0.md"),
    ]
    assert not hooks._pending


@pytest.mark.parametrize("call_id", ["", None])
def test_idless_plan_write_replaces_snapshot_when_post_is_missing(tmp_path, call_id):
    hooks, plans = make(tmp_path)
    path = plans / "plan.md"
    args = {"path": str(path)}
    ids = {"session_id": "same", "tool_call_id": call_id}
    path.write_text("## A\n## B\n## C\n")
    hooks.on_pre_tool_call("write_file", args, **ids)
    path.write_text("## A\n")

    hooks.on_pre_tool_call("write_file", args, **ids)
    path.write_text("## A\nFixture update\n")
    hooks.on_post_tool_call("write_file", args, "{}", **ids)

    assert not events(hooks)
    assert not hooks._pending


def test_plan_pending_keeps_every_snapshot_for_a_large_patch(tmp_path):
    hooks, plans = make(tmp_path)
    files = [plans / f"plan-{i}.md" for i in range(40)]
    for path in files:
        path.write_text("- tell Fixture Owner about the fixture\n")
    args = {"mode": "patch", "cwd": str(plans),
            "patch": "".join(f"*** Update File: {path.name}\n" for path in files)}
    for i in range(32):
        hooks.on_pre_tool_call("write_file", {"path": str(files[0])}, tool_call_id=f"old-{i}")
    hooks.on_pre_tool_call("patch", args, tool_call_id="large")
    assert len(hooks._pending) == 32
    assert len(hooks._pending[("", "large")]) == 40
    for path in files:
        path.write_text("# Fixture\n")
    hooks.on_post_tool_call("patch", args, "{}", tool_call_id="large")
    assert [entry["file"] for entry in events(hooks)] == [path.name for path in files]
    assert ("", "large") not in hooks._pending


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


PRECISION_ID = "pa:desk:0123456789abcdef"
PRECISION_AT = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(("fields", "settings", "by"), [
    ({"id": PRECISION_ID}, {}, "id"),
    ({"title": "Synthetic    report"}, {}, "title"),
    ({"title": "Synthetic report", "loop_kind": "waiting_on_them"}, {}, "title"),
    ({"title": "Synthetic report", "loop_kind": "ask_owner"}, {}, None),
    ({"source_ref": "EXAMPLE.INVALID"}, {}, "source_ref"),
    ({"loop_kind": "our_promise", "created_at": "2026-12-21T09:55:00+07:00"}, {}, None),
    ({"loop_kind": "task", "created_at": "2026-12-21T02:50:00Z"}, {}, None),
    ({"loop_kind": "waiting_on_them", "created_at": "2026-12-21T02:55:00Z"}, {}, None),
    ({"title": "report"}, {}, None),
    ({"title": "Synthetic report", "state": "closed"}, {}, None),
    ({"title": "Synthetic report", "state": "parked"}, {}, None),
    ({"loop_kind": "task", "created_at": "2026-12-21T02:55:00Z"}, {"cover_recent_minutes": 0}, None),
    ({"loop_kind": "task", "created_at": "2026-12-21T02:55:00Z"}, {"cover_recent_minutes": "10"}, None),
    ({"loop_kind": "task", "created_at": "2026-12-21T03:01:00Z"}, {}, None),
    ({"loop_kind": "task", "created_at": "invalid"}, {}, None),
])
def test_promise_cover_precision(tmp_path, monkeypatch, fields, settings, by):
    hooks, _ = make(tmp_path, "enforce", **settings)
    hooks._clock = lambda: PRECISION_AT
    row = {"state": "open", "id": "pa:desk:1111111111111111", "loop_kind": "our_promise", **fields}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    history = _history(f"I'll send the SYNTHETIC report from example.invalid: desk:{PRECISION_ID}.")
    warning = hooks.on_pre_llm_call(conversation_history=history, session_id="fixture")
    event, = events(hooks)
    if by:
        assert warning is None
        assert (event["event"], event["row"], event["by"], event["phrases"]) == (
            "promise_covered", row["id"], by, ["i'll"],
        )
    else:
        assert warning and event["event"] == "promise_unrecorded"
    assert event["source"] == hooks._source_key("fixture", history[-1], "a")


def test_precision_lookup_failures_preserve_warning_and_gate(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce", enabled=True)

    def broken():
        raise RuntimeError("fixture failure")

    monkeypatch.setattr(hooks, "_desk_rows", broken)
    assert hooks.on_pre_llm_call(conversation_history=_history("I'll check this."))
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec fixture"})["action"] == "block"
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "wake-fixture"})
    assert [event["event"] for event in events(hooks)] == [
        "promise_unrecorded", "dispatch_unregistered", "wake_change_untracked",
    ]


def test_precision_ledger_normalizes_rows_read_only(tmp_path):
    from personal_assistant.state import Ledger

    hooks, _ = make(tmp_path)
    ledger = Ledger(tmp_path)
    fields = {"desk": True, "loop_kind": "task", "title": "Fixture report", "project": "Fixture",
              "source_ref": "example.invalid", "wake": "wake-fixture", "next_at": "2026-12-22",
              "next_actor": "us"}
    written = ledger.put("action", PRECISION_ID, fields, action_type="commitment", status="active")
    row, = hooks._desk_rows()
    assert row == {"id": PRECISION_ID, "state": "open", "created_at": written["created_at"],
                   "updated_at": written["updated_at"], "last_wake": None, **{key: fields[key] for key in
                       ("title", "project", "source_ref", "wake", "loop_kind")}}


@pytest.mark.parametrize(("fields", "by"), [
    ({"title": "Synthetic report"}, "title"),
    ({"title": "Synthetic report", "loop_kind": "our_promise"}, None),
    ({"loop_kind": "task", "created_at": "2026-12-21T02:55:00Z"}, "recent"),
    ({"loop_kind": "our_promise", "created_at": "2026-12-21T02:55:00Z"}, None),
])
def test_dispatch_cover_precision(tmp_path, monkeypatch, fields, by):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    hooks._clock = lambda: PRECISION_AT
    row = {"state": "open", "id": PRECISION_ID, "loop_kind": "task", **fields}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    verdict = hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "Check the synthetic report"}]})
    event, = events(hooks)
    if by:
        assert verdict is None
        assert (event["event"], event["row"], event["by"]) == ("dispatch_covered", PRECISION_ID, by)
    else:
        assert verdict["action"] == "block"
        assert event["event"] == "dispatch_unregistered"
    assert "source" not in event


@pytest.mark.parametrize("registered", [False, True])
def test_dispatch_recent_task_covers_at_most_one_launch(tmp_path, monkeypatch, registered):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    hooks._clock = lambda: PRECISION_AT
    row = {"id": PRECISION_ID, "state": "open", "loop_kind": "task", "created_at": "2026-12-21T02:59:00Z"}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])

    if registered:
        assert hooks.on_pre_tool_call("delegate_task", {"goal": f"Check fixture A {PRECISION_ID}"}) is None
    else:
        assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture A"}) is None
        covered, = events(hooks)
        assert (covered["event"], covered["row"], covered["by"]) == ("dispatch_covered", PRECISION_ID, "recent")

    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture B"})["action"] == "block"
    assert events(hooks)[-1]["event"] == "dispatch_unregistered"

    for reply in ("I'll check fixture C.", "I'll check fixture D."):
        assert hooks.on_pre_llm_call(conversation_history=_history(reply))
    assert [event["event"] for event in events(hooks)[-2:]] == ["promise_unrecorded", "promise_unrecorded"]


def test_dispatch_registration_overwrite_does_not_release_used_row(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    hooks._clock = lambda: PRECISION_AT
    row = {"id": PRECISION_ID, "state": "open", "loop_kind": "task", "created_at": PRECISION_AT.isoformat()}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    for row_id in (PRECISION_ID, "pa:desk:1111111111111111"):
        assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture A", "desk_id": row_id}) is None

    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture B"})["action"] == "block"
    assert events(hooks)[-1]["event"] == "dispatch_unregistered"


def test_dispatch_claim_cap_preserves_used_rows(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    hooks._clock = lambda: PRECISION_AT
    row = {"id": PRECISION_ID, "state": "open", "loop_kind": "task", "created_at": PRECISION_AT.isoformat()}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture A"}) is None
    for index in range(4094):
        assert hooks._claim_recent_dispatch_row(f"pa:desk:{index:016x}")
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture B"})["action"] == "block"
    assert hooks._claim_recent_dispatch_row("pa:desk:1111111111111111")

    row["id"] = "pa:desk:2222222222222222"
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture C"})["action"] == "block"
    assert [event["event"] for event in events(hooks)] == [
        "dispatch_covered", "dispatch_unregistered", "dispatch_unregistered",
    ]


def test_dispatch_used_row_expires_from_first_use(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce", enabled=True, cover_recent_minutes=1500)
    now = PRECISION_AT
    hooks._clock = lambda: now
    row = {"id": PRECISION_ID, "state": "open", "loop_kind": "task", "created_at": now.isoformat()}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    original = {"goal": "Check fixture A", "desk_id": PRECISION_ID}
    assert hooks.on_pre_tool_call("delegate_task", original) is None
    now += timedelta(days=1)
    assert hooks.on_pre_tool_call("delegate_task", original) is None
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture B"})["action"] == "block"

    now += timedelta(seconds=1)
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture B"}) is None
    assert events(hooks)[-1]["by"] == "recent"


@pytest.mark.parametrize(("source_ref", "by"), [("github", None), ("lcm:646887", "source_ref")])
def test_source_ref_precision_applies_to_dispatch_and_promise(tmp_path, monkeypatch, source_ref, by):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    row = {"id": PRECISION_ID, "state": "open", "loop_kind": "task", "source_ref": source_ref}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    text = "check github.com for lcm:646887"

    launch = hooks.on_pre_tool_call("delegate_task", {"goal": text})
    promise = hooks.on_pre_llm_call(conversation_history=_history(f"I'll {text}."))
    dispatch_event, promise_event = events(hooks)
    if by:
        assert launch is None and promise is None
        assert (dispatch_event["event"], dispatch_event["by"]) == ("dispatch_covered", by)
        assert (promise_event["event"], promise_event["by"]) == ("promise_covered", by)
    else:
        assert launch["action"] == "block" and promise["context"]
        assert dispatch_event["event"] == "dispatch_unregistered"
        assert promise_event["event"] == "promise_unrecorded"


def test_registered_dispatch_retry_is_session_and_command_specific(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    hooks.on_pre_tool_call("terminal", {"command": f"codex exec Fixture desk: {PRECISION_ID}"},
                           session_id="fixture")
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec  fixture"}, session_id="fixture") is None
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec fixture"}, session_id="other")["action"] == "block"
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec changed"}, session_id="fixture")["action"] == "block"
    retry, *unregistered = events(hooks)
    assert (retry["event"], retry["row"]) == ("dispatch_retry", PRECISION_ID)
    assert [event["event"] for event in unregistered] == ["dispatch_unregistered"] * 2


def test_dispatch_retry_leaves_recent_task_for_unrelated_launch(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    hooks._clock = lambda: PRECISION_AT
    row = {"id": PRECISION_ID, "state": "open", "loop_kind": "task", "created_at": PRECISION_AT.isoformat()}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture A", "desk_id": "pa:desk:1111111111111111"}) is None
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture A"}) is None
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture B"}) is None
    assert hooks.on_pre_tool_call("delegate_task", {"goal": "Check fixture C"})["action"] == "block"
    assert [event["event"] for event in events(hooks)] == [
        "dispatch_retry", "dispatch_covered", "dispatch_unregistered",
    ]


def test_dispatch_retry_normalizes_multiline_nested_args(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    original = {"tasks": [{"goal": f"A\ndesk:{PRECISION_ID}\nB"}]}
    assert hooks.on_pre_tool_call("delegate_task", original) is None
    assert hooks.on_pre_tool_call("delegate_task", {"tasks": [{"goal": "A\nB"}]}) is None
    assert events(hooks)[0]["event"] == "dispatch_retry"


def test_dispatch_retry_keeps_line_breaks_as_separators(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    assert hooks.on_pre_tool_call("terminal", {"command": f"codex exec fixture pwd desk:{PRECISION_ID}"}) is None
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec fixture\npwd"})["action"] == "block"
    assert hooks.on_pre_tool_call("terminal", {"command": "codex exec   fixture pwd"}) is None
    assert [e["event"] for e in events(hooks)] == ["dispatch_unregistered", "dispatch_retry"]


@pytest.mark.parametrize(("tool", "original", "changed"), [
    ("delegate_task", {"tasks": [{"goal": "Fixture A"}]}, {"tasks": [{"goal": "Fixture A"}, {"goal": "Fixture C"}]}),
    ("delegate_task", {"goal": "Fixture A"}, {"goal": "Fixture C"}),
    ("terminal", {"command": "codex exec " + "x" * 400 + "a"}, {"command": "codex exec " + "x" * 400 + "c"}),
])
def test_dispatch_retry_requires_the_whole_launch(tmp_path, tool, original, changed):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    assert hooks.on_pre_tool_call(tool, {**original, "desk_id": PRECISION_ID}) is None
    assert hooks.on_pre_tool_call(tool, original) is None
    assert hooks.on_pre_tool_call(tool, changed)["action"] == "block"
    assert [event["event"] for event in events(hooks)] == ["dispatch_retry", "dispatch_unregistered"]


def test_dispatch_key_hashes_sorted_normalized_json_and_ignores_empty_keys(tmp_path):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    args = {"z": "CAFÉ  fixture", "A": f"desk: {PRECISION_ID} done"}
    normalized = '{"A": "done", "z": "café fixture"}'
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    assert hooks._dispatch_key("delegate_task", args) == f"delegate_task:{digest}"
    assert hooks._dispatch_key("delegate_task", {}) is None
    assert hooks._dispatch_key("delegate_task", {"!": PRECISION_ID}) is None
    assert hooks.on_pre_tool_call("delegate_task", {"desk_id": PRECISION_ID}) is None
    assert not hooks._dispatches
    assert hooks.on_pre_tool_call("delegate_task", {})["action"] == "block"


def test_dispatch_retry_cache_bound_and_full_summary(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce", enabled=True)
    hooks._clock = lambda: PRECISION_AT
    command = "codex exec " + "x" * 170
    for index in range(257):
        hooks.on_pre_tool_call("terminal", {"command": f"{command}{index}", "desk_id": f"pa:desk:{index:016x}"},
                               session_id="fixture")
    row = {"id": "pa:desk:0000000000000000", "state": "open", "loop_kind": "task",
           "created_at": PRECISION_AT.isoformat()}
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [row])
    assert len(hooks._dispatches) == 256
    assert hooks.on_pre_tool_call("terminal", {"command": command + "0"}, session_id="fixture")["action"] == "block"
    assert hooks.on_pre_tool_call("terminal", {"command": command + "1"}, session_id="fixture") is None


@pytest.mark.parametrize(("state", "wake", "event_name"), [
    ("closed", "wake-link", "wake_change_ok"),
    ("parked", "wake-link", "wake_change_ok"),
    ("open", "wake-link", "wake_change_untracked"),
    ("open", "other", "wake_change_untracked"),
    ("open", "", "wake_change_untracked"),
])
def test_wake_precision(tmp_path, monkeypatch, state, wake, event_name):
    hooks, _ = make(tmp_path, "enforce")
    monkeypatch.setattr(hooks, "_desk_rows", lambda: [{"id": PRECISION_ID, "state": state, "wake": "wake-link"}])
    assert hooks.on_pre_tool_call("pulse", {"action": "pause", "wake_id": wake}) is None
    event, = events(hooks)
    assert (event["event"], event["wake_id"], event.get("row")) == (
        event_name, wake, PRECISION_ID if wake == "wake-link" else None,
    )
    if event_name == "wake_change_ok":
        assert event["state"] == state


def test_wake_precision_prefers_open_row_with_same_stringified_id(tmp_path, monkeypatch):
    hooks, _ = make(tmp_path, "enforce")
    rows = [
        {"id": "pa:desk:1111111111111111", "state": "closed", "wake": "123"},
        {"id": PRECISION_ID, "state": "open", "wake": 123},
    ]
    monkeypatch.setattr(hooks, "_desk_rows", lambda: rows)
    assert hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "123"}) is None
    event, = events(hooks)
    assert (event["event"], event["row"]) == ("wake_change_untracked", PRECISION_ID)


@pytest.mark.parametrize(("operation", "data", "state"), [
    ("deliver", {"proof": {"receipt_ref": "fixture:done"}}, "closed"),
    ("park", {"state": "optional", "reason": "Fixture paused"}, "parked"),
    ("park", {"state": "dropped", "reason": "Fixture dropped"}, "closed"),
    ("update", {"next_at": "2026-12-23"}, "open"),
])
def test_wake_cancel_after_release(tmp_path, operation, data, state):
    from personal_assistant.desk import dispatch
    from personal_assistant.state import Ledger

    hooks, _ = make(tmp_path)
    ledger = Ledger(tmp_path)
    row_fields = {"desk": True, "loop_kind": "task", "proof_kind": "message_delivered",
                  "wake": "fixture-wake", "chase_at": "2026-12-22"}
    ledger.put("action", PRECISION_ID, row_fields)
    edited = dispatch(tmp_path, {"operation": operation, "data": {"action_id": PRECISION_ID, **data}})
    assert edited["wake"]["cancel"] == edited["fields"]["last_wake"] == "fixture-wake"
    assert edited["fields"]["wake"] is None
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "fixture-wake"})
    event, = events(hooks)
    assert (event["event"], event["row"], event["state"], event["by"]) == (
        "wake_change_ok", PRECISION_ID, state, "released",
    )

    other = "pa:desk:1111111111111111"
    ledger.put("action", other, row_fields)
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "fixture-wake"})
    event = events(hooks)[-1]
    assert (event["event"], event["row"]) == ("wake_change_untracked", other)


@pytest.mark.parametrize(("content", "canonical"), [
    ("Plain fixture reply", "Plain fixture reply"),
    ([{"z": 2, "a": "é"}], '[{"a": "é", "z": 2}]'),
    ({"z": 2, "a": "é"}, '{"a": "é", "z": 2}'),
    (None, ""),
])
def test_source_key_hashes_the_exact_message(tmp_path, content, canonical):
    hooks, _ = make(tmp_path)
    hooks._clock = lambda: PRECISION_AT
    message = {"role": "assistant", "content": content}
    digest = hashlib.sha256(f"assistant\n{canonical}".encode()).hexdigest()[:12]
    assert hooks._source_key("fixture", message, "a") == f"hermes:fixture:{digest}:1797822000000:a"


def test_turn_event_sources_use_final_assistant_message(tmp_path):
    hooks, _ = make(tmp_path)
    hooks._clock = lambda: PRECISION_AT
    history = _history("I'll send `/Users/fixture/report.pdf`.\nMEDIA:/Users/fixture/voice.ogg")
    history[1:1] = [
        *_tool_messages("helper", "delegate_task", {}, TRUNCATED),
        *_tool_messages("send", "birdie_send_message", {"kind": "question", "to": "fixture"}),
    ]
    assert hooks.on_pre_llm_call(session_id="fixture", conversation_history=history, platform="telegram") is None
    logged = events(hooks)
    assert {e["event"] for e in logged} == {
        "promise_unrecorded", "awaited_unwatched", "file_unattached", "stale_voice", "truncated_helper",
    }
    key = hooks._source_key("fixture", history[-1], "a")
    assert {e["source"] for e in logged if e["event"] != "truncated_helper"} == {key}
    assert next(e for e in logged if e["event"] == "truncated_helper")["source"] == "delegate_task"
    question = _history("Did the fixture report arrive?")
    hooks.on_pre_llm_call(session_id="fixture", conversation_history=question)
    assert events(hooks)[-1]["source"] == hooks._source_key("fixture", question[-1], "a")


def test_source_error_omits_field_preserving_warning(tmp_path):
    hooks, _ = make(tmp_path, "enforce")
    assert hooks.on_pre_llm_call(session_id="fixture", conversation_history=_history("I'll check. \ud800"))
    assert "source" not in events(hooks)[0]


@pytest.mark.parametrize("event", ["promise_unrecorded", "awaited_unwatched", "file_unattached"])
def test_warning_suffix_fields(tmp_path, event):
    template = "  {source}\n {session_id} {at} {event} {unknown}  "
    hooks, _ = make(tmp_path, "enforce", warning_suffix={event: template})
    hooks._clock = lambda: PRECISION_AT
    history = _history("I'll send `/Users/fixture/report.pdf`.")
    history[1:1] = _tool_messages("send", "birdie_send_message", {"kind": "question", "to": "fixture"})
    warning = hooks.on_pre_llm_call(session_id="fixture", conversation_history=history, platform="telegram")
    source = hooks._source_key("fixture", history[-1], "a")
    suffix = f" {source} fixture 2026-12-21T03:00:00Z {event} {{unknown}}"
    assert sum(line.endswith(suffix) for line in warning["context"].splitlines()) == 1
    assert len(warning["context"].splitlines()) == 3


def test_warning_suffix_preserves_complex_unknown_fields(tmp_path):
    unknown = "{x.y} {x:d} {x[0]} {x:>5} {x!r}"
    template = "{source} " + unknown + " {session_id!r:.4}"
    hooks, _ = make(tmp_path, "enforce", warning_suffix={"promise_unrecorded": template})
    hooks._clock = lambda: PRECISION_AT
    history = _history("I'll check the fixture.")
    warning = hooks.on_pre_llm_call(session_id="fixture", conversation_history=history)
    source = hooks._source_key("fixture", history[-1], "a")
    assert warning["context"].endswith(f" {source} {unknown} 'fix")


@pytest.mark.parametrize("settings", [{"promise_unrecorded": "{"}, {"promise_unrecorded": 1}, ["fixture"]])
def test_warning_suffix_bad_settings_are_ignored(tmp_path, settings):
    hooks, _ = make(tmp_path, "enforce", warning_suffix=settings)
    warning = hooks.on_pre_llm_call(session_id="fixture", conversation_history=_history("I'll check."))
    assert warning["context"].endswith("or say it's dropped.")


@pytest.mark.parametrize("mode", ["enforce", "shadow"])
def test_warning_suffix_is_capped_and_enforce_only(tmp_path, mode):
    hooks, _ = make(tmp_path, mode, warning_suffix={"promise_unrecorded": "x" * 300})
    warning = hooks.on_pre_llm_call(session_id="fixture", conversation_history=_history("I'll check."))
    if mode == "enforce":
        assert warning["context"].endswith(". " + "x" * 240)
    else:
        assert warning is None
    assert "x" * 240 not in json.dumps(events(hooks))


def test_released_wake_counts_only_from_a_desk_row(tmp_path):
    from personal_assistant.state import Ledger

    hooks, _ = make(tmp_path)
    fields = {"loop_kind": "task", "last_wake": "fixture-wake"}
    Ledger(tmp_path).put("action", "fixture-legacy", fields, action_type="commitment")
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "fixture-wake"})
    assert events(hooks)[-1]["event"] == "wake_change_untracked"
    Ledger(tmp_path).put("action", PRECISION_ID, {**fields, "desk": True}, action_type="commitment")
    hooks.on_pre_tool_call("pulse", {"action": "cancel", "id": "fixture-wake"})
    assert (events(hooks)[-1]["event"], events(hooks)[-1]["by"]) == ("wake_change_ok", "released")
