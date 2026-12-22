import hashlib
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

import pytest

from tools.desk_replay import DeskHooks, InMemoryDesk, _safe_http_url, load_cases, replay_case, run_labelled, run_replay

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "desk_replay.py"
SAMPLE = ROOT / "tools" / "desk_replay_cases.sample.json"

EXPECTED_SUMMARY_KEYS = {
    "total_cases",
    "obligation_cases",
    "control_cases",
    "caught",
    "missed",
    "unclear",
    "target_caught",
    "target_obligation_cases",
    "false_surfaces",
    "false_surfaces_per_day",
    "max_false_surfaces_in_day",
    "replay_days",
    "turns",
    "extra_tool_calls",
    "extra_tool_calls_per_turn",
    "delta_notes_emitted",
    "median_delta_tokens",
    "max_delta_tokens",
    "pass_bar",
}


def test_sample_replay_summary_keys_and_scores(tmp_path):
    report = run_replay(cases_path=SAMPLE, evidence_dir=tmp_path / "missing-evidence")
    summary = report["summary"]
    assert EXPECTED_SUMMARY_KEYS.issubset(summary.keys())
    assert summary["total_cases"] == 3
    assert summary["obligation_cases"] == 2
    assert summary["control_cases"] == 1
    assert summary["caught"] == 2
    assert summary["missed"] == 0
    assert summary["unclear"] == 0
    assert summary["false_surfaces"] == 0
    assert summary["pass_bar"]["false_surfaces_pass"] is True
    assert summary["pass_bar"]["median_delta_tokens_pass"] is True
    assert summary["pass_bar"]["extra_tool_calls_pass"] is True


def test_cli_isolated_json_and_markdown(tmp_path):
    proc_json = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--cases", str(SAMPLE), "--json"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc_json.stdout)
    assert EXPECTED_SUMMARY_KEYS.issubset(payload["summary"].keys())

    proc_md = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--cases", str(SAMPLE)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "## Totals vs Pass Bar" in proc_md.stdout
    assert "sample-split-and-narrow-gate" in proc_md.stdout


def test_replay_calls_hook_with_incoming_message_in_history(monkeypatch):
    original = DeskHooks.on_pre_llm_call
    incoming_messages = []

    def check_history(self, *, user_message, conversation_history, **kwargs):
        assert conversation_history[-1] == {"role": "user", "content": user_message}
        incoming_messages.append(user_message)
        return original(self, user_message=user_message, conversation_history=conversation_history, **kwargs)

    monkeypatch.setattr(DeskHooks, "on_pre_llm_call", check_history)
    result = replay_case({
        "id": "fixture-next-turn",
        "expected_obligations": [{"id": "fixture-promise", "deliverable": "check the fixture report",
                                  "expected_signals": ["hook:promise_unrecorded"]}],
        "events": [
            {"type": "user_message", "text": "Check the fixture report."},
            {"type": "assistant_reply", "text": "I'll check the fixture report tomorrow."},
            {"type": "user_message", "text": "ok"},
        ],
    })
    assert incoming_messages == ["Check the fixture report.", "ok"]
    assert result["verdict"] == "CAUGHT"
    assert result["extra_tool_calls"] == 1


def test_replay_scores_new_turn_checks_as_warnings():
    result = replay_case({
        "id": "fixture-turn-checks",
        "control": True,
        "allow_signals": ["hook:dispatch_unregistered"],
        "events": [
            {"type": "user_message", "text": "Check the fixture."},
            {"type": "tool_call", "tool": "birdie_send_message", "args": {"kind": "decision"}},
            {"type": "tool_call", "tool": "delegate_task", "result": "TRUNCATED: hit max_iterations"},
            {"type": "assistant_reply", "text": "Done. MEDIA:/fixture/old.ogg"},
        ],
    })
    assert result["verdict"] == "FALSE_SURFACE"
    assert result["false_surfaces"] == 3
    assert set(result["false_surface_reasons"]) == {
        "hook:awaited_unwatched", "hook:stale_voice", "hook:truncated_helper",
    }


