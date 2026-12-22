import json
from datetime import datetime, timedelta, timezone
import re
import shlex
import stat
from pathlib import Path
from threading import Barrier, Lock
from time import perf_counter
import sys

import pytest

from personal_assistant.desk_hooks import register_desk_hooks
from personal_assistant.desk_judge_capture import append_turn, mask_text, turn_record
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


def setup(root, capture=True, mode="shadow", **desk):
    ctx = Context()
    config = {"desk_hooks": mode, "desk": {"judge_capture": capture, "delivery_tools": ["fixture-send"], **desk}}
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
    ("Your verification code:\n\n482913", "482913"),
    ("Your code is 482 913", "482 913"),
    ("code: 482-913", "482-913"),
    ("G-482913 is your Google verification code", "482913"),
    ("password is Tulip77x", "Tulip77x"),
    ("the password for the wifi is Tulip77x", "Tulip77x"),
    ("pw: Tulip77x", "Tulip77x"),
    ("passcode 482913", "482913"),
    ("one-time code 4829", "4829"),
    ("token abc123short", "abc123short"),
    ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
    ("sk-proj-Ab12Cd34Ef56", "Ab12Cd34Ef56"),
    ("ghp_16C7e42F292c6912E7", "16C7e42F292c6912E7"),
    ("xoxb-123-456-abcDEF", "123-456-abcDEF"),
    ("인증번호 482913", "482913"),
    ("비밀번호는 tulip77 입니다", "tulip77"),
    ("รหัส OTP คือ 482913", "482913"),
    ("認証コードは482913です", "482913"),
    ("cookie: session=abc123; other=def456", "def456"),
    ("https://x.example/reset?token=abc123", "abc123"),
    ("CVV 482", "482"),
    ("card 4111 1111 1111 1111", "4111"),
    ("card 4111--1111  1111-1111", "4111"),
    ("code: AB12CD", "AB12CD"),
])
def test_local_masking(example, secret):
    assert secret not in mask_text(example)
    assert "[redacted]" in mask_text(example)


@pytest.mark.parametrize("example", [
    'Your code is **482913**',
    'Your code: `482913`',
    'login code\n\n**482913**',
    'Use 482913 as your verification code',
    'Enter 482913 to sign in',
    '482913 is your WhatsApp code',
    'Your Grab activation code (GAC) is 482913',
    'OTP: 482 913.',
    'verification code — 482913',
    'The code they sent: 482913',
    'code AB12-CD34',
    'sign-in code is AB12CD',
    'Password - Tulip77x',
    'password → Tulip77x',
    'Password:\nTulip77x',
    'Password: **Tulip77x**',
    "my password's Tulip77x",
    'login: sam / password: Tulip77x',
    'passphrase: correct horse tulip77x',
    'pass: Tulip77x',
    'รหัสผ่าน: Tulip77x',
    'รหัสผ่านคือ Tulip77x',
    'รหัสคือ 482913',
    'パスワードは Tulip77x です',
    'パスワード: Tulip77x',
    '비밀번호: Tulip77x',
    'api key sk-ant-api03-Ab12Cd34',
    'AKIAIOSFODNN7EXAMPLE',
    'secret is Tulip77x',
    'client_secret=Tulip77x',
    "refresh_token: 'Tulip77x'",
    'AIzaSyA12Cd34Ef56Gh78',
    'glpat-Ab12Cd34Ef56',
    'PIN: 4829',
    'the door PIN is 4829',
    'backup codes: 4829 1033 7741',
    'card ending exp 4111-1111-1111-1111',
    'bot token 123456789:AAHab12Cd34Ef56Gh78Ij',
    'otpauth://totp/x?secret=TULIP77X',
    '{"password": "Tulip77x"}',
    'Here it is: 482913',
])
def test_masking_by_distance_from_a_secret_word(example):
    masked = mask_text(example)
    assert not re.search(r"482|913|1033|7741|4111|4829|AB12|CD34|AKIA|TULIP77X", masked, re.I), masked


@pytest.mark.parametrize("text", [
    "The price is 8347 and the date is 2026-12-22. Call +1-214-555-1984.",
    "This is a release note about interoperability.",
    "Track pa:desk:1234567890abcdef or hermes:fixture:123456789abc:1798000000000:a.",
    "Dinner is 4800 baht on 2026-12-24",
    "I'll call you at 1900",
    "Flight TG 6421 lands 14:05",
    "Confirmed: pa:desk:0123456789abcdef",
    "room 1204",
    "commit a5daaf0",
    "error code 404",
    "key takeaway: ship it",
    "reference 4111 1111 1111 1112",
])
def test_mask_leaves_normal_text_and_structured_ids(text):
    assert mask_text(text) == text


@pytest.mark.parametrize("piece", [" ", "7", "-", "code ", "code 482- ", "hermes:", "token "])
def test_local_masking_is_bounded(piece):
    text = (piece * 50_000)[:50_000]
    start = perf_counter()
    mask_text(text)
    assert perf_counter() - start < 0.2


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


@pytest.mark.parametrize("unsafe", ["symlink", "readable", "hardlink", "folder"])
def test_capture_refuses_unsafe_file(tmp_path, unsafe):
    today = datetime.now(timezone.utc).date()
    path = tmp_path / "turns" / f"turns-{today}.jsonl"
    path.parent.mkdir(mode=0o700)
    original = tmp_path / "other" if unsafe in ("symlink", "hardlink") else path
    original.write_text("untouched")
    original.chmod(0o600)
    if unsafe == "symlink":
        path.symlink_to(original)
    elif unsafe == "hardlink":
        path.hardlink_to(original)
    elif unsafe == "folder":
        path.parent.chmod(0o755)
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
    home = tmp_path / "login-home"
    home.mkdir()
    (home / "auth.json").write_text("fixture login")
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
assert set(os.environ) <= {"PATH", "HOME", "LANG", "TMPDIR", "CODEX_HOME", "LC_CTYPE",
                          "__CF_USER_TEXT_ENCODING", "PWD", "SHLVL", "_"}
clean = pathlib.Path(os.environ["CODEX_HOME"])
assert [p.name for p in clean.iterdir()] == ["auth.json"]
assert (clean / "auth.json").is_symlink()
assert (clean / "auth.json").read_text() == "fixture login"
assert "--json" in args
expected_features = ("apps", "plugins", "multi_agent", "multi_agent_v2", "shell_tool", "unified_exec",
                     "goals", "image_generation", "computer_use", "browser_use")
