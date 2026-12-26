"""A PA ledger that can't be opened stops PA and what it governs, not the host's other tools (#480)."""
import os
import sqlite3
import stat
import threading
import time

import pytest

from test_gateway_state_unavailable import ARGS, FUTURE_TOOL, Context, ledger_path, load_plugin_entrypoint

HOST = ["terminal", "memory", "write_file", "other_plugin_tool"]


def start(profile):
    """A fresh start of the host: a new module, so nothing is left in memory."""
    os.environ["HERMES_HOME"] = str(profile)
    context, module = Context(), load_plugin_entrypoint()
    __import__(module.__name__ + ".personal_assistant.native_gateway_runtime", fromlist=["x"])._SCOPE_INDEXES.clear()
    module.register(context)
    pa = lambda operation, data: context.tools["pa"]["handler"]({"operation": operation, "data": data}, session_id="s", task_id="s")
    call = lambda tool, args=None, session="s": context.hooks["pre_tool_call"](tool_name=tool, args=args or {"a": 1}, session_id=session, task_id=session)
    return pa, call, module


def prepare(pa, name, tool):
    return pa("authorization_prepare", {
        "protocol": "pa.action-authorization/v1", "action_id": name, "workflow_id": "w", "workflow_revision": "w-v1", "tool_name": tool, "tool_args": ARGS,
        "reliability_profile": "exact", "risk_class": "external_write", "authority": {"mode": "exact_confirmation", "subject": "fixture-owner", "scope_digest": "fixture-scope"},
        "source_revision": "v1", "fresh_until": "2090-01-01T00:00:00+00:00", "execution_budget": 1, "required_pre_action_projections": ["authority"],
        "preconditions": {"authority": "confirmed"}, "expected_readback": "fixture-readback/v1"})


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    profile = tmp_path / "profile"
    profile.mkdir(mode=0o700)
    return profile


def malformed(path):
    path.write_bytes(b"this is not a sqlite database" * 64)


def unreadable(path):
    path.chmod(0)
    if os.access(path, os.R_OK):
        pytest.skip("filesystem or user ignores chmod permission bits")


def gone(path):
    path.unlink()
    path.mkdir()


@pytest.mark.parametrize("damage", [malformed, unreadable, gone])
def test_after_a_restart_only_pa_and_what_it_governs_stay_blocked(profile, damage):
    pa, call, _ = start(profile)
    assert "error" not in prepare(pa, "waiting", "mail_send") and "error" not in prepare(pa, "sent", FUTURE_TOOL)
    pa("authorization_confirm", {"action_id": "sent", "confirmation": "approved"})
    assert call(FUTURE_TOOL, ARGS) is None  # Sent once, with the owner's yes.
    damage(ledger_path(profile))

    _, call, _ = start(profile)
    assert all(call(tool) is None for tool in HOST)
    for tool in ("mail_send", FUTURE_TOOL):  # Not without the yes, and not a second time; not with other arguments either.
        for args in (ARGS, {"widget": "other"}):
            blocked = call(tool, args)
            assert (blocked["reason_code"], blocked["action"]) == ("DENY_STATE_UNAVAILABLE", "block")
            assert "the host's other tools" in blocked["recovery"]
    assert call("mail_send", ARGS, session="another chat") is None  # As with a ledger: PA governs an action in its chat.
    assert all(call(tool)["reason_code"] == "DENY_STATE_UNAVAILABLE" for tool in ("pa", "pa_call", "pa_desk"))


def test_a_locked_ledger_makes_the_host_wait_once(profile, monkeypatch):
    start(profile)[1]("terminal")
    blocker = sqlite3.connect(ledger_path(profile))
    blocker.execute("begin exclusive")
    try:
        _, call, module = start(profile)
        state = __import__(module.__name__ + ".personal_assistant.state", fromlist=["x"])
        tries = []
        real = state.Ledger.__init__
        monkeypatch.setattr(state.Ledger, "__init__", lambda self, root, **k: (tries.append(1), real(self, root, timeout=0.05))[1])
        assert all(call(tool) is None for tool in HOST) and len(tries) == 1
        assert call("pa")["diagnostic_code"] == "STATE_UNAVAILABLE_LOCKED" and len(tries) == 2
        clock = time.monotonic()
        monkeypatch.setattr(module.time, "monotonic", lambda: clock + module.LEDGER_RETRY_SECONDS + 1)
        assert call("terminal") is None and len(tries) == 3
    finally:
        blocker.rollback()
        blocker.close()
    assert call("pa") is None and call("terminal") is None  # Healed without a restart.


