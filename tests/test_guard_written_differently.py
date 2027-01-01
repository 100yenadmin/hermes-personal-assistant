"""A governed action stays governed if the model writes its target differently: as text, as packed JSON, in a list of one."""
import importlib.util
import sys
import types

import pytest

from personal_assistant.action_gateway import ActionAuthorizationStore, Gateway
from personal_assistant.native_gateway_runtime import NativeActionAuthorizationStore, NativeGateway
from personal_assistant.state import Ledger
from test_opt_in_gateway import NOW, PROFILE_ID, SESSION_ID, TASK_ID, envelope, policy

SEND = "send_message"


def governed(args, *paths, action="mail", revision="1"):
    at = lambda path: __import__("functools").reduce(lambda value, key: value[key], path, args)
    return {**envelope(f"{action}-{revision}", args), "tool_name": SEND, "pa_action_id": action, "action_revision": revision,
            "semantic_target": {"paths": [list(path) for path in paths], "value": [at(path) for path in paths]}}


def call(gateway, args, tool=SEND):
    result = gateway.evaluate({"tool_name": tool, "tool_input": args, "session_id": SESSION_ID, "task_id": TASK_ID})
    return result and result["reason_code"]


@pytest.fixture(params=["generic", "native"])
def gateway(request, tmp_path, monkeypatch):
    """Without Hermes's own repair: what PA can tell by itself."""
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", None)
    tmp_path.chmod(0o700)
    store, kind = (ActionAuthorizationStore, Gateway) if request.param == "generic" else (NativeActionAuthorizationStore, NativeGateway)
    ledger = Ledger(tmp_path)
    made = kind(store(ledger, PROFILE_ID), policy())
    made.now = lambda: NOW
    return made


def prepare(gateway, args, *paths, **extra):
    return gateway.store.prepare(governed(args, *paths, **extra), session_id=SESSION_ID, task_id=TASK_ID, at=NOW)


SAME = [
    ({"to": "ana@example.invalid", "n": 2}, [("n",)], [{"to": "ana@example.invalid", "n": "2"}, {"to": "ana@example.invalid", "n": 2.0}, {"to": "ana@example.invalid", "n": "2.0"}, {"to": "ana@example.invalid", "n": [2]}]),
    ({"to": ["ana@example.invalid"]}, [("to",)], [{"to": "ana@example.invalid"}, {"to": '["ana@example.invalid"]'}, {"to": " Ana@Example.invalid "}]),
    ({"to": "ana@example.invalid"}, [("to",)], [{"to": ["ana@example.invalid"]}, {"to": "ANA@example.invalid"}]),
    ({"event": {"id": "e1", "all": True}}, [("event", "id")], [{"event": '{"id": "e1", "all": true}'}, {"event": [{"id": "e1"}]}]),
    ({"event": {"id": "e1", "all": True}}, [("event",)], [{"event": '{"all": true, "id": "e1"}'}, {"event": {"id": "e1", "all": "true"}}]),
    ({"to": ["ana@example.invalid", "rui@example.invalid"]}, [("to",)], [{"to": '["ana@example.invalid","rui@example.invalid"]'}]),
]


@pytest.mark.parametrize("args,paths,others", SAME)
def test_written_differently_it_doesnt_pass(gateway, args, paths, others):
    prepare(gateway, args, *paths)
    assert call(gateway, args) == "DENY_APPROVAL_REQUIRED"
    for other in others:
        assert call(gateway, other) == "DENY_ACTION_CHANGED", other


@pytest.mark.parametrize("args,paths,others", SAME)
def test_a_yes_is_for_the_prepared_form_and_once(gateway, args, paths, others):
    prepare(gateway, args, *paths)
    with gateway.store.ledger.connect() as conn:
        conn.execute("update pa_action_authorizations set status='authorized'")
        conn.execute("insert or replace into actions values('mail','','commitment','','approved_revision','{\"action_revision\": \"1\"}',?,?)", (NOW, NOW))
    for other in others:
        assert call(gateway, other) == "DENY_ACTION_CHANGED"
    assert call(gateway, args) is None
    for again in (args, *others):
        assert call(gateway, again) is not None  # Used up, however it is written.