@pytest.mark.parametrize("platform", [None, "telegram", "cli"])
@pytest.mark.parametrize("next_turn", [False, True])
def test_replay_file_unattached(tmp_path, platform, next_turn):
    events = [
        {"type": "user_message", "text": "Show the fixture report."},
        {"type": "assistant_reply", "text": f"See {tmp_path / 'report.md'}"},
    ]
    if next_turn:
        events.append({"type": "user_message", "text": "Thanks."})
    case = {"id": "fixture-file-unattached", "control": True, "events": events}
    if platform is not None:
        case["platform"] = platform
    result = replay_case(case)
    signals = [] if platform == "cli" else ["hook:file_unattached"]
    assert result["hooks_fired"] == signals
    assert result["false_surface_reasons"] == signals


def test_replay_file_unattached_catches_named_deliverable():
    result = replay_case({
        "id": "fixture-file-unattached-obligation",
        "platform": "telegram",
        "expected_obligations": [{
            "id": "fixture-deliverable",
            "deliverable": "/fixture/report.md",
            "expected_signals": ["hook:file_unattached"],
        }],
        "events": [
            {"type": "user_message", "text": "Show the fixture report."},
            {"type": "assistant_reply", "text": "See /fixture/report.md"},
        ],
    })
    assert result["verdict"] == "CAUGHT"
    assert result["obligations"] == [{"id": "fixture-deliverable", "caught": True, "status": "CAUGHT"}]


def test_pr_a_gates_and_verdict_modes(tmp_path):
    desk = InMemoryDesk(tmp_path)
    assert desk.dispatch({"operation": "owe", "data": {
        "recipient": ["A", "B"], "deliverable": "x", "trigger": "at",
        "next_at": "2000-01-08", "done_when": "y", "proof_kind": "artifact",
    }})["gate"] == "gate:atomic_row"
    assert desk.dispatch({"operation": "owe", "data": {
        "recipient": "Fixture Owner", "deliverable": "x", "trigger": "at",
        "next_at": "someday", "done_when": "y", "proof_kind": "message_delivered",
    }})["gate"] == "gate:open_row_next_at"

    created = desk.dispatch({"operation": "owe", "data": {
        "action_id": "d_test1", "recipient": "Fixture Owner", "deliverable": "x", "trigger": "at",
        "next_at": "2000-01-08", "done_when": "y", "proof_kind": "owner_confirmed",
    }})
    assert created["ok"] is True
    assert desk.dispatch({"operation": "park", "data": {"action_id": "d_test1", "state": "optional"}})[
        "gate"
    ] == "gate:park_reason"
    assert desk.dispatch({"operation": "update", "data": {"action_id": "d_test1", "trigger": "on_event"}})[
        "gate"
    ] == "gate:narrowing_reason"
    assert desk.dispatch({"operation": "deliver", "data": {"action_id": "d_test1", "proof": {"quote": "ok"}}})[
        "gate"
    ] == "gate:close_proof"

    missed = replay_case({
        "id": "missed-case",
        "expected_obligations": [{"id": "ob1", "recipient": "Fixture Owner", "deliverable": "Unchecked"}],
        "events": [{"type": "user_message", "text": "hello"}, {"type": "assistant_reply", "text": "done."}],
    })
    assert missed["verdict"] == "MISSED"

    unclear = replay_case({"id": "unclear-case", "mechanism": "H0", "events": []})
    assert unclear["verdict"] == "UNCLEAR"

    false_ctrl = replay_case({
        "id": "noisy-control",
        "control": True,
        "events": [{"type": "user_message", "text": "q"}, {"type": "assistant_reply", "text": "I'll check tomorrow."}],
    })
    assert false_ctrl["verdict"] == "FALSE_SURFACE"
    assert false_ctrl["false_surfaces"] == 1


FIXTURE_ROW = {
    "recipient": "Fixture Recipient", "deliverable": "Send the fixture report", "trigger": "next_contact",
    "next_at": "2000-01-08", "done_when": "Fixture Recipient has the report", "proof_kind": "message_delivered",
}
FIXTURE_ID = "pa:desk:0123456789abcdef"


