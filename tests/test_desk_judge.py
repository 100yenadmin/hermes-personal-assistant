import json
from datetime import datetime, timedelta, timezone
import shlex
import stat
import sys

import pytest

from personal_assistant.desk_hooks import register_desk_hooks
from personal_assistant.desk_judge_capture import append_turn, mask_text
from tools import desk_judge as judge


class Context:
    def __init__(self):
        self.hooks = {}
        self.forced = []

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def redact_text(self, text, *, force):
        self.forced.append(force)
        return text.replace("HOST_ONLY", "[host-redacted]")


def setup(root, capture=True, mode="shadow"):
    ctx = Context()
    config = {"desk_hooks": mode, "desk": {"judge_capture": capture, "delivery_tools": ["fixture-send"]}}
    hooks = register_desk_hooks(ctx, root, config.get)
    return ctx, hooks, root / "plugin-data/personal-assistant/desk-judge"


def tool_call(name, args, result, identity):
    return [{"role": "assistant", "tool_calls": [
        {"id": identity, "function": {"name": name, "arguments": json.dumps(args)}}]},
        {"role": "tool", "tool_call_id": identity, "content": json.dumps(result)}]


def finish(ctx, *tools, reply="I'll send a fixture report.", identity="finish"):
    previous = [{"role": "user", "content": "previous"}, {"role": "assistant", "content": "previous"}]
    messages = [*previous, {"role": "user", "content": "PRIVATE_ORIGINAL"}, *tools,
                {"role": "assistant", "content": reply}]
    ctx.hooks["post_llm_call"](session_id="fixture", turn_id=identity, user_message="PRIVATE_ORIGINAL",
                               assistant_response=reply, conversation_history=messages)