@pytest.mark.parametrize("spoil", [lambda p: p.write_text("not a scope\n"), lambda p: p.write_text(p.read_text()[:-5]), lambda p: p.chmod(0), lambda p: p.unlink(),
                                   lambda p: (p.unlink(), p.symlink_to("/dev/null"))])
def test_without_a_readable_record_everything_stays_blocked_as_before(profile, spoil):
    pa, _, _ = start(profile)
    prepare(pa, "waiting", "mail_send")
    record = ledger_path(profile).with_name("travel.sqlite.scopes")
    spoil(record)
    if record.exists() and not record.is_symlink() and stat.S_IMODE(record.stat().st_mode) == 0 and os.access(record, os.R_OK):
        pytest.skip("filesystem or user ignores chmod permission bits")
    good = ledger_path(profile).read_bytes()
    malformed(ledger_path(profile))
    _, call, _ = start(profile)
    blocked = [call(tool) for tool in (*HOST, "mail_send")]
    assert all(row["reason_code"] == "DENY_STATE_UNAVAILABLE" and "record of the actions it governs" in row["recovery"] for row in blocked)
    assert call("read_file") is None

    ledger_path(profile).write_bytes(good)  # Once the ledger opens again, PA repairs the record from it where it may.
    if not record.is_symlink() and not (record.exists() and stat.S_IMODE(record.stat().st_mode) == 0):
        assert call("terminal") is None
        malformed(ledger_path(profile))
        _, call, _ = start(profile)
        assert call("terminal") is None and call("mail_send")["action"] == "block"


def test_the_record_holds_only_fingerprints_and_is_private(profile):
    pa, _, _ = start(profile)
    prepare(pa, "waiting", "mail_send"), prepare(pa, "waiting-2", "mail_send")
    record = ledger_path(profile).with_name("travel.sqlite.scopes")
    lines = record.read_text().splitlines()
    assert len(lines) == 2 and {len(line) for line in lines} == {64} and stat.S_IMODE(record.stat().st_mode) == 0o600


def test_nothing_is_prepared_if_the_record_cant_be_written(profile, monkeypatch):
    pa, call, module = start(profile)
    call("terminal")
    record = __import__(module.__name__ + ".personal_assistant.scope_record", fromlist=["x"])

    def full(self, lines):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(record.ScopeRecord, "add", full)
    assert "nothing was prepared" in prepare(pa, "waiting", "mail_send")
    assert "unknown action" in pa("authorization_status", {"action_id": "waiting"})


@pytest.mark.parametrize("fault", ["full disk at the first start", "record deleted while PA runs"])
def test_an_incomplete_record_doesnt_count(profile, monkeypatch, fault):
    pa, call, _ = start(profile)
    prepare(pa, "sent", "mail_send")
    pa("authorization_confirm", {"action_id": "sent", "confirmation": "approved"})
    assert call("mail_send", ARGS) is None and call("mail_send", ARGS)["reason_code"] == "DENY_ALREADY_CLAIMED"
    record = ledger_path(profile).with_name("travel.sqlite.scopes")
    record.unlink()
    if fault.startswith("full"):
        real = os.write
        monkeypatch.setattr(os, "write", lambda handle, data: 0 if data.endswith(b"\n") and len(data) >= 65 else real(handle, data))
        start(profile)[1]("terminal")
        monkeypatch.setattr(os, "write", real)
        assert not record.exists()  # Half a record is no record.
    else:
        prepare(pa, "waiting", "calendar_invite")
    malformed(ledger_path(profile))
    _, call, _ = start(profile)
    assert call("mail_send", ARGS)["action"] == "block" and call("terminal")["action"] == "block"


def test_calls_that_arrive_together_wait_for_one_try(profile, monkeypatch):
    start(profile)[1]("terminal")
    malformed(ledger_path(profile))
    _, call, module = start(profile)
    state, tries, answers = __import__(module.__name__ + ".personal_assistant.state", fromlist=["x"]), [], []
    real = state.Ledger.__init__

    def slow(self, root, **kwargs):
        tries.append(1)
        time.sleep(0.3)
        real(self, root, **kwargs)

    monkeypatch.setattr(state.Ledger, "__init__", slow)
    threads = [threading.Thread(target=lambda: answers.append(call("terminal"))) for _ in range(5)]
    [thread.start() for thread in threads], [thread.join() for thread in threads]
    assert answers == [None] * 5 and len(tries) == 1