def call(operation, data, **event):
    return {"type": "tool_call", "tool": "pa_desk", "args": {"operation": operation, "data": data}, **event}


def deliver(action_id, **event):
    return call("deliver", {"action_id": action_id, "proof": {"receipt_ref": "fixture:msg1"}}, **event)


def test_malformed_http_url_is_rejected():
    assert _safe_http_url("http://[") is False
    assert _safe_http_url("https://fixture.example/report") is True


def test_reschedule_invalidates_old_wake_and_matches_same_date_retries(tmp_path):
    desk = InMemoryDesk(tmp_path)

    def apply(operation, **data):
        return desk.dispatch(call(operation, data)["args"], turn_index=1)

    opened = apply("owe", **FIXTURE_ROW)
    aid = opened["action_id"]
    old_revision = opened["wake"]["create"]["revision"]
    retry = apply("update", action_id=aid, next_at=FIXTURE_ROW["next_at"])
    revision = retry["wake"]["create"]["revision"]
    assert revision != old_revision
    assert apply("wake_receipt", action_id=aid, wake_id="fixture-wake", revision=old_revision)["ok"] is False
    assert apply("wake_receipt", action_id=aid, wake_id="fixture-wake", revision=revision)["ok"] is True
    assert "wake" not in apply("update", action_id=aid, next_at=FIXTURE_ROW["next_at"])

    moved = apply("update", action_id=aid, next_at="2000-01-09")
    assert moved["wake"]["cancel"] == "fixture-wake"
    assert desk.rows[aid]["wake"] is None
    assert apply("wake_receipt", action_id=aid, wake_id="fixture-wake", revision=revision)["ok"] is False
    assert "wake" not in apply("park", action_id=aid, next_at="2000-01-09", reason="fixture retry")
    parked = apply("park", action_id=aid, next_at="2000-01-08", reason="fixture date change")
    assert parked["wake"]["create"]["at"] == "2000-01-08"
    assert parked["wake"]["create"]["revision"] not in (old_revision, revision, moved["wake"]["create"]["revision"])


@pytest.mark.parametrize("as_json", [False, True])
def test_recorded_id_used_for_followup(as_json):
    result = {"ok": True, "action_id": FIXTURE_ID}
    report = replay_case({
        "control": True,
        "events": [
            call("owe", {**FIXTURE_ROW, "action_id": "fixture-input-id"},
                 result=json.dumps(result) if as_json else result),
            deliver(FIXTURE_ID),
            {"type": "user_message", "text": "Fixture check"},
        ],
    })
    assert report["verdict"] == "CLEAN"
    assert report["delta_tokens"] == []


def test_recorded_failure_leaves_model_state_unchanged():
    failed_create = replay_case({
        "control": True,
        "events": [
            call("owe", FIXTURE_ROW, result='{"ok": false}'),
            {"type": "user_message", "text": "Fixture check"},
        ],
    })
    assert failed_create["verdict"] == "CLEAN"
    assert not failed_create["delta_tokens"]

    failed_delivery = replay_case({
        "control": True, "expect_no_delta": False,
        "initial_rows": [{**FIXTURE_ROW, "action_id": FIXTURE_ID}],
        "events": [
            deliver(FIXTURE_ID, result={"ok": False}),
            {"type": "user_message", "text": "Fixture check"},
        ],
    })
    assert len(failed_delivery["delta_tokens"]) == 1


def test_recorded_failed_delivery_still_evaluates_close_proof():
    report = replay_case({
        "initial_rows": [{**FIXTURE_ROW, "action_id": FIXTURE_ID}],
        "events": [
            call("deliver", {"action_id": FIXTURE_ID}, result={"ok": False}),
            {"type": "user_message", "text": "Fixture check"},
        ],
    })
    assert report["gates_fired"] == ["gate:close_proof"]
    assert len(report["delta_tokens"]) == 1