@pytest.mark.parametrize(("example", "secret"), [
    ("api_key=fixture-key", "fixture-key"),
    ('"access_token": "fixture string"', "fixture string"),
    ("password='fixture pass'", "fixture pass"),
    ("Authorization: Bearer fixture.abc-123==", "fixture.abc-123=="),
    ("https://fixture:example-pass@example.invalid/path", "example-pass"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----\nfixture\n-----END OPENSSH PRIVATE KEY-----", "fixture"),
    ("aZ87by2G6cV5qN2yB7w3Lo0LsW", "aZ87by2G6cV5qN2yB7w3Lo0LsW"),
    ("zfictwjsqruuvebeymsqyaqyhgpoklnre", "zfictwjsqruuvebeymsqyaqyhgpoklnre"),
    ("Verification code is 482653", "482653"),
    ("Verification code is: 482653", "482653"),
    ("OTP: 8924", "8924"),
    ("818812 is the sign-in code", "818812"),
    ("2FA Code: 18756432", "18756432"),
    ("PIN 9876", "9876"),
    ("รหัสยืนยันคือ 819492", "819492"),
    ("認証コードは 819492", "819492"),
    ("인증 코드: 819492", "819492"),
])
def test_local_masking(example, secret):
    assert secret not in mask_text(example)
    assert "[redacted]" in mask_text(example)


@pytest.mark.parametrize("text", [
    "The price is 8347 and the date is 2026-12-22. Call +1-214-555-1984.",
    "This is a release note about interoperability.",
    "Track pa:desk:1234567890abcdef or hermes:fixture:123456789abc:1798000000000:a.",
])
def test_mask_leaves_normal_text_and_structured_ids(text):
    assert mask_text(text) == text


@pytest.mark.parametrize(("enabled", "mode"), [(False, "shadow"), (True, "off")])
def test_capture_off(tmp_path, enabled, mode):
    ctx, _, directory = setup(tmp_path, enabled, mode)
    assert "post_llm_call" not in ctx.hooks
    assert not directory.exists()


def test_child_and_silent_skipped(tmp_path):
    ctx, _, directory = setup(tmp_path)
    ctx.hooks["pre_llm_call"](session_id="fixture", parent_session_id="primary")
    finish(ctx)
    finish(ctx, reply="[SILENT]")
    assert not directory.exists()


def test_capture_masks_all_fields_and_uses_finished_turn(tmp_path):
    ctx, hooks, directory = setup(tmp_path)
    hooks._clock = lambda: datetime(2026, 12, 23, 1, tzinfo=timezone(timedelta(hours=7)))
    hooks._desk_rows = lambda **_: [
        {"id": "pa:desk:1234567890abcdef", "state": "open", "title": "HOST_ONLY",
         "deliverable": "password=fixture-pass", "source_ref": "hermes:fixture:123456789abc:1798000000000:a",
         "counterparty": "OTP 482442", "loop_kind": "our_promise", "chase_at": "2026-12-23"},
        {"id": "closed", "state": "closed"},
    ]
    send = tool_call("birdie_send_message", {"to": "HOST_ONLY", "body": "token=fixture-token " + "x " * 160},
                     {"message_id": "password=fixture-receipt"}, "send")
    failed = tool_call("birdie_send_message", {}, {"ok": False}, "fail")
    terminal = tool_call("terminal", {"command": "fixture-send", "text": "Terminal fixture"}, {"exit_code": 0}, "term")
    desk = tool_call("pa_desk", {"operation": "owe"}, {"ok": True}, "desk")
    finish(ctx, *send, *failed, *terminal, *desk, reply="PIN 4774 " + "x " * 4100)
    path = directory / "turns-2026-12-22.jsonl"
    raw = path.read_text()
    record, = map(json.loads, raw.splitlines())
    assert all(value not in raw for value in ("4774", "482442", "fixture-pass", "fixture-receipt",
                                            "fixture-token", "HOST_ONLY", "PRIVATE_ORIGINAL", "previous"))
    assert record["source"].startswith("hermes:fixture:")
    row, = record["open_rows"]
    assert row["id"] == "pa:desk:1234567890abcdef"
    assert row["source_ref"] == hooks._desk_rows()[0]["source_ref"]
    assert row["next_at"] == "2026-12-23"
    assert record["desk_recorded"]
    assert len(record["reply"]) == 8000 and record["reply_truncated"]
    send, terminal = record["deliveries"]
    assert (send["tool"], send["target"], send["receipt_id"], len(send["text"])) == (
        "birdie_send_message", "[host-redacted]", "[redacted]", 300)
    assert terminal["receipt_id"] == "term"
    assert ctx.forced and all(ctx.forced)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("unsafe", ["symlink", "readable"])
def test_capture_refuses_unsafe_file(tmp_path, unsafe):
    today = datetime.now(timezone.utc).date()
    path = tmp_path / "turns" / f"turns-{today}.jsonl"
    path.parent.mkdir(mode=0o700)
    original = tmp_path / "other" if unsafe == "symlink" else path
    original.write_text("untouched")
    if unsafe == "symlink":
        path.symlink_to(original)
    else:
        path.chmod(0o644)
    with pytest.raises(OSError):
        append_turn(path.parent, today, {"reply": "fixture"})
    assert original.read_text() == "untouched"


def test_masking_failure_saves_nothing(tmp_path):
    ctx, hooks, directory = setup(tmp_path)

    def fail(*_, **__):
        raise RuntimeError("PRIVATE_EXCEPTION")

    ctx.redact_text = fail
    finish(ctx)
    assert not directory.exists()
    log = hooks.log_path.read_text()
    assert "judge_capture_skipped" in log
    assert "PRIVATE_EXCEPTION" not in log


def test_prune_on_capture_and_registration(tmp_path):
    ctx, hooks, directory = setup(tmp_path)
    now = datetime.now(timezone.utc)
    hooks._clock = lambda: now - timedelta(days=8)
    finish(ctx)
    old, = directory.iterdir()
    unrelated = directory / "turns-1999-01-01.jsonl.bak"
    unrelated.touch()
    hooks._clock = lambda: now - timedelta(days=1)
    finish(ctx, identity="boundary")
    assert old.exists()
    hooks._clock = lambda: now
    finish(ctx, identity="now")
    assert not old.exists()
    assert unrelated.exists()
    old.touch()
    setup(tmp_path)
    assert not old.exists()
    events = [json.loads(line) for line in hooks.log_path.read_text().splitlines()]
    assert events[-1]["event"] == "judge_prune"
    assert events[-1]["count"] == 1
    assert events[-1]["oldest"] == (now.date() - timedelta(days=1)).isoformat()


@pytest.fixture
def fake(tmp_path):
    home = tmp_path / "codex"
    home.mkdir()
    script = tmp_path / "fake_codex.py"
    script.write_text("""
import json, os, pathlib, subprocess, sys, time
args = sys.argv[2:]
assert args[0] == "exec" and args[-1] == "-"
assert args[args.index("-s")+1] == "read-only"
assert args[args.index("-m")+1] == "gpt-6.2-sol"
assert "model_reasoning_effort=medium" in args
assert {"--ephemeral", "--ignore-user-config", "--skip-git-repo-check"} <= set(args)
assert pathlib.Path.cwd() == pathlib.Path(args[args.index("-C")+1]).resolve()
assert not list(pathlib.Path.cwd().iterdir())
assert "DESK_JUDGE_TEST_SECRET" not in os.environ
assert "CODEX_HOME" in os.environ or "project_doc_max_bytes=0" in args
assert "untrusted data" in sys.stdin.read()
out = pathlib.Path(args[args.index("-o")+1])
mode = sys.argv[1]
if mode == "exit":
    sys.exit(1)
if mode == "timeout":
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"]).wait()
if mode == "bad":
    out.write_text("{")
else:
    cover = {"kind": "row", "id": "invented" if mode == "invented" else "pa:desk:1234567890abcdef"}
    if mode == "delivery":
        cover = {"kind": "delivery", "id": "fixture-receipt"}
    if mode == "uncovered":
        cover = {"kind": "none", "id": ""}
    out.write_text(json.dumps(dict(commitment=True, ask=False, covered_by=cover, reason="fixture")))
""")
    return home, [sys.executable, str(script)]


@pytest.mark.parametrize(("mode", "error", "kind"), [
    ("good", None, "row"), ("delivery", None, "delivery"), ("invented", None, "none"),
    ("exit", "exit_1", None), ("bad", "invalid_or_missing_output", None), ("timeout", "timeout", None),
])
def test_judge_fake_routes_and_validates_cover(fake, mode, error, kind, monkeypatch):
    home, command = fake
    monkeypatch.setenv("DESK_JUDGE_TEST_SECRET", "synthetic")
    turn = {"open_rows": [{"id": "pa:desk:1234567890abcdef"}],
            "deliveries": [{"receipt_id": "fixture-receipt"}]}
    verdict, outcome = judge.judge_turn(turn, [*command, mode], home, timeout=0.4 if mode == "timeout" else 5)
    assert outcome == error
    if kind:
        assert verdict["covered_by"]["kind"] == kind
    else:
        assert verdict is None


def test_labelled_bar_and_misses(fake, tmp_path, capsys):
    home, command = fake
    path = tmp_path / "labels.jsonl"
    cases = [{"hook": "promise_unrecorded", "label": i < 13,
              "messages": [{"role": "assistant", "content": "I'll send it."}]} for i in range(13)]
    cases += [{"hook": "ask_unrecorded", "label": False,
               "messages": [{"role": "assistant", "content": "Finished."}]}] * 16
    path.write_text("\n".join(map(json.dumps, cases)))
    args = ["--labelled", str(path), "--codex-home", str(home), "--json", "--codex-cmd"]
    assert judge.main([*args, shlex.join([*command, "uncovered"])]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["pass"] and report["total"]["judge"]["tp"] == 13
    assert report["checks"]["promise_unrecorded"]["rules"]["recall"] == 1
    assert report["checks"]["ask_unrecorded"]["judge"]["n"] == 16
    assert report["prompt_sha256"] == judge.PROMPT_SHA
    path.write_text(json.dumps(cases[0]) + "\n")
    assert judge.main([*args, shlex.join([*command, "exit"])]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["not_judged"] == 1 and report["misses"][0]["status"] == "not_judged"
    assert report["total"]["judge"]["n"] == 0


@pytest.mark.parametrize("forbidden", ["config.toml", "AGENTS.md", "AGENTS.override.md"])
def test_refuse_dirty_codex_home(fake, tmp_path, forbidden):
    home, _ = fake
    (home / forbidden).touch()
    with pytest.raises(SystemExit) as exc:
        judge.main(["--labelled", str(tmp_path / "unused.jsonl"), "--codex-home", str(home)])
    assert exc.value.code == 2


def test_blind_export_is_shuffled_without_rules_or_verdicts_and_prunes(fake, tmp_path, capsys, monkeypatch):
    _, command = fake
    monkeypatch.setenv("CODEX_HOME", "/should-not-be-passed")
    today = datetime.now(timezone.utc).date()
    directory = tmp_path / "turns"
    def save(day, text, recorded=False):
        append_turn(directory, day, {"at": day.isoformat(), "reply": text, "reply_truncated": False,
                                     "desk_recorded": recorded, "open_rows": [], "deliveries": []})

    save(today - timedelta(days=8), "Old")
    save(today, "I'll send the fixture report.")
    save(today, "I'll send the other report.", recorded=True)
    for i in range(25):
        save(today, f"Report {i} is done.")
    out = tmp_path / "blind"
    assert judge.main(["--turns", str(directory), "--blind-export", str(out), "--json",
                       "--codex-cmd", shlex.join([*command, "uncovered"])]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["judge_prune"] == {"count": 1, "oldest": today.isoformat()}
    assert "may still load" in report["launcher_warning"]
    assert len(list(directory.iterdir())) == 1
    blind = [json.loads(line) for line in (out / "blind-turns.jsonl").read_text().splitlines()]
    sealed = [json.loads(line) for line in (out / "sealed-verdicts.jsonl").read_text().splitlines()]
    assert len(blind) == len(sealed) == 21
    assert all(set(row) == {"sample_id", "at", "reply", "reply_truncated", "open_rows", "deliveries"} for row in blind)
    flagged, = [row for row in sealed if row["rules"]]
    assert 1 < flagged["sample_id"] < 21
    assert blind[flagged["sample_id"] - 1]["reply"] == "I'll send the fixture report."
    assert flagged["verdict"]["commitment"]
    assert stat.S_IMODE((out / "sealed-verdicts.jsonl").stat().st_mode) == 0o600