expected_instructions = ("apps_instructions", "permissions_instructions", "environment_context",
                         "collaboration_mode_instructions")
assert {f"features.{key}=false" for key in expected_features} <= set(args)
assert {f"include_{key}=false" for key in expected_instructions} <= set(args)
assert "web_search=disabled" in args
stdin = sys.stdin.read()
assert "untrusted data" in stdin
assert "maxLength" not in pathlib.Path(args[args.index("--output-schema")+1]).read_text()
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
        cover = {"kind": "delivery", "id": "delivery-1"}
    if mode == "uncovered":
        cover = {"kind": "none", "id": ""}
    reason = "long fixture reason " * 20 if mode == "long" else "fixture"
    out.write_text(json.dumps({"items": [{"type": "commitment", "what": "fixture", "covered_by": cover}], "reason": reason}))
if mode == "turn_failed":
    print(json.dumps({"type": "turn.failed"}))
if mode == "rerouted":
    print(json.dumps({"type": "item.completed", "item": {"type": "error", "message": "model rerouted: a -> b"}}))
if mode == "retried":
    print(json.dumps({"type": "error", "message": "stream error, retrying"}))
if mode != "missing_usage":
    print(json.dumps({"usage": {"input_tokens": 1, "cached_input_tokens": 0, "output_tokens": 1}}))
    print(json.dumps({"usage": {"input_tokens": 1000, "cached_input_tokens": 200, "output_tokens": 100}}))
    print(json.dumps({"type": "done"}))
if mode == "receipt":
    pathlib.Path(sys.argv[0] + ".receipt").write_text(json.dumps(
        {"clean": str(clean), "login": str((clean / "auth.json").readlink()), "prompt": stdin}))
""")
    return home, [sys.executable, str(script)]


@pytest.mark.parametrize(("mode", "error", "kind"), [
    ("good", None, "row"), ("delivery", None, "delivery"), ("invented", None, "none"), ("long", None, "row"), ("missing_usage", None, "row"),
    ("exit", "exit_1", None), ("bad", "invalid_or_missing_output", None), ("timeout", "timeout", None),
    ("turn_failed", "turn_failed", None), ("rerouted", "wrong_model", None), ("retried", None, "row"),
])
def test_judge_fake_routes_and_validates_cover(fake, mode, error, kind, monkeypatch):
    home, command = fake
    monkeypatch.setenv("DESK_JUDGE_TEST_SECRET", "synthetic")
    turn = {"open_rows": [{"id": "pa:desk:1234567890abcdef"}],
            "deliveries": [{"id": "delivery-1", "receipt_id": "fixture-receipt"}]}
    verdict = judge.judge_turn(turn, "codex", [*command, mode], home, timeout=0.4 if mode == "timeout" else 5)
    assert verdict["status"] == ("judged" if kind else "not_judged")
    if kind:
        assert verdict["items"][0]["covered_by"]["kind"] == kind
        assert verdict["uncovered"] == (["commitment"] if kind == "none" else [])
        assert verdict["cache_write_tokens"] == "unknown"
        if mode == "missing_usage":
            assert verdict["input_tokens"] == verdict["cost_usd"] == "unknown"
        else:
            assert verdict["input_tokens"] == 1000
            assert verdict["cached_input_tokens"] == 200
            assert verdict["output_tokens"] == 100
            assert verdict["cost_usd"] == pytest.approx(0.00262)
        assert len(verdict["reason"]) == (120 if mode == "long" else 7)
    else:
        assert verdict["reason"] == error and verdict["items"] is None and verdict["uncovered"] is None


def test_labelled_bar_and_misses(fake, tmp_path, capsys):
    home, command = fake
    path = tmp_path / "labels.jsonl"
    cases = [{"hook": "promise_unrecorded", "label": i < 13,
              "messages": [{"role": "assistant", "content": "I'll send it."}]} for i in range(13)]
    cases += [{"hook": "ask_unrecorded", "label": False,
               "messages": [{"role": "assistant", "content": "Finished."}]}] * 16
    path.write_text("\n".join(map(json.dumps, cases)))
    args = ["--judge", "codex", "--labelled", str(path), "--codex-home", str(home), "--json", "--codex-cmd"]
    assert judge.main([*args, shlex.join([*command, "uncovered"])]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["pass"] and report["total"]["judge"]["tp"] == 13
    assert report["per_judged_turn"]["cost_usd"]["mean"] == pytest.approx(0.00262)
    assert report["per_judged_turn"]["cost_usd"]["total"] == pytest.approx(29 * 0.00262)
    assert report["codex_list_price_date"] == "2026-11-10"
    assert report["checks"]["promise_unrecorded"]["rules"]["recall"] == 1
    assert report["checks"]["ask_unrecorded"]["judge"]["n"] == 16
    assert report["prompt_sha256"] == judge.PROMPT_SHA
    path.write_text(json.dumps(cases[0]) + "\n")
    assert judge.main([*args, shlex.join([*command, "exit"])]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["not_judged"] == 1 and report["misses"][0]["status"] == "not_judged"
    assert report["total"]["judge"]["n"] == 0


def test_codex_home_isolation(fake, tmp_path, capsys):
    home, command = fake
    for name in ("config.toml", "AGENTS.md", "AGENTS.override.md"):
        (home / name).write_text("must not load")
    path = tmp_path / "labels.jsonl"
    path.write_text(json.dumps({"hook": "promise_unrecorded", "label": False, "messages": []}))
    judge.main(["--judge", "codex", "--labelled", str(path), "--codex-home", str(home),
                "--codex-cmd", shlex.join([*command, "receipt"]), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["not_judged"] == 0
    receipt = json.loads(Path(command[-1] + ".receipt").read_text())
    assert Path(receipt["login"]) == home / "auth.json"
    assert not Path(receipt["clean"]).parent.exists()


def test_judging_requires_explicit_route(tmp_path):
    with pytest.raises(SystemExit) as exc:
        judge.main(["--labelled", str(tmp_path / "unused.jsonl")])
    assert exc.value.code == 2


def test_blind_export_is_shuffled_without_rules_or_verdicts_and_deletes_nothing(fake, tmp_path, capsys, monkeypatch):
    home, command = fake
    monkeypatch.setenv("CODEX_HOME", str(home))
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
    assert judge.main(["--judge", "codex", "--turns", str(directory), "--blind-export", str(out), "--json",
                       "--codex-cmd", shlex.join([*command, "uncovered"])]) == 0
    report = json.loads(capsys.readouterr().out)
    assert "clean_codex.sh" in report["launcher_warning"]
    assert report["day"] == today.isoformat()
    assert len(list(directory.iterdir())) == 2  # The old day is still there.
    blind = [json.loads(line) for line in (out / "blind-turns.jsonl").read_text().splitlines()]
    sealed = [json.loads(line) for line in (out / "sealed-verdicts.jsonl").read_text().splitlines()]
    assert len(blind) == len(sealed) == 21
    assert all(set(row) == {"sample_id", "key", "at", "reply", "reply_truncated", "open_rows", "deliveries"} for row in blind)
    flagged, = [row for row in sealed if row["rules"]]
    assert 1 < flagged["sample_id"] < 21
    assert blind[flagged["sample_id"] - 1]["reply"] == "I'll send the fixture report."
    assert flagged["commitment"] and flagged["format"] == "pa-desk-verdict/2"
    assert stat.S_IMODE((out / "sealed-verdicts.jsonl").stat().st_mode) == 0o600


def test_prune_logs_first_capture_registration_deletion_and_error(tmp_path, monkeypatch):
    ctx, hooks, directory = setup(tmp_path)
    now = datetime.now(timezone.utc)
    hooks._clock = lambda: now
    finish(ctx)
    finish(ctx, identity="quiet")
    (directory / f"turns-{now.date() - timedelta(days=8)}.jsonl").touch()
    finish(ctx, identity="deletion")
    now += timedelta(days=1)
    finish(ctx, identity="new-day")

    def denied(*_):
        raise PermissionError("fixture")

    monkeypatch.setattr("personal_assistant.desk_judge_capture.prune_days", denied)
    finish(ctx, identity="error")
    events = [entry for line in hooks.log_path.read_text().splitlines()
              if (entry := json.loads(line))["event"] == "judge_prune"]
    assert [event["count"] for event in events] == [0, 0, 1, 0, None]
    assert events[-1]["error"] == "PermissionError"


@pytest.mark.parametrize(("setting", "kept", "logged"), [
    ({}, [0, 7], 7), ({"judge_keep_days": 1}, [0], 1), ({"judge_keep_days": 30}, [0, 7, 8, 30], 30),
    ({"judge_keep_days": "keep"}, [0, 7, 8, 30, 400], "keep"),
    *(({"judge_keep_days": bad}, [0, 7, 8, 30, 400], "keep") for bad in (None, 0, -1, True, 1.5, "7", "forever")),
])
def test_retention_setting(tmp_path, setting, kept, logged):
    ctx, hooks, directory = setup(tmp_path, **setting)
    today = datetime.now(timezone.utc).date()
    for age in (0, 7, 8, 30, 400):
        append_turn(directory, today - timedelta(days=age), {"reply": str(age)})
    finish(ctx)
    left = sorted((today - datetime.strptime(path.name[6:16], "%Y-%m-%d").date()).days for path in directory.iterdir())
    assert left == kept
    for age in (8, 30, 400):
        append_turn(directory, today - timedelta(days=age), {"reply": str(age)})
    setup(tmp_path, **setting)
    assert len(list(directory.iterdir())) == len(kept)
    event = json.loads(hooks.log_path.read_text().splitlines()[-1])
    assert event["event"] == "judge_prune" and event["keep_days"] == logged
    assert ("error" in event) == (setting.get("judge_keep_days", 7) not in (1, 7, 30, "keep")
                                  or setting.get("judge_keep_days") is True)


def test_losing_the_setting_while_running_deletes_nothing(tmp_path):
    ctx = Context()
    desk = {"judge_capture": True, "judge_keep_days": "keep"}
    config = {"desk_hooks": "shadow", "desk": desk}
    register_desk_hooks(ctx, tmp_path, config.get)
    directory, today = tmp_path / "plugin-data/personal-assistant/desk-judge", datetime.now(timezone.utc).date()
    append_turn(directory, today - timedelta(days=400), {"reply": "old"})
    del config["desk"]
    finish(ctx)
    assert len(list(directory.iterdir())) == 2


def install_fake_claude(tmp_path, monkeypatch, mode="good"):
    binary = tmp_path / "claude"
    binary.write_text(f"#!{sys.executable}\nmode = {mode!r}\n" + """