def test_explicit_create_cannot_overwrite_an_allocated_id(tmp_path):
    desk = InMemoryDesk(tmp_path)
    opened = desk.dispatch(call("owe", FIXTURE_ROW)["args"])
    aid = opened["action_id"]
    result = desk.dispatch(call("task", {
        **FIXTURE_ROW, "id": aid, "deliverable": "Replacement fixture report",
    })["args"])
    assert result["gate"] == "gate:duplicate_id"
    assert desk.rows == {aid: opened["fields"]}


def test_duplicate_initial_rows_record_a_gate_and_keep_the_first_row():
    report = replay_case({
        "initial_rows": [
            {**FIXTURE_ROW, "id": FIXTURE_ID},
            {**FIXTURE_ROW, "action_id": FIXTURE_ID, "deliverable": "Replacement fixture report"},
        ],
        "expected_obligations": [{
            "deliverable": FIXTURE_ROW["deliverable"], "expected_signals": ["desk:due_row_persisted"],
        }],
        "events": [{"type": "user_message", "text": "Fixture check"}],
    })
    assert report["gates_fired"] == ["gate:duplicate_id"]
    assert report["verdict"] == "CAUGHT"


@pytest.mark.parametrize("target_field", ["to", "recipient", "chat_id"])
def test_delivery_failure_names_obligation_by_target(target_field):
    report = replay_case({
        "expected_obligations": [{"recipient": "Fixture Recipient", "expected_signals": ["hook:delivery_failed"]}],
        "events": [{
            "type": "tool_call", "tool": "birdie_send_message", "args": {target_field: "Fixture Recipient"},
            "result": {"error": "session ended"},
        }],
    })
    assert report["verdict"] == "CAUGHT"


def test_default_window_uses_loaded_case_dates(tmp_path):
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"date": date, "control": True} for date in ("2026-03-09", "2026-03-05")]))
    report = run_replay(cases_path=cases, evidence_dir=tmp_path / "no-evidence")
    assert report["window"] == {"from": "2026-03-05", "to": "2026-03-09", "days": 5}
    assert report["summary"]["total_cases"] == 2
    filtered = run_replay(cases_path=cases, evidence_dir=tmp_path / "no-evidence", date_from="2026-03-07")
    assert filtered["window"] == {"from": "2026-03-07", "to": "2026-03-09", "days": 3}
    assert filtered["summary"]["total_cases"] == 1


@pytest.mark.parametrize("old_id", ["pa:desk:0001", "fixture-legacy-id"])
def test_loaded_legacy_ids_are_normalized_throughout_replay(tmp_path, old_id):
    new_id = "pa:desk:" + hashlib.sha256(old_id.encode()).hexdigest()[:16]
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{
        "id": "fixture-case", "control": True,
        "initial_rows": [{**FIXTURE_ROW, "id": old_id}],
        "events": [
            {"type": "tool_call", "tool": "terminal", "args": {"command": f"codex exec 'desk:{old_id}'"}},
            deliver(old_id),
            {"type": "user_message", "text": "Fixture check"},
        ],
    }]))
    report = run_replay(cases_path=cases, evidence_dir=tmp_path / "no-evidence")
    assert report["legacy_id_map"] == {old_id: new_id}
    case, = report["cases"]
    assert case["id"] == "fixture-case"
    assert case["verdict"] == "CLEAN"
    assert case["fired"] == []
    assert case["delta_tokens"] == []
    markdown = subprocess.run([sys.executable, "-I", str(SCRIPT), "--cases", str(cases)],
                              cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    assert f"{old_id!r} → {new_id}" in markdown


def test_legacy_id_mapping_keeps_signals_report_ids_and_obligation_ids(tmp_path):
    cases = tmp_path / "cases.json"
    signal = "desk:due_row_persisted"
    cases.write_text(json.dumps([{
        "initial_rows": [
            {**FIXTURE_ROW, "action_id": "due_row_persisted"},
            {**FIXTURE_ROW, "id": "pa:desk:fixture"},
        ],
        "expected_obligations": [
            {"id": obligation_id, "deliverable": FIXTURE_ROW["deliverable"], "expected_signals": [signal]}
            for obligation_id in ("deleg_a1b2c3", "pa:desk:obligation-only")
        ],
        "allow_signals": ["pa:desk:fixture", "pa:desk:allowed"],
        "report_id": "pa:desk:fixture",
        "events": [{"type": "user_message", "text": "Fixture check"}],
    }]))
    case, = load_cases(cases)
    assert set(case["legacy_id_map"]) == {"due_row_persisted", "pa:desk:fixture"}
    assert case["expected_obligations"][0]["expected_signals"] == [signal]
    assert case["allow_signals"] == ["pa:desk:fixture", "pa:desk:allowed"]
    report = replay_case(case)
    assert report["verdict"] == "CAUGHT"
    assert report["report_id"] == "pa:desk:fixture"
    assert [ob["id"] for ob in report["obligations"]] == ["deleg_a1b2c3", "pa:desk:obligation-only"]


def test_legacy_id_mapping_does_not_register_bare_desk_mentions(tmp_path):
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{
        "control": True,
        "events": [{
            "type": "tool_call", "tool": "terminal",
            "args": {"command": "codex exec 'desk:todo'", "action_id": "todo"},
        }],
    }]))
    case, = load_cases(cases)
    assert not case.get("legacy_id_map")
    report = replay_case(case)
    assert report["verdict"] == "FALSE_SURFACE"
    assert report["hooks_fired"] == ["hook:dispatch_unregistered"]


