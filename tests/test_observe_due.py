import datetime as dt
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from personal_assistant import automation as auto, observe
from personal_assistant.automation_workflow import cron_precheck, preferences
from personal_assistant.state import Ledger
from test_pa_context import _loop
from test_pa_reporting import rule


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/pa_observe.py"
NOW = "2026-12-16T19:00:00+07:00"
OPENED = "2026-12-14T08:00:00+00:00"
FUTURE = "2026-12-17T12:00:00+00:00"
DEADLINE = "2026-12-16T10:00:00+00:00"
TITLE = "é" * 130


@pytest.fixture
def profile(tmp_path, monkeypatch):
    root = tmp_path / "profile"
    root.mkdir()
    (root / "config.yaml").write_text("# Synthetic profile\n")
    for key in ("HOME", "HERMES_HOME", "HERMES_KANBAN_HOME"):
        monkeypatch.setenv(key, str(root))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(root / "kanban.db"))
    monkeypatch.setenv("PA_OBSERVE_NOW", NOW)
    monkeypatch.delenv("TRAVEL_LEDGER_DB", raising=False)
    return Ledger(root)


def invoke(root, *args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root,
                          capture_output=True, text=True, timeout=25)


def run_due(root, *args):
    result = invoke(root, "due", *args)
    assert (result.returncode, result.stderr) == (0, "")
    payload = json.loads(result.stdout)
    assert result.stdout == json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    return payload


def digest(pairs):
    return hashlib.sha256(json.dumps(sorted(pairs), separators=(",", ":")).encode()).hexdigest()