def test_an_impossible_ledger_path_still_leaves_the_guard_in_place(profile, monkeypatch):
    monkeypatch.setenv("TRAVEL_LEDGER_DB", "/")
    _, call, _ = start(profile)
    assert call("terminal")["action"] == "block" and call("pa")["action"] == "block"


def test_a_record_that_another_process_just_made_is_kept(tmp_path, monkeypatch):
    from personal_assistant.scope_record import ScopeRecord
    ledger = tmp_path / "travel.sqlite"
    ledger.write_bytes(b"")
    record, theirs = ScopeRecord(ledger), ScopeRecord.line("s", "s", "mail_send")
    real = ScopeRecord.read

    def read(self):
        found = real(self)
        monkeypatch.setattr(ScopeRecord, "read", real)
        ScopeRecord(ledger).add([theirs])  # Between our look at the file and our write.
        return found

    monkeypatch.setattr(ScopeRecord, "read", read)
    record.sync(set())
    assert theirs in record.read()


def test_a_repair_keeps_what_another_process_is_about_to_commit(tmp_path):
    from personal_assistant.scope_record import ScopeRecord
    ledger = tmp_path / "travel.sqlite"
    ledger.write_bytes(b"")
    record, mine, theirs = ScopeRecord(ledger), ScopeRecord.line("s", "s", "mail_send"), ScopeRecord.line("t", "t", "calendar_invite")
    record.sync({mine})
    record.path.write_text(record.path.read_text() + "torn\n")
    ScopeRecord(ledger).add([theirs])  # After our look at the ledger, before our repair.
    record.sync({mine})
    assert {mine, theirs} <= record.read()


def test_two_writers_wait_for_each_other(tmp_path):
    from personal_assistant.scope_record import ScopeRecord
    ledger = tmp_path / "travel.sqlite"
    ledger.write_bytes(b"")
    record, line = ScopeRecord(ledger), ScopeRecord.line("s", "s", "mail_send")
    record.sync(set())
    with record._locked():
        other = threading.Thread(target=lambda: ScopeRecord(ledger).add([line]))
        other.start()
        other.join(0.3)
        assert other.is_alive() and line not in record.read()
    other.join(5)
    assert line in record.read() and stat.S_IMODE(os.stat(f"{record.path}.lock").st_mode) == 0o600


def test_an_old_record_doesnt_stay_if_it_cant_be_brought_up_to_date(tmp_path, monkeypatch):
    from personal_assistant.scope_record import ScopeRecord
    ledger = tmp_path / "travel.sqlite"
    ledger.write_bytes(b"")
    record, old, new = ScopeRecord(ledger), ScopeRecord.line("s", "s", "mail_send"), ScopeRecord.line("t", "t", "mail_send")
    record.sync({old})
    monkeypatch.setattr(os, "write", lambda handle, data: 0)  # The disk is full, and an older PA saved `new` meanwhile.
    record.sync({old})  # Nothing to add: it stays.
    assert record.read() is not None
    with pytest.raises(OSError):
        record.sync({old, new})
    assert record.read() is None


@pytest.mark.parametrize("make", [os.mkdir, os.mkfifo])
def test_a_record_that_is_no_file_costs_no_handle_and_no_wait(tmp_path, make):
    from personal_assistant.scope_record import ScopeRecord
    ledger = tmp_path / "travel.sqlite"
    ledger.write_bytes(b"")
    record = ScopeRecord(ledger)
    make(record.path)
    before = len(os.listdir("/dev/fd"))
    assert [record.read() for _ in range(20)] == [None] * 20 and len(os.listdir("/dev/fd")) == before


def test_what_pa_refuses_to_prepare_leaves_no_mark(profile):
    pa, call, _ = start(profile)
    call("terminal")
    assert "error" in pa("authorization_prepare", {"protocol": "pa.action-authorization/v1", "action_id": "odd", "tool_name": "terminal", "tool_args": ARGS})
    malformed(ledger_path(profile))
    _, call, _ = start(profile)
    assert call("terminal") is None