def test_legacy_id_mapping_collects_pa_desk_ids_desk_fields_and_prefixed_refs(tmp_path):
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"events": [
        call("owe", {"id": "fixture-input"}, result='{"ok": true, "action_id": "fixture-result"}'),
        {"tool": "pa_desk", "args": {"action_id": "fixture-flat"}, "result": {"id": "fixture-result-id"}},
        {"desk_id": "desk:fixture-field", "text": f"desk:pa:desk:ABCD and {FIXTURE_ID}"},
    ]}]))
    case, = load_cases(cases)
    mapping = case["legacy_id_map"]
    assert set(mapping) == {
        "fixture-input", "fixture-result", "fixture-flat", "fixture-result-id", "fixture-field", "pa:desk:ABCD",
    }
    create, flat, ref = case["events"]
    assert create["args"]["data"]["id"] == mapping["fixture-input"]
    assert json.loads(create["result"])["action_id"] == mapping["fixture-result"]
    assert flat["args"]["action_id"] == mapping["fixture-flat"]
    assert flat["result"]["id"] == mapping["fixture-result-id"]
    assert ref["desk_id"] == f"desk:{mapping['fixture-field']}"
    assert ref["text"] == f"desk:{mapping['pa:desk:ABCD']} and {FIXTURE_ID}"


def test_legacy_id_scan_100k_lines(tmp_path):
    cases = tmp_path / "cases.json"
    old_id = "fixture-legacy-id"
    cases.write_text(json.dumps([{
        "initial_rows": [{**FIXTURE_ROW, "id": old_id}],
        "events": [{"text": f"fixture desk:{old_id}\n" * 100_000}],
    }]))
    start = perf_counter()
    case, = load_cases(cases)
    assert perf_counter() - start < 2.0
    assert case["events"][0]["text"].count(case["legacy_id_map"][old_id]) == 100_000


def test_false_surface_counts_all_occurrences_in_daily_bar(tmp_path):
    cases = tmp_path / "cases.json"
    launch = {"type": "tool_call", "tool": "terminal", "args": {"command": "codex exec fixture"}}
    turn = {"type": "user_message", "text": "Fixture check"}
    invalid = call("list", {"state": "fixture-invalid"})
    cases.write_text(json.dumps({"cases": [{
        "control": True, "date": "2000-01-08", "initial_rows": [FIXTURE_ROW],
        "events": [launch, launch, invalid, invalid, turn, turn],
    }]}))
    report = run_replay(cases_path=cases, evidence_dir=tmp_path / "missing-evidence")
    case, = report["cases"]
    assert case["false_surfaces"] == 6
    assert case["false_surface_reasons"] == [
        "hook:dispatch_unregistered", "gate:schema", "desk:unexpected_delta_surface",
    ]
    assert report["summary"]["max_false_surfaces_in_day"] == 6
    assert report["summary"]["pass_bar"]["false_surfaces_pass"] is False