@pytest.mark.parametrize("other", [{"to": "rui@example.invalid"}, {"to": ["ana@example.invalid", "rui@example.invalid"]}, {"to": ""}, {"to": None}, {}, {"to": {"x": "ana@example.invalid"}}])
def test_another_target_is_another_call(gateway, other):
    prepare(gateway, {"to": "ana@example.invalid"}, ("to",))
    assert call(gateway, other) is None


def test_another_tool_and_an_odd_text_pass(gateway):
    prepare(gateway, {"to": "[Draft] x"}, ("to",))
    assert call(gateway, {"to": "ana"}, "other_tool") is None and call(gateway, {"to": "[Draft] y"}) is None
    assert call(gateway, {"to": "[draft]  X"}) == "DENY_ACTION_CHANGED"


def test_the_exact_one_comes_before_one_that_only_looks_alike(gateway):
    prepare(gateway, {"to": "AB"}, ("to",), action="one"), prepare(gateway, {"to": "ab"}, ("to",), action="two")
    for to in ("AB", "ab"):
        assert call(gateway, {"to": to}) == "DENY_APPROVAL_REQUIRED"
    assert call(gateway, {"to": "Ab"}) == "DENY_ACTION_AMBIGUOUS"


def test_an_action_from_before_the_update_still_holds(gateway):
    prepare(gateway, {"to": "ana@example.invalid"}, ("to",))
    with gateway.store.ledger.connect() as conn:
        conn.execute("update pa_action_authorizations set envelope_json=replace(envelope_json, 'loose_digest', 'older')")
    assert call(gateway, {"to": "ana@example.invalid"}) == "DENY_APPROVAL_REQUIRED"


@pytest.fixture
def repaired(tmp_path, monkeypatch):
    """With a host that repairs the arguments after the hook."""
    def coerce(name, args):
        if isinstance(args.get("n"), str):
            args["n"] = int(args["n"])
        if isinstance(args.get("to"), str):
            args["to"] = [args["to"]]
        return args
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", types.SimpleNamespace(coerce_tool_args=coerce))
    tmp_path.chmod(0o700)
    made = NativeGateway(NativeActionAuthorizationStore(Ledger(tmp_path), PROFILE_ID), policy())
    made.now = lambda: NOW
    return made


@pytest.mark.parametrize("prepared", [{"to": "ana@example.invalid", "n": "2"}, {"to": ["ana@example.invalid"], "n": 2}])
def test_what_the_host_repairs_is_one_action(repaired, prepared):
    """Prepared in one form and called in the other, it is the same approved call: once."""
    given = {key: value for key, value in prepared.items()}
    prepare(repaired, prepared, ("to",), ("n",))
    assert prepared == given  # The caller's own arguments stay as they are.
    forms = [{"to": "ana@example.invalid", "n": "2"}, {"to": ["ana@example.invalid"], "n": 2}]
    assert [call(repaired, form) for form in forms] == ["DENY_APPROVAL_REQUIRED"] * 2
    with repaired.store.ledger.connect() as conn:
        conn.execute("update pa_action_authorizations set status='authorized'")
        conn.execute("insert or replace into actions values('mail','','commitment','','approved_revision','{\"action_revision\": \"1\"}',?,?)", (NOW, NOW))
    assert call(repaired, forms[0]) is None and [call(repaired, form) for form in forms] == ["DENY_ALREADY_CLAIMED"] * 2


def test_a_repair_that_fails_changes_nothing(repaired, monkeypatch):
    def broken(name, args):
        raise RuntimeError("no schema")
    prepare(repaired, {"to": ["ana@example.invalid"], "n": 2}, ("n",))
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", types.SimpleNamespace(coerce_tool_args=broken))
    assert call(repaired, {"to": ["ana@example.invalid"], "n": "2"}) == "DENY_ACTION_CHANGED"


@pytest.mark.skipif(importlib.util.find_spec("tools") is None or importlib.util.find_spec("tools.arg_coercion") is None, reason="needs Hermes")
def test_hermes_still_has_the_repair():
    from tools.arg_coercion import coerce_tool_args
    assert coerce_tool_args("a_tool_nobody_registered", {"n": "2"}) == {"n": "2"}
