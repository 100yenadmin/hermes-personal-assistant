import json
from pathlib import Path
import subprocess
import sys

from tools.desk_replay import DeskHooks, InMemoryDesk, replay_case, run_replay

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
        "expected_obligations": [{"id": "fixture-promise", "expected_signals": ["hook:promise_unrecorded"]}],
        "events": [
            {"type": "user_message", "text": "Check the fixture report."},
            {"type": "assistant_reply", "text": "I'll check tomorrow."},
            {"type": "user_message", "text": "ok"},
        ],
    })
    assert incoming_messages == ["Check the fixture report.", "ok"]
    assert result["verdict"] == "CAUGHT"
    assert result["extra_tool_calls"] == 1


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