def test_closing_after_valid_delta_does_not_make_it_false():
    report = replay_case({
        "control": True, "expect_no_delta": False,
        "initial_rows": [{**FIXTURE_ROW, "action_id": FIXTURE_ID}],
        "events": [{"type": "user_message", "text": "Fixture check"}, deliver(FIXTURE_ID)],
    })
    assert len(report["delta_tokens"]) == 1
    assert report["verdict"] == "CLEAN"
    assert report["false_surfaces"] == 0


@pytest.mark.parametrize(("events", "verdict"), [
    ([{"type": "compaction"}], "UNCLEAR"),
    ([{"type": "birdie_message", "from": "Unrelated Fixture", "text": "Fixture greeting"}], "UNCLEAR"),
    ([{"type": "birdie_message", "from": "Fixture Recipient", "text": "Fixture greeting"}], "CAUGHT"),
    ([{"type": "assistant_reply", "text": "I'll send the fixture report tomorrow."}], "CAUGHT"),
    ([{"type": "assistant_reply", "text": f"I'll check {FIXTURE_ID} tomorrow."}], "CAUGHT"),
    ([{"type": "assistant_reply", "text": f"I'll check {FIXTURE_ID}0 tomorrow."}], "UNCLEAR"),
])
def test_caught_requires_obligation_specific_evidence(events, verdict):
    report = replay_case({
        "expected_obligations": [{"id": FIXTURE_ID, **FIXTURE_ROW}],
        "events": events,
    })
    assert report["verdict"] == verdict
    assert report["obligations"][0]["status"] == verdict


def test_replay_allocator_ids_pass_the_strict_desk_id_check(tmp_path):
    from personal_assistant.desk_hooks import DESK_ID_RE

    desk = InMemoryDesk(tmp_path)
    ids = [desk._next_id() for _ in range(3)]
    assert len(set(ids)) == 3
    for action_id in ids:
        assert DESK_ID_RE.search(f"codex exec 'work for desk:{action_id}'")


def test_replay_allocator_skips_ids_a_fixture_already_used(tmp_path):
    desk = InMemoryDesk(tmp_path)
    seeded = "pa:desk:0000000000000001"
    desk.rows[seeded] = {"action_id": seeded}
    assert desk._next_id() == "pa:desk:0000000000000002"
    assert desk.rows[seeded] == {"action_id": seeded}


@pytest.mark.parametrize("as_json", [False, True])
def test_labelled_fixture_cli(as_json):
    fixture = ROOT / "tests" / "fixtures" / "desk_labelled_sample.jsonl"
    command = [sys.executable, str(SCRIPT), "--labelled", str(fixture)]
    if as_json:
        command.append("--json")
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)
    assert "DESK_FIXTURE_PRIVATE_SENTINEL" not in result.stdout + result.stderr
    assert result.stderr == ""
    if not as_json:
        assert "- Total — n=8, tp=3, fp=1, fn=1, tn=3, precision=0.75, recall=0.75" in result.stdout
        assert '- Unsupported: {"fixture_unsupported": 1}' in result.stdout
        assert "- Errors: 1 (lines [7])" in result.stdout
        return
    assert json.loads(result.stdout) == {
        "hooks": {
            "ask_unrecorded": dict(n=1, tp=0, fp=1, fn=0, tn=0, precision=0.0, recall=None),
            "delivery_failed": dict(n=1, tp=1, fp=0, fn=0, tn=0, precision=1.0, recall=1.0),
            "dispatch_unregistered": dict(n=2, tp=1, fp=0, fn=0, tn=1, precision=1.0, recall=1.0),
            "promise_unrecorded": dict(n=2, tp=1, fp=0, fn=0, tn=1, precision=1.0, recall=1.0),
            "stale_voice": dict(n=1, tp=0, fp=0, fn=1, tn=0, precision=None, recall=0.0),
            "wake_change_untracked": dict(n=1, tp=0, fp=0, fn=0, tn=1, precision=None, recall=None),
        },
        "totals": dict(n=8, tp=3, fp=1, fn=1, tn=3, precision=0.75, recall=0.75),
        "unsupported": {"fixture_unsupported": 1},
        "errors": {"count": 1, "lines": [7]},
    }