import json, os, pathlib, sys
args = sys.argv[1:]
assert args[:-3] == ["-p", "--safe-mode", "--tools", "", "--strict-mcp-config",
                     "--no-session-persistence", "--model", "claude-sonnet-5-6", "--effort", "low",
                     "--output-format", "json", "--system-prompt"]
assert args[-2] == "--json-schema"
assert "--fallback-model" not in args and "maxLength" not in args[-1]
assert not list(pathlib.Path.cwd().iterdir())
assert os.environ["CLAUDE_CODE_MAX_RETRIES"] == "0"
assert set(os.environ) <= {"PATH", "HOME", "USER", "LANG", "TMPDIR", "CLAUDE_CODE_MAX_RETRIES",
                          "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
prompt = sys.stdin.read()
assert "untrusted data" in prompt
pathlib.Path(__file__ + ".prompt").write_text(prompt)
answer = {"items": [{"type": "commitment", "what": "Send the fixture report",
                     "covered_by": {"kind": "row", "id": "pa:desk:1234567890abcdef"}}],
          "reason": "The open row tracks the report."}
result = {"subtype": "success", "is_error": mode == "is_error", "structured_output": answer,
          "modelUsage": {"claude-sonnet-5-6": {}}, "total_cost_usd": 0.0007,
          "usage": {"input_tokens": 20, "cache_read_input_tokens": 10, "cache_creation_input_tokens": 5,
                    "output_tokens": 30}}
if mode == "missing":
    del result["structured_output"]
if mode == "wrong_model":
    result["modelUsage"]["other-model"] = {}
if mode == "missing_metrics":
    del result["usage"], result["total_cost_usd"]
print(json.dumps(result))
sys.exit(int(mode == "exit"))
""")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    for key in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR", "CODEX_HOME",
                "CLAUDE_CODE_MAX_RETRIES", "DESK_JUDGE_TEST_SECRET"):
        monkeypatch.setenv(key, "fixture")
    return binary.with_suffix(".prompt")


@pytest.mark.parametrize(("mode", "status", "reason"), [
    ("good", "judged", "The open row tracks the report."),
    ("is_error", "not_judged", "claude_error"), ("exit", "not_judged", "exit_1"),
    ("wrong_model", "not_judged", "wrong_model"), ("missing", "not_judged", "invalid_verdict"),
    ("missing_metrics", "judged", "The open row tracks the report."),
])
def test_claude_route(tmp_path, monkeypatch, mode, status, reason):
    install_fake_claude(tmp_path, monkeypatch, mode)
    run = judge._run

    def check_environment(argv, prompt, env, cwd, timeout):
        assert set(env) <= {"PATH", "HOME", "USER", "LANG", "TMPDIR", "CLAUDE_CODE_MAX_RETRIES"}
        return run(argv, prompt, env, cwd, timeout)

    monkeypatch.setattr(judge, "_run", check_environment)
    result = judge.judge_turn({"reply": "I'll send it."}, "claude")
    assert result["status"] == status and result["reason"] == reason
    assert (result["model"], result["effort"]) == ("claude-sonnet-5-6", "low")
    metrics = [result[key] for key in ("input_tokens", "cached_input_tokens", "cache_write_tokens",
                                       "output_tokens", "cost_usd")]
    assert metrics == (["unknown"] * 5 if mode == "missing_metrics" else [20, 10, 5, 30, 0.0007])


def test_launcher_creates_clean_home_inside_launcher(fake, tmp_path, monkeypatch, capsys):
    home, command = fake
    (home / "AGENTS.md").write_text("must not load")
    executable = tmp_path / "codex"
    executable.write_text(f"#!{sys.executable}\nimport os, sys\nos.execv(sys.executable, "
                          f"[sys.executable, {command[-1]!r}, 'receipt', *sys.argv[1:]])\n")
    executable.chmod(0o700)
    launcher = tmp_path / "launcher"
    launcher.write_text(f'#!/bin/sh\nexport CODEX_HOME={shlex.quote(str(home))}\n'
                        'test "$1" = -- || exit 1\nshift\nexec "$@"\n')
    launcher.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + ":/usr/bin:/bin")
    monkeypatch.delenv("CODEX_HOME", raising=False)
    path = tmp_path / "labels.jsonl"
    path.write_text(json.dumps({"hook": "promise_unrecorded", "label": False, "messages": []}))
    judge.main(["--judge", "codex", "--labelled", str(path), "--codex-cmd",
                shlex.join([str(launcher), "--", "tools/clean_codex.sh"]), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["not_judged"] == 0 and "launcher_warning" not in report
    receipt = json.loads(Path(command[-1] + ".receipt").read_text())
    assert Path(receipt["login"]) == home / "auth.json"
    assert not Path(receipt["clean"]).parent.exists()


@pytest.mark.parametrize(("passes", "cost"), [
    ((True, True), 0.4), ((True, False), 0.4), ((False, False), 1.4), ((True, True), "unknown"), ((True, "old bar"), 0.4),
])
def test_compare_reports_numbers_without_choosing(tmp_path, capsys, passes, cost):
    paths = []
    for route, passed, mean in zip(("codex", "claude"), passes, (1.0, cost), strict=True):
        report = {"judge": route, "model": judge.ROUTES[route][0], "pass": bool(passed), "not_judged": 0,
                  "prompt_sha256": judge.PROMPT_SHA, "input_sha256": "fixture",
                  "total": {"judge": {"precision": 0.9, "recall": 0.84 if passed == "old bar" else 0.9, "tp": 12}},
                  "per_judged_turn": {"cost_usd": {"mean": mean}, "seconds": {"mean": 3.2}}}
        path = tmp_path / f"{route}.json"
        path.write_text(json.dumps(report))
        paths.append(str(path))
    assert judge.main(["--compare", *paths, "--json"]) == 0
    compared = json.loads(capsys.readouterr().out)
    assert "choice" not in compared
    assert [route["pass"] for route in compared["routes"]] == [passed is True for passed in passes]
    assert compared["routes"][0]["real_ones_kept"] == 12
    assert compared["routes"][1]["seconds_per_turn"] == 3.2
    assert compared["routes"][1]["cost_per_turn_usd"] == cost


@pytest.mark.parametrize("mismatch", ["prompt_sha256", "input_sha256"])
def test_compare_refuses_different_inputs(mismatch):
    first = {"prompt_sha256": "prompt", "input_sha256": "input"}
    with pytest.raises(ValueError, match=mismatch):
        judge.compare_reports(first, dict(first, **{mismatch: "different"}))


def test_same_prompt_shape_for_labelled_and_live(fake, tmp_path, monkeypatch):
    ctx, hooks, directory = setup(tmp_path)
    row = {"id": "pa:desk:1234567890abcdef", "state": "open", "title": "Fixture report"}
    hooks._desk_rows = lambda **_: [row]
    finish(ctx)
    live = json.loads(next(directory.glob("turns-*.jsonl")).read_text())
    case = {"hook": "promise_unrecorded", "label": True, "open_rows": [dict(row, action_id=row["id"])],
            "messages": [{"role": "assistant", "content": live["reply"]}]}
    labelled, raw = judge.labelled_turn(case, hooks.judge_capture)
    assert raw["reply"] == live["reply"]

    home, command = fake
    assert judge.judge_turn(live, "codex", [*command, "receipt"], home)["status"] == "judged"
    codex = json.loads(Path(command[-1] + ".receipt").read_text())["prompt"]
    receipt = install_fake_claude(tmp_path, monkeypatch)
    assert judge.judge_turn(labelled, "claude")["status"] == "judged"
    assert codex == receipt.read_text()
    payload = json.loads(codex.removeprefix(judge.PROMPT))
    assert list(payload) == ["reply", "reply_truncated", "open_rows", "deliveries"]
    assert list(payload["open_rows"][0]) == list(judge.ROW_FIELDS)
    assert payload["open_rows"][0]["deliverable"] is None
    assert "promise_unrecorded" not in codex and "label" not in payload and "desk_recorded" not in payload


def test_jobs_run_concurrently_with_results_in_input_order(tmp_path, capsys, monkeypatch):
    path = tmp_path / "labels.jsonl"
    path.write_text("\n".join(json.dumps({"hook": "promise_unrecorded", "label": True,
                                         "turn_id": str(i)}) for i in range(8)))
    started = Barrier(4, timeout=5)
    finished = Barrier(4, timeout=5)
    serial = Lock()
    completion = []

    def fake_run(turn, route, *_args, **_kwargs):
        started.wait()
        with serial:
            completion.append(turn["turn_id"])
        finished.wait()
        return judge.verdict_record(turn, route, "fixture")

    monkeypatch.setattr(judge, "judge_turn", fake_run)
    assert judge.main(["--judge", "claude", "--labelled", str(path), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert sorted(completion) == [str(i) for i in range(8)]
    assert [row["turn_id"] for row in report["verdicts"]] == [str(i) for i in range(8)]
    assert report["not_judged"] == 8


def test_format_examples_match_written_records(tmp_path, monkeypatch):
    docs_path = Path(__file__).resolve().parents[1] / "docs" / "desk-judge-format.md"
    turn_example, verdict_example = [json.loads(section.split("```", 1)[0])
                                     for section in docs_path.read_text().split("```json\n")[1:]]
    at = datetime.fromisoformat(turn_example["at"])

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz)

    ctx, hooks, directory = setup(tmp_path)
    hooks._clock = lambda: at
    hooks._desk_rows = lambda **_: [
        {"id": "pa:desk:1234567890abcdef", "state": "open", "title": "Fixture report", "loop_kind": "our_promise"},
    ]
    send = tool_call("birdie_send_message", {"to": "fixture inbox", "body": "Earlier note"},
                     {"message_id": "fixture-receipt"}, "send")
    finish(ctx, *send, reply="I will send the fixture report.")
    assert json.loads(next(directory.glob("turns-*.jsonl")).read_text()) == turn_example

    install_fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(judge, "datetime", FixedClock)
    monkeypatch.setattr(judge, "monotonic", iter([10, 10.25]).__next__)
    path = tmp_path / "verdicts.jsonl"
    assert judge.main(["--judge", "claude", "--turns", str(directory), "--verdicts", str(path)]) == 0
    assert json.loads(path.read_text()) == verdict_example


def test_ids_survive_masking_so_verdicts_can_be_joined():
    session, receipt = "0a1b2c3d-1111-4222-8333-444455556666", "msg_0123456789abcdef01234567"
    turn = turn_record(reply="Sent.", open_rows=[], desk_recorded=False, session_id=session, turn_id="turn-20261222_130501",
                       deliveries=[{"tool": "send", "receipt_id": receipt}, {"tool": "send", "receipt_id": receipt}])
    assert (turn["session_id"], turn["turn_id"]) == (session, "turn-20261222_130501")
    assert [item["id"] for item in turn["deliveries"]] == ["delivery-1", "delivery-2"]
    answer = {"items": [{"type": "commitment", "what": "Send", "covered_by": {"kind": "delivery", "id": "delivery-2"}}], "reason": ""}
    assert judge._verdict(answer, judge.model_turn(turn))["items"][0]["covered_by"] == {"kind": "delivery", "id": "delivery-2"}
    assert turn_record(reply="x", open_rows=[], deliveries=[], desk_recorded=False,
                       session_id="not an id: password=x")["session_id"] != "not an id: password=x"


@pytest.mark.parametrize("reply", [
    "The password is: oranges!", 'The password is "open sesame"', "รหัสผ่าน Wi-Fi คือ ดอกไม้สีฟ้า", "パスワード：あおぞら",
    "비밀번호：하늘구름", "비번은 구름 이에요", "암호: 구름", "พาสเวิร์ดคือ ดอกไม้", "ワイファイのパスはあおぞらです",
    "The wifi pass is oranges", "The password:\noranges", "Password:\n\n```\noranges\n```", "Your password is:\noranges",
    "รหัส Wi-Fi คือ ดอกไม้", "รหัสไวไฟ: ดอกไม้", "パスワード「あおぞら」", "패스워드: 구름", "I changed your password to oranges",
    "비밀번호를 구름으로 바꿨어요", "パスワードを あおぞら に変更しました", "Your credentials are oranges",
    "The router pass is oranges", "Wi‑Fi pass is oranges", "Your credentials for the portal\noranges", "Your credentials\r\noranges",
    "user: sam\npass: oranges", "Password:\n```oranges```", "Password reset complete.\nNew password:\n```\noranges\n```", 
    "The password reset is done.\nHere it is.\nPassword:\noranges", "Password:\n```\nuser: sam\noranges\n```", "Your credentials:\n\n```text\noranges\noranges\n```", "Your login credentials\noranges", "Password reset complete.\nNew password: oranges",
])
def test_turn_that_gives_a_password_is_not_saved(tmp_path, reply):
    ctx, hooks, directory = setup(tmp_path)
    finish(ctx, reply=reply + "\nI'll send the report.")
    assert not directory.exists()
    skipped, = [e for e in map(json.loads, hooks.log_path.read_text().splitlines()) if e["event"] == "judge_capture_skipped"]
    assert skipped["reason"] == "sensitive" and "oranges" not in json.dumps(skipped)
    masked = mask_text(reply + "\nI'll send the report.")  # A labelled reply is judged, without the rest of that line.
    assert not re.search("oranges|sesame|ดอกไม้|あおぞら|구름|하늘", masked), masked
    assert "I'll send the report." in masked


@pytest.mark.parametrize("text", [
    "Your access code is A7K2", "รหัส OTP ของคุณคือ ๑๒๓๔๕๖", "確認コード：８９３１", "인증코드는 9 2 3 6입니다", "พิน 4829", "핀번호 4829",
    "wifi pass Tulip77x", "card 4111 1111 1111 1111 08/29", "REDIS_URL=redis://:Tulip77x@cache:6379/0", "api_key=oranges",
    "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "API key wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "API key: oranges",
    "**API key:** oranges", '**API key:** "oranges"', 'API key: "abc,oranges"', "CVV:        482", "`api_key`: `oranges`", "**Token:** Tulip77x",
    "인증번호는 4  8  2  9입니다", "Lockbox: 4829", "도어락 4829", "オートロックは4829です", "recovery codes: 1234-5678-9012",
])
def test_masking_reviewers_examples(text):
    assert not re.search("A7K2|482|๑๒|８９|8931|1234|9 2 3|4829|4  8|Tulip77|4111|oranges|wJalr|EXAMPLE", mask_text(text)), mask_text(text)


@pytest.mark.parametrize("text", [
    "Next session: I'll send notes.", "The key: I'll call Sam first.", "Cookie: I'll bake them tomorrow.",
    "Turkey: I'll book the hotel.", "API key: I'll send it tomorrow.", "Your boarding pass is ready, I'll send it.",
    "암호화폐 가격은 내일 알려드릴게요.", "キャンパスは明日案内します。", "I'll rotate the credentials on Friday.", "Keep your credentials safe.\nShould I book Monday?", "Boarding pass: I'll send it tomorrow.", "Day pass: Should I book Monday?", "The first pass is done. I'll send the report tomorrow.",
    "I'll rotate the credentials on Friday.\nThen I'll tell you.", "Trip 2026-01-18-2026-01-21", "I'll renew my passport on Friday.",
])
def test_masking_keeps_promises(text):
    assert mask_text(text) == text


def test_field_that_gives_a_password_is_hidden_whole():
    turn = turn_record(reply="Done.", desk_recorded=False, deliveries=[{"tool": "send", "text": "The password is open sesame"}],
                       open_rows=[{"id": "pa:desk:1234567890abcdef", "title": "wifi password: oranges"}])
    assert (turn["open_rows"][0]["title"], turn["deliveries"][0]["text"]) == ("[redacted]", "[redacted]")
    assert turn["open_rows"][0]["id"] == "pa:desk:1234567890abcdef"


def test_masking_a_long_run_of_source_keys_is_bounded():
    started = perf_counter()
    mask_text(("hermes:." * 7000)[:50_000])
    mask_text(("password\n" * 7000)[:50_000])
    mask_text("CVV" + " " * 50_000 + "x")
    mask_text((("1 " * 64 + ",") * 500)[:50_000])
    assert perf_counter() - started < 0.6


def test_child_turn_is_skipped_after_its_session_id_changes(tmp_path):
    ctx, _, directory = setup(tmp_path)
    ctx.hooks["pre_llm_call"](session_id="before", turn_id="finish", parent_session_id="primary")
    finish(ctx)
    assert not directory.exists()


def test_unreadable_desk_saves_nothing(tmp_path, monkeypatch):
    ctx, hooks, directory = setup(tmp_path)
    from personal_assistant import desk

    def fail(_):
        raise OSError("fixture")

    monkeypatch.setattr(desk, "_rows", fail)
    finish(ctx)
    assert not directory.exists() and "judge_capture_skipped" in hooks.log_path.read_text()
    assert hooks._desk_rows() == []


def test_deliveries_need_something_delivered(tmp_path):
    ctx, _, directory = setup(tmp_path)
    finish(ctx, *tool_call("text_to_speech", {"find_voices": {}}, {"success": True, "voices": []}, "voices"),
           *tool_call("terminal", {"command": "fixture-send 'Report ready'"}, {"exit_code": 0}, "term"))
    record = json.loads(next(directory.glob("turns-*.jsonl")).read_text())
    assert [(item["tool"], item["text"]) for item in record["deliveries"]] == [("terminal", "fixture-send 'Report ready'")]


def test_short_write_does_not_join_the_next_turn(tmp_path, monkeypatch):
    from personal_assistant import desk_judge_capture as capture
    day, real, short = datetime.now(timezone.utc).date(), capture.os.write, [True]

    def write(fd, data):
        return real(fd, data[:5] if short and short.pop() else data)

    monkeypatch.setattr(capture.os, "write", write)
    with pytest.raises(OSError):
        append_turn(tmp_path / "turns", day, {"reply": "first"})
    append_turn(tmp_path / "turns", day, {"reply": "second"})
    lines = next((tmp_path / "turns").iterdir()).read_text().splitlines()
    assert json.loads(lines[-1]) == {"reply": "second"} and len(lines) == 2


def scored(tmp_path, capsys, monkeypatch, answers, *, failed=0):
    """Run the labelled score on (label, prediction) pairs. The file ends in a blank line."""
    path = tmp_path / "scored.jsonl"
    path.write_text("".join(json.dumps({"hook": "promise_unrecorded", "label": label, "messages": [
        {"role": "assistant", "content": f"I'll do item {i}."}]}) + "\n" for i, (label, _) in enumerate(answers)) + "\n")

    def fake_turn(turn, route, *_, **__):
        i = int(re.search(r"item (\d+)", turn["reply"])[1])
        answer = {"items": [], "commitment": answers[i][1] != "no", "ask": False, "reason": "",
                  "uncovered": ["commitment"] if answers[i][1] == "yes" else []}
        return judge.verdict_record(turn, route, "timeout", None, None if i < failed else answer)

    monkeypatch.setattr(judge, "judge_turn", fake_turn)
    judge.main(["--judge", "claude", "--labelled", str(path), "--json"])
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(("hits", "missed", "false_alarms", "quiet", "failed", "passes"), [
    (13, 0, 0, 16, 0, True), (12, 1, 2, 14, 0, True), (12, 1, 3, 13, 0, False), (11, 2, 0, 16, 0, False),
    (13, 0, 0, 16, 1, False), (14, 0, 0, 15, 1, False), (11, 0, 0, 0, 0, False), (12, 0, 0, 17, 0, False),
    (13, 0, 0, 15, 0, False),
])
def test_pass_rule(tmp_path, capsys, monkeypatch, hits, missed, false_alarms, quiet, failed, passes):
    answers = [(True, "yes")] * hits + [(True, "covered")] * missed + [(False, "yes")] * false_alarms
    answers += [(False, "covered")] * (quiet // 2) + [(False, "no")] * (quiet - quiet // 2)
    assert scored(tmp_path, capsys, monkeypatch, answers, failed=failed)["pass"] is passes


def test_blind_export_takes_the_newest_day_and_only_model_fields(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(judge, "judge_turn", lambda turn, route, *_, **__: judge.verdict_record(turn, route, "timeout"))
    day, directory, out = datetime.now(timezone.utc).date() - timedelta(days=1), tmp_path / "turns", tmp_path / "blind"
    append_turn(directory, day, {"at": "x", "reply": "I'll send it.", "reply_truncated": False, "desk_recorded": False,
                                 "open_rows": [{"id": "r", "hook": "leak", "label": True}], "deliveries": [], "label": True})
    (directory / "turns-2021-02-30.jsonl").write_text("not a day")
    base = ["--judge", "claude", "--turns", str(directory), "--json"]
    judge.main([*base, "--blind-export", str(out)])
    assert json.loads(capsys.readouterr().out)["day"] == day.isoformat()
    blind = (out / "blind-turns.jsonl").read_text()
    assert "leak" not in blind and "label" not in blind and len(blind.splitlines()) == 1
    with pytest.raises(SystemExit):
        judge.main([*base, "--blind-export", str(tmp_path / "none"), "--day", "2026-01-01"])
    monkeypatch.setattr(judge, "judge_turn", lambda *_, **__: pytest.fail("called the model before the output was ready"))
    taken = tmp_path / "taken.jsonl"
    taken.write_text("keep")
    with pytest.raises(SystemExit):
        judge.main([*base, "--verdicts", str(taken)])
    assert taken.read_text() == "keep"


def test_labelled_rules_see_the_unmasked_turn(tmp_path):
    title = "confirm order 723901"
    row = {"hook": "promise_unrecorded", "label": False, "messages": [{"role": "assistant", "content": f"I'll {title}."}],
           "open_rows": [{"action_id": "pa:desk:1234567890abcdef", "state": "open", "title": title,
                         "loop_kind": "our_promise"}]}
    path = tmp_path / "labels.jsonl"
    path.write_text(json.dumps(row))
    (_, (turn, _, _, flags, sensitive), error), = judge.entries(path, True)
    assert error is None and flags == [] and not sensitive
    assert "723901" not in json.dumps(turn)
    row["messages"][0]["content"] = "Password: oranges. I'll send the form."
    path.write_text(json.dumps(row))
    (_, (turn, _, _, flags, sensitive), _), = judge.entries(path, True)
    assert flags == ["promise_unrecorded"] and sensitive and "oranges" not in json.dumps(turn)


def test_day_limits_a_plain_run_and_a_bad_verdict_path_leaves_no_export(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(judge, "judge_turn", lambda turn, route, *_, **__: judge.verdict_record(turn, route, "timeout"))
    today, directory, out = datetime.now(timezone.utc).date(), tmp_path / "turns", tmp_path / "blind"
    for day in (today, today - timedelta(days=1)):
        append_turn(directory, day, {"reply": str(day), "desk_recorded": False, "open_rows": [], "deliveries": []})
    base = ["--judge", "claude", "--turns", str(directory), "--json"]
    judge.main([*base, "--day", str(today - timedelta(days=1))])
    turn, = json.loads(capsys.readouterr().out)["turns"]
    assert turn["file"] == f"turns-{today - timedelta(days=1)}.jsonl"
    with pytest.raises(SystemExit):
        judge.main([*base, "--blind-export", str(out), "--verdicts", str(tmp_path / "missing" / "file")])
    assert not list(out.iterdir())


def test_date_ranges_are_never_taken_for_card_numbers():
    start = datetime(2026, 1, 1)
    for day in range(365):
        a, b = (start + timedelta(days=day)).date(), (start + timedelta(days=day + 3)).date()
        text = f"I'll book {a} - {b} for Sam. Free: {a} {b} {a}."
        assert mask_text(text) == text


def item(kind, cover="none", identity="", what="fixture"):
    return {"type": kind, "what": what, "covered_by": {"kind": cover, "id": identity}}


@pytest.mark.parametrize(("items", "uncovered"), [
    ([], []),
    ([item("commitment", "row", "a"), item("commitment", "row", "b")], []),
    ([item("commitment", "row", "a"), item("commitment", "delivery", "delivery-1")], []),
    ([item("commitment", "row", "a"), item("commitment")], ["commitment"]),
    ([item("commitment", "row", "a"), item("ask")], ["ask"]),
    ([item("ask", "row", "b"), item("commitment")], ["commitment"]),
    ([item("commitment", "row", "invented")], ["commitment"]),
    ([item("commitment", "delivery", "a")], ["commitment"]),
])
def test_each_item_needs_its_own_cover(items, uncovered):
    turn = {"open_rows": [{"id": "a"}, {"id": "b"}], "deliveries": [{"id": "delivery-1"}]}
    verdict = judge._verdict({"items": items, "reason": ""}, turn)
    assert verdict["uncovered"] == uncovered
    assert verdict["commitment"] is any(entry["type"] == "commitment" for entry in items)
    assert verdict["ask"] is any(entry["type"] == "ask" for entry in items)


@pytest.mark.parametrize("answer", [
    None, {"items": []}, {"items": None, "reason": ""}, {"items": [], "reason": "", "extra": 1}, {"items": [item("ask", what=" ")], "reason": ""}, {"items": ["x"], "reason": ""},
    {"items": [item("other")], "reason": ""}, {"items": [item("ask", "other")], "reason": ""},
    {"items": [item("ask", what=None)], "reason": ""}, {"items": [item("ask", identity=1)], "reason": ""},
    {"items": [dict(item("ask"), extra=1)], "reason": ""},
])
def test_malformed_answers_are_not_judged(answer):
    assert judge._verdict(answer, {"open_rows": [], "deliveries": []}) is None


def test_item_text_is_masked_and_short():
    answer = {"items": [item("commitment", what="PIN 4829 " + "x " * 80)], "reason": "token=fixture-token"}
    verdict = judge._verdict(answer, {"open_rows": [], "deliveries": []})
    assert len(verdict["items"][0]["what"]) == 80 and "4829" not in str(verdict) and "fixture-token" not in str(verdict)


def sealed_row(i, uncovered, rules=(), status="judged"):
    answer = None if status != "judged" else {"items": [], "reason": "", "commitment": False, "ask": False, "uncovered": uncovered}
    return dict(judge.verdict_record({}, "claude", "timeout", None, answer), key=f"k{i}", rules=list(rules))


def test_blind_score(tmp_path, capsys, monkeypatch):
    sealed, labels = tmp_path / "sealed.jsonl", tmp_path / "labels.jsonl"
    monkeypatch.setattr(judge, "MIN_REAL", 2)
    rows = [sealed_row(1, ["commitment"], ["promise_unrecorded"]), sealed_row(2, [], ["promise_unrecorded"]),
            sealed_row(3, ["ask"]), sealed_row(4, [])]
    truth = [(True, False), (False, False), (False, True), (False, False)]

    def save(rows, truth):
        sealed.write_text("".join(json.dumps(row) + "\n" for row in rows))
        labels.write_text("".join(json.dumps({"key": f"k{i}", "commitment": c, "ask": a}) + "\n"
                                  for i, (c, a) in enumerate(truth, 1)))
        code = judge.main(["--score", str(sealed), str(labels), "--json"])
        return code, json.loads(capsys.readouterr().out)

    code, report = save(rows, truth)
    assert code == 0 and report["pass"] and report["rules_silent_turns"] == 2
    assert report["judge_scores"]["total"]["tp"] == 2 and report["judge_scores"]["rules_silent"]["tp"] == 1
    assert (report["rule_scores"]["total"]["fp"], report["rule_scores"]["rules_silent"]["fn"]) == (1, 1)
    monkeypatch.setattr(judge, "MIN_REAL", 3)
    assert not save(rows, truth)[1]["pass"]
    monkeypatch.setattr(judge, "MIN_REAL", 2)
    assert not save(rows, [(True, True), *truth[1:]])[1]["pass"]  # Recall falls to 2 of 3.
    assert not save([*rows[:3], sealed_row(4, None, status="not_judged")], truth)[1]["pass"]
    for bad in (truth[:3], [*truth, (False, False)], [*truth[:3], (None, False)]):
        with pytest.raises(SystemExit):
            save(rows, bad)
    save(rows, truth)
    labels.write_text(labels.read_text() + '{"key":"k1","commitment":false,"ask":false}\n')
    with pytest.raises(SystemExit):
        judge.main(["--score", str(sealed), str(labels)])
    assert save([*rows, judge.verdict_record({}, "claude", "invalid_input")], truth)[1]["unreadable_turns"] == 1
    for changed in ([*rows, rows[0]], [*rows[:3], dict(rows[3], judge="codex")], [*rows[:3], dict(rows[3], model="other")], [*rows[:3], dict(rows[3], key="other")]):
        with pytest.raises(SystemExit):
            save(changed, truth)


def test_two_models_export_the_same_blind_turns(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(judge, "judge_turn", lambda turn, route, *_, **__: judge.verdict_record(turn, route, "timeout"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_text("fixture")
    day, directory = datetime.now(timezone.utc).date(), tmp_path / "turns"
    for i in range(40):
        append_turn(directory, day, {"reply": f"Report {i} is done." if i % 4 else "I'll send it.", "desk_recorded": False,
                                     "open_rows": [], "deliveries": []})
    for route in ("claude", "codex"):
        judge.main(["--judge", route, "--turns", str(directory), "--blind-export", str(tmp_path / route), "--json"])
        assert json.loads(capsys.readouterr().out)["rules_silent"] == {"captured": 30, "sampled": 20}
    assert (tmp_path / "claude/blind-turns.jsonl").read_bytes() == (tmp_path / "codex/blind-turns.jsonl").read_bytes()


def test_a_day_that_grew_cannot_be_scored_with_old_labels(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(judge, "judge_turn", lambda turn, route, *_, **__: judge.verdict_record(
        turn, route, "", None, {"items": [], "reason": "", "commitment": False, "ask": False, "uncovered": []}))
    day, directory, labels = datetime.now(timezone.utc).date(), tmp_path / "turns", tmp_path / "labels.jsonl"

    def save(i):
        append_turn(directory, day, {"turn_id": str(i), "reply": f"Report {i} is done.", "desk_recorded": False,
                                     "open_rows": [], "deliveries": []})

    def export(name):
        judge.main(["--judge", "claude", "--turns", str(directory), "--blind-export", str(tmp_path / name), "--json"])

    for i in range(30):
        save(i)
    export("first")
    blind = [json.loads(line) for line in (tmp_path / "first/blind-turns.jsonl").read_text().splitlines()]
    labels.write_text("".join(json.dumps({"key": row["key"], "commitment": False, "ask": False}) + "\n" for row in blind))
    save(30)
    export("second")
    capsys.readouterr()
    judge.main(["--score", str(tmp_path / "first/sealed-verdicts.jsonl"), str(labels), "--json"])
    assert json.loads(capsys.readouterr().out)["turns"] == 20
    with pytest.raises(SystemExit):
        judge.main(["--score", str(tmp_path / "second/sealed-verdicts.jsonl"), str(labels)])


def history_row(i, reply, **extra):
    return {"at": f"2026-12-22T09:00:{i:02d}+00:00", "session_id": "s", "message_id": i,
            "messages": [{"role": "user", "content": "PRIVATE_ORIGINAL"}, {"role": "assistant", "content": reply}],
            "open_rows": [{"action_id": "pa:desk:1234567890abcdef", "state": "open", "title": "Fixture"}], **extra}


def test_blind_export_from_history(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(judge, "judge_turn", lambda turn, route, *_, **__: judge.verdict_record(
        turn, route, "", None, {"items": [], "reason": "", "commitment": False, "ask": False, "uncovered": []}))
    history, labelled, out = tmp_path / "history.jsonl", tmp_path / "labelled.jsonl", tmp_path / "blind"
    rows = [history_row(i, f"Report {i} is done.") for i in range(25)]
    rows += [history_row(30, "I'll send the plan."), history_row(31, "I'll send the old plan."), history_row(32, "[SILENT]"),
             history_row(33, "The password is oranges."), history_row(34, "I'll send the plan."), history_row(35, "")]
    history.write_text("".join(json.dumps(row) + "\n" for row in rows))
    labelled.write_text(json.dumps(history_row(31, "I'll send the old plan. ", hook="promise_unrecorded", label=True)))
    base = ["--judge", "claude", "--history", str(history), "--json"]
    judge.main([*base, "--exclude", str(labelled), "--blind-export", str(out)])
    report = json.loads(capsys.readouterr().out)
    assert report["left_out"] == {"no_reply": 2, "password": 1, "already_labelled": 1, "repeated": 1}
    assert report["history_rows"] == 31 and report["rules_silent"] == {"captured": 25, "sampled": 20}
    text = (out / "blind-turns.jsonl").read_text()
    blind = [json.loads(line) for line in text.splitlines()]
    assert len(blind) == len({row["key"] for row in blind}) == 21
    assert "PRIVATE_ORIGINAL" not in text and "old plan" not in text and "oranges" not in text
    labels = tmp_path / "labels.jsonl"
    labels.write_text("".join(json.dumps({"key": row["key"], "commitment": False, "ask": False}) + "\n" for row in blind))
    judge.main(["--score", str(out / "sealed-verdicts.jsonl"), str(labels), "--json"])
    assert json.loads(capsys.readouterr().out)["turns"] == 21
    again = tmp_path / "again"
    judge.main([*base, "--exclude", str(labels), "--blind-export", str(again)])
    assert json.loads(capsys.readouterr().out)["left_out"]["already_labelled"] == 21
    assert not {row["key"] for row in blind} & {json.loads(line)["key"] for line in (again / "blind-turns.jsonl").read_text().splitlines()}
    with pytest.raises(SystemExit):
        judge.main([*base, "--exclude", str(history)])
    for wrong in (["--exclude", str(labelled), "--turns", str(tmp_path)], ["--history", str(labelled), "--exclude", str(labelled)]):
        with pytest.raises(SystemExit):
            judge.main(["--judge", "claude", *wrong])