@pytest.mark.parametrize("linked", [False, True], ids=["ledger-only", "native-kanban"])
def test_due_matches_cron_and_preserves_databases(profile, linked, monkeypatch):
    root = profile.root
    board = root / "kanban.db"
    if linked:
        native = pytest.importorskip("hermes_cli.kanban_db_connect")
        with native.connect_closing(board) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert mode in {"wal", "delete"}  # Hermes avoids WAL with an older SQLite.
            conn.execute("INSERT INTO tasks (id, title, status, created_at) VALUES (?, ?, ?, ?)",
                         ("fixture-task", "Synthetic linked commitment", "done", 0))
            conn.commit()
        # A done Kanban task still needs confirmation at day2, but never wakes for due_at.
        _loop(profile, "linked", 2, opened_at=OPENED, kanban_task_id="fixture-task",
              due_at="2026-12-16T11:00:00+00:00")
        assert not board.with_suffix(".db-wal").exists()
        assert not board.with_suffix(".db-shm").exists()

    preferences(profile, {"timezone": "UTC"})
    rule(profile, "due_source_check", timezone="America/New_York", timezone_pinned=True)
    _loop(profile, "chase", 2, opened_at=OPENED, title=TITLE, next_step="Private step", notes="Private notes")
    _loop(profile, "snoozed", 2, opened_at=OPENED, snoozed_until=FUTURE)
    _loop(profile, "action-snoozed", 2, opened_at=OPENED, snooze_until="2026-12-16T09:00:00")
    _loop(profile, "future", 2, opened_at=OPENED, chase_at=FUTURE)
    _loop(profile, "closed", 2, opened_at=OPENED, confirmation={"by": "fixture", "at": NOW, "evidence": "reply"})
    _loop(profile, "deadline", 0, opened_at=NOW, due_at=DEADLINE, loop_kind="our_promise", next_actor="us")
    _loop(profile, "preclaimed", 2, opened_at=OPENED)
    claimed = auto.notification_occurrence_id("chase-step", "preclaimed", "day2")
    moment = dt.datetime.fromisoformat(NOW)
    assert auto.claim_notification(profile, claimed, rule_id="chase-step", now=moment)["claimed"]

    read_only = Ledger(root, timeout=5, read_only=True)
    marker = auto.notification_receipt(read_only, claimed)
    assert (marker["state"], marker["receipt"]) == ("claimed", None)
    assert "chase_log" not in read_only.get("action", "preclaimed")["fields"]
    before_actions = read_only.list("action")
    databases = [profile.path, board] if linked else [profile.path]
    original_bytes = {db: db.read_bytes() for db in databases}
    original_paths = set(root.rglob("*"))

    payload = run_due(root)
    items = [
        {"id": "deadline", "kind": "our_promise", "step": "due_at", "next_actor": "us",
         "next_chase_at": "2026-12-18T00:00:00+00:00", "due_at": DEADLINE},
        {"id": "chase", "kind": "waiting_on_them", "step": "day2", "next_actor": "them",
         "next_chase_at": "2026-12-16T00:00:00+00:00", "due_at": None},
    ]
    if linked:
        items.insert(1, {**items[-1], "id": "linked", "due_at": "2026-12-16T11:00:00+00:00"})
    pairs = [(item["id"], item["step"]) for item in items]
    assert payload == {"v": 1, "at": "2026-12-16T12:00:00+00:00", "open": 6 + linked,
                       "due_count": len(items), "by_kind": {"our_promise": 1, "waiting_on_them": 1 + linked},
                       "due": items, "truncated": False, "digest": digest(pairs), "owner_paused": False}

    titled = run_due(root, "--titles")
    assert titled == {**payload, "due": [{**item, "title": TITLE[:120] if item["id"] == "chase" else item["id"]}
                                        for item in items]}
    paths = set(root.rglob("*"))
    assert original_paths <= paths
    added = paths - original_paths
    assert added <= {db.with_name(db.name + suffix) for db in databases for suffix in ("-wal", "-shm")}
    assert all(path.stat().st_size == 0 for path in added if path.name.endswith("-wal"))
    if linked and mode == "wal":
        assert {board.with_suffix(".db-wal"), board.with_suffix(".db-shm")} <= added
    assert {db: db.read_bytes() for db in databases} == original_bytes
    assert read_only.list("action") == before_actions

    # Notification action IDs include the profile path, so keep that identity for the copy.
    copy = profile.path.with_name("cron-copy.sqlite")
    shutil.copy2(profile.path, copy)
    monkeypatch.setenv("TRAVEL_LEDGER_DB", str(copy))
    cron_ledger = Ledger(root)
    assert cron_ledger.path == copy
    cron = cron_precheck(cron_ledger, "due_source_check", enabled=True, moment=moment)
    assert cron["wakeAgent"]
    assert cron["chase_action_ids"] == (["linked", "chase"] if linked else ["chase"])
    assert cron["due_action_ids"] == ["deadline"]
    claim_ids = {row["action_id"] for row in cron_ledger.list("action") if row["fields"].get("rule_id") == "chase-step"}
    expected_claims = {auto.notification_receipt(cron_ledger, auto.notification_occurrence_id("chase-step", identity, step))["action_id"]
                       for identity, step in pairs if step != "due_at"}
    assert claim_ids - {marker["action_id"]} == expected_claims
    assert auto.notification_receipt(cron_ledger, claimed) == marker
    print(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def test_due_bounds_scan_and_output(profile):
    for i in reversed(range(501)):
        _loop(profile, f"loop-{i:03d}", 2, opened_at=OPENED)
    payload = run_due(profile.root)
    assert payload["open"] == 501
    assert payload["truncated"] is True
    assert payload["due_count"] == 500
    assert payload["by_kind"] == {"waiting_on_them": 500}
    assert [item["id"] for item in payload["due"]] == [f"loop-{i:03d}" for i in range(50)]
    assert payload["digest"] == digest([(f"loop-{i:03d}", "day2") for i in range(500)])


def test_due_exit_codes(profile, tmp_path):
    for args, root, code in [(("due",), tmp_path, 3), (("due", "--bad"), profile.root, 2),
                             (("due", "--titles", "extra"), profile.root, 2)]:
        result = invoke(root, *args)
        assert (result.returncode, result.stdout, result.stderr) == (code, "", "")


@pytest.mark.parametrize("probe", ["due", "open"])
def test_observe_preflight_uses_profile_ledger_override(profile, tmp_path, monkeypatch, probe):
    root = profile.root
    _loop(profile, "fixture", 2, opened_at=OPENED)
    default = invoke(root, probe)
    assert (default.returncode, default.stderr) == (0, "")
    assert json.loads(default.stdout)["open"] == 1

    outside = tmp_path / "outside.sqlite"
    shutil.copy2(profile.path, outside)
    missing = root / "state" / "missing.sqlite"
    for invalid in (outside, root, missing):
        monkeypatch.setenv("TRAVEL_LEDGER_DB", str(invalid))
        rejected = invoke(root, probe)
        assert (rejected.returncode, rejected.stdout, rejected.stderr) == (3, "", "")
    assert not missing.exists()

    relocated = profile.path.rename(profile.path.with_name("relocated.sqlite"))
    monkeypatch.setenv("TRAVEL_LEDGER_DB", str(relocated.relative_to(root)))
    result = invoke(root, probe)
    assert (result.returncode, result.stdout, result.stderr) == (0, default.stdout, "")
    assert not profile.path.exists()


def test_due_watchdog(monkeypatch, capfd):
    class Timer:
        def __init__(self, budget, callback):
            assert budget == 20
            self.callback = callback

        def start(self):
            self.callback()

        def cancel(self):
            pass

    monkeypatch.setattr(observe.threading, "Timer", Timer)
    monkeypatch.setattr(observe.os, "_exit", sys.exit)
    with pytest.raises(SystemExit) as stopped:
        observe.main(["due"])
    assert stopped.value.code == 0
    assert capfd.readouterr().out == '{"available":false,"timeout":true,"v":1}\n'


def test_due_reports_owner_pause(profile):
    root = profile.root
    assert run_due(root)["owner_paused"] is False
    preferences(profile, {"paused": True})
    assert run_due(root)["owner_paused"] is True
    preferences(profile, {"paused": False, "snooze_until": FUTURE})
    assert run_due(root)["owner_paused"] is True

    # A snooze without an offset reads in the due routine's zone, as cron reads it. NOW is 12:00 UTC.
    preferences(profile, {"timezone": "Asia/Bangkok", "snooze_until": "2026-12-16T18:00"})
    assert run_due(root)["owner_paused"] is False  # 18:00 Bangkok = 11:00 UTC, past
    rule(profile, "due_source_check", timezone="America/New_York", timezone_pinned=True)
    assert run_due(root)["owner_paused"] is True  # 18:00 New York = 23:00 UTC, ahead
    preferences(profile, {"snooze_until": "2026-12-16T11:00:00+00:00"})
    assert run_due(root)["owner_paused"] is False  # a past snooze


def test_open_lists_every_open_loop_read_only(profile):
    root = profile.root
    preferences(profile, {"timezone": "UTC"})
    _loop(profile, "chase", 2, opened_at=OPENED, title=TITLE, next_step="Private step", notes="Private notes")
    _loop(profile, "future", 2, opened_at=OPENED, chase_at=FUTURE)
    _loop(profile, "deadline", 0, opened_at=NOW, due_at=DEADLINE, loop_kind="our_promise", next_actor="us")
    _loop(profile, "old", 30, opened_at="2026-11-10T08:00:00+00:00",
          chase_log=[{"step": "escalate", "at": "2026-11-21T08:00:00+00:00"}])
    _loop(profile, "closed", 2, opened_at=OPENED, confirmation={"by": "fixture", "at": NOW, "evidence": "reply"})
    # next_actions keeps a closed loop while its transaction is in flight; open must still leave it out.
    profile.put("action", "inflight", {"title": "Book", "loop_kind": "our_promise", "next_actor": "us",
                                       "opened_at": OPENED, "confirmation": {"by": "fixture", "at": NOW, "evidence": "reply"}},
                action_type="commitment")
    profile.prepare("inflight", {"provider": "restaurant", "final_action": "reserve"})
    with profile.connect() as conn:
        conn.execute("update actions set status='prepared' where action_id='inflight'")
    original = profile.path.read_bytes()
    result = invoke(root, "open")
    assert (result.returncode, result.stderr) == (0, "")
    payload = json.loads(result.stdout)
    assert profile.path.read_bytes() == original
    rows = {row["id"]: row for row in payload["loops"]}
    assert set(rows) == {"chase", "future", "deadline", "old"}  # closed loops are not open
    assert payload["open"] == 4 and payload["truncated"] is False and payload["owner_paused"] is False
    assert rows["future"]["chase_at_set"] is True and rows["future"]["step"] == "none"
    assert rows["chase"]["chase_at_set"] is False and rows["chase"]["step"] == "day2"
    assert rows["deadline"]["due_at"] == DEADLINE
    assert rows["old"]["escalated"] is True and rows["old"]["next_chase_at"] is None
    assert rows["old"]["age_days"] == 36
    assert set(rows["chase"]) == {"id", "kind", "state", "next_actor", "step", "next_chase_at", "due_at",
                                  "chase_at_set", "escalated", "age_days"}  # no titles, notes or steps' text
    assert {row["state"] for row in rows.values()} == {"open"}
    assert set(payload) == {"v", "at", "open", "loops", "truncated", "owner_paused"}
    assert result.stdout == json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    titled_run = invoke(root, "open", "--titles")
    assert titled_run.returncode == 0
    titled = json.loads(titled_run.stdout)
    assert {row["id"]: row["title"] for row in titled["loops"]}["chase"] == TITLE[:120]
    assert invoke(root, "open", "--bogus").returncode == 2