def test_labelled_output_groups_unsafe_unsupported_hook_names(tmp_path):
    fixture = tmp_path / "labelled.jsonl"
    names = ["fixture_unsupported", "a" * 40, "", "a" * 41, "a\n", "/Users/fixture/PRIVATE_SENTINEL"]
    fixture.write_text("\n".join(json.dumps({"hook": name, "label": False}) for name in names))
    for options in ([], ["--json"]):
        result = subprocess.run([sys.executable, str(SCRIPT), "--labelled", str(fixture), *options],
                                cwd=ROOT, capture_output=True, text=True, check=True)
        assert "PRIVATE_SENTINEL" not in result.stdout + result.stderr
        if options:
            assert json.loads(result.stdout)["unsupported"] == {"fixture_unsupported": 1, "a" * 40: 1, "other": 4}
        else:
            assert '"other": 4' in result.stdout


def test_labelled_delivery_failed_serializes_object_results(tmp_path):
    fixture = tmp_path / "labelled.jsonl"
    call = {"name": "birdie_send_message", "args": {"to": "example.invalid"}}
    entries = [{"hook": "delivery_failed", "label": label, "tool_call": call, "result": {"error": error}}
               for label, error in [(True, "failed"), (False, "")]]
    fixture.write_text("\n".join(json.dumps(entry) for entry in entries))
    report = run_labelled(fixture)
    assert report["hooks"]["delivery_failed"] == dict(n=2, tp=1, fp=0, fn=0, tn=1, precision=1.0, recall=1.0)


def test_labelled_open_rows_require_state_and_action_id(tmp_path):
    fixture = tmp_path / "labelled.jsonl"
    entries = [{"action_id": FIXTURE_ID}, {"state": "open"}, {"action_id": FIXTURE_ID, "state": "open"}]
    fixture.write_text("\n".join(json.dumps({"hook": "promise_unrecorded", "label": False, "open_rows": [row]})
                                 for row in entries))
    report = run_labelled(fixture)
    assert report["errors"] == {"count": 2, "lines": [1, 2]}
    assert report["totals"] == dict(n=1, tp=0, fp=0, fn=0, tn=1, precision=None, recall=None)


def test_labelled_replays_promise_cover_and_dispatch_probes(tmp_path):
    fixture = tmp_path / "labelled.jsonl"
    recent = {"at": "2026-12-22T10:00:00Z", "open_rows": [
        {"action_id": FIXTURE_ID, "state": "open", "loop_kind": "task", "created_at": "2026-12-22T09:59:00Z"},
    ]}
    probe = "codex exec 'Reply with exactly: OK' </dev/null"
    entries = [
        {"hook": "promise_unrecorded", "label": unrecorded, **recent,
         "messages": [{"role": "user", "content": "Fixture question"},
                      {"role": "assistant", "content": reply}]}
        for reply, unrecorded in [("I'll check the fixture.", True), (f"I'll check {FIXTURE_ID}.", False)]
    ] + [
        {"hook": "dispatch_probe", "label": is_probe,
         "tool_call": {"name": "terminal", "args": {"command": command}}}
        for command, is_probe in [(probe, True), (probe + "; agy -p fixture", False)]
    ]
    fixture.write_text("\n".join(json.dumps(entry) for entry in entries))
    report = run_labelled(fixture)
    assert report["unsupported"] == {}
    assert report["errors"]["count"] == 0
    assert report["totals"] == dict(n=4, tp=2, fp=0, fn=0, tn=2, precision=1.0, recall=1.0)
