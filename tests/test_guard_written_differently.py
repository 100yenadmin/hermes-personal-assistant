"""A governed action stays governed if the model writes its target differently: as text, as packed JSON, in a list of one."""
import importlib.util
import json
import sys
import types

import pytest

from personal_assistant.action_gateway import ActionAuthorizationStore, Gateway, canonical_json
from personal_assistant.native_gateway_runtime import NativeActionAuthorizationStore, NativeGateway
from personal_assistant.action_gateway import args_digest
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
    ({"to": "ana@example.invalid", "n": 2}, [("n",)], [{"to": "ana@example.invalid", "n": "2"}, {"to": "ana@example.invalid", "n": 2.0}, {"to": "ana@example.invalid", "n": [2]}]),
    ({"to": ["ana@example.invalid"]}, [("to",)], [{"to": "ana@example.invalid"}, {"to": '["ana@example.invalid"]'}, {"to": " Ana@Example.invalid "}]),
    ({"to": "ana@example.invalid"}, [("to",)], [{"to": ["ana@example.invalid"]}, {"to": "ANA@example.invalid"}]),
    ({"event": {"id": "e1", "all": True}}, [("event", "id")], [{"event": '{"id": "e1", "all": true}'}, {"event": [{"id": "e1"}]}]),
    ({"event": {"id": "e1", "all": True}}, [("event",)], [{"event": '{"all": true, "id": "e1"}'}, {"event": {"id": "e1", "all": "true"}}]),
    ({"to": ["ana@example.invalid", "rui@example.invalid"]}, [("to",)], [{"to": '["ana@example.invalid","rui@example.invalid"]'}, {"to": "rui@example.invalid, Ana <ana@example.invalid>"}, {"to": ["rui@example.invalid", "ana@example.invalid"]}]),
    ({"to": "ana@example.invalid"}, [("to",)], [{"to": "Ana Costa <Ana@example.invalid>"}, {"to": ["<ana@example.invalid>"]}, {"to": "Ana < ana@example.invalid >"}, {"to": '"Costa, Ana" <ana@example.invalid>'}, {"to": '"rui@example.invalid" <ana@example.invalid>'}, {"to": r'"Ana \"Nini\" Costa" <ana@example.invalid>'}, {"to": 'Ana (12" vinyl) <ana@example.invalid>'}]),
    ({"to": "ana@example.invalid"}, [("to",)], [{"to": "ana@example.invalid,"}, {"to": "mailto:ana@example.invalid"}, {"to": {"email": "ana@example.invalid"}}]),
    ({"guests": [{"email": "ana@example.invalid"}, {"email": "rui@example.invalid"}]}, [("guests",)], [{"guests": [{"email": "rui@example.invalid"}, {"email": "Ana@example.invalid", "optional": False}]}, {"guests": "ana@example.invalid, rui@example.invalid"}]),
    ({"to": "o'neil@example.invalid"}, [("to",)], [{"to": "O'Neil <o'neil@example.invalid>"}]),
    ({"to": "jos\u00e9@example.invalid"}, [("to",)], [{"to": "jose\u0301@example.invalid"}]),
    ({"name": "Jos\u00e9"}, [("name",)], [{"name": "Jose\u0301"}]),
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


@pytest.mark.parametrize("other", [{"to": "rui@example.invalid"}, {"to": ["ana@example.invalid", "rui@example.invalid"]}, {"to": "Ana <rui@example.invalid>"}, {"to": "write to ana@example.invalid"}, {"to": ""}, {"to": None}, {}, {"to": {"x": "ana@example.invalid"}}])
def test_another_target_is_another_call(gateway, other):
    prepare(gateway, {"to": "ana@example.invalid"}, ("to",))
    assert call(gateway, other) is None


def test_other_guests_are_another_call(gateway):
    guests = lambda *names: {"guests": [{"email": f"{name}@example.invalid"} for name in names]}
    prepare(gateway, guests("ana", "rui"), ("guests",))
    assert call(gateway, guests("ana")) is None and call(gateway, guests("ana", "rui", "leo")) is None
    assert call(gateway, {"guests": [{"name": "ana"}, {"name": "rui"}]}) is None


def test_a_very_long_text_takes_no_time(gateway):
    import time
    prepare(gateway, {"to": "ana@example.invalid"}, ("to",))
    start = time.perf_counter()
    for text in (" " * 200_000 + "x", "a" * 200_000, '"' * 200_001, "," * 200_000, "a." * 100_000 + "@", "<" * 200_000, "message: " + r'\"word\" ' * 25_000, '"' + "\\" * 200_000, "<" + " " * 200_000, "<ana@example.invalid" + " " * 200_000):
        assert call(gateway, {"to": text}) is None
    assert time.perf_counter() - start < 5


def test_another_tool_and_an_odd_text_pass(gateway):
    prepare(gateway, {"to": "[Draft] x"}, ("to",))
    assert call(gateway, {"to": "ana"}, "other_tool") is None and call(gateway, {"to": "[Draft] y"}) is None
    assert call(gateway, {"to": ["[Draft] x"]}) == "DENY_ACTION_CHANGED"


@pytest.mark.parametrize("prepared,other", [("print('A')", "print('a')"), ("print( 'A')", "print('A')"), ("2", "2.0"), ("Event-Ab1", "Event-aB1"), ("print('Ana@example.invalid')", "print('ana@example.invalid')")])
def test_any_other_text_counts_as_it_is(gateway, prepared, other):
    prepare(gateway, {"code": prepared}, ("code",))
    assert call(gateway, {"code": other}) is None and call(gateway, {"code": prepared}) == "DENY_APPROVAL_REQUIRED"


def test_an_expired_yes_doesnt_block_a_new_one(gateway):
    mail = {"to": "ana@example.invalid", "body": "first"}
    prepare(gateway, mail, ("to",), action="old"), say_yes(gateway, "old")
    with gateway.store.ledger.connect() as conn:
        conn.execute("update pa_action_authorizations set fresh_until='2026-12-31T00:00:00+00:00'")
    assert call(gateway, mail) == "DENY_STALE"
    other = {"to": ["ana@example.invalid"], "body": "first"}
    for again in (mail, other):
        name = "new" + str(again is mail)
        prepare(gateway, again, ("to",), action=name)
        assert call(gateway, again) == "DENY_APPROVAL_REQUIRED"
        say_yes(gateway, name)
        assert call(gateway, again) is None and call(gateway, again) is not None


def say_yes(gateway, action="mail", revision="1"):
    with gateway.store.ledger.connect() as conn:
        conn.execute("update pa_action_authorizations set status='authorized' where action_id=?", (f"{action}-{revision}",))
        conn.execute("insert or replace into actions values(?,'','commitment','','approved_revision',?,?,?)", (action, '{"action_revision": "%s"}' % revision, NOW, NOW))


def test_two_mails_to_one_person(gateway):
    """Each needs its own yes and runs once, whatever became of the one before, and in every spelling."""
    first, second = {"to": "ana@example.invalid", "body": "first"}, {"to": ["ana@example.invalid"], "body": "second"}
    prepare(gateway, first, ("to",), action="one"), prepare(gateway, second, ("to",), action="two")
    say_yes(gateway, "one")
    assert call(gateway, second) == "DENY_APPROVAL_REQUIRED" and call(gateway, first) is None
    say_yes(gateway, "two")
    assert call(gateway, first) == "DENY_ALREADY_CLAIMED" and call(gateway, second) is None
    assert call(gateway, second) == "DENY_ALREADY_CLAIMED" and call(gateway, {**second, "body": "third"}) == "DENY_ACTION_AMBIGUOUS"


def test_the_same_mail_once_more_with_a_new_yes(gateway):
    mail = {"to": "ana@example.invalid", "body": "Good morning"}
    prepare(gateway, mail, ("to",), action="monday"), say_yes(gateway, "monday")
    assert call(gateway, mail) is None and call(gateway, mail) == "DENY_ALREADY_CLAIMED"
    prepare(gateway, mail, ("to",), action="tuesday")
    assert call(gateway, mail) == "DENY_APPROVAL_REQUIRED"
    say_yes(gateway, "tuesday")
    assert call(gateway, mail) is None and call(gateway, mail) == "DENY_ALREADY_CLAIMED"


def test_two_open_ones_for_one_call_are_ambiguous(gateway):
    mail = {"to": "ana@example.invalid", "body": "Hello"}
    prepare(gateway, mail, ("to",), action="one"), prepare(gateway, mail, ("to",), action="two"), say_yes(gateway, "one")
    assert call(gateway, mail) == "DENY_ACTION_AMBIGUOUS"


def test_prepared_twice_is_one_action_also_across_an_update(gateway):
    args = {"to": "ana@example.invalid"}
    first = prepare(gateway, args, ("to",))
    assert prepare(gateway, args, ("to",))["action_id"] == first["action_id"]
    with gateway.store.ledger.connect() as conn:  # As the version before saves it.
        [row] = conn.execute("select envelope_json from pa_action_authorizations").fetchall()
        older = canonical_json({key: value for key, value in json.loads(row[0]).items() if key != "spellings"})
        conn.execute("update pa_action_authorizations set envelope_json=?", (older,))
    assert prepare(gateway, args, ("to",))["action_id"] == first["action_id"]


@pytest.mark.parametrize("deep", [60, 1200])
def test_something_very_deep_is_no_way_out(gateway, deep):
    packed = '{"a":' * deep + '1' + '}' * deep
    prepare(gateway, {"to": "ana@example.invalid", "x": packed}, ("to",), ("x",))
    assert call(gateway, {"to": ["ana@example.invalid"], "x": packed}) == "DENY_ACTION_CHANGED"


def test_an_action_from_before_the_update_still_holds(gateway):
    prepare(gateway, {"to": "ana@example.invalid"}, ("to",))
    with gateway.store.ledger.connect() as conn:
        conn.execute("update pa_action_authorizations set envelope_json=replace(envelope_json, 'spellings', 'older')")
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
    with repaired.store.ledger.connect() as conn:  # What an older version reads after going back: the form that was prepared.
        [row] = conn.execute("select args_digest, target_digest from pa_action_authorizations").fetchall()
    assert row["args_digest"] == args_digest(prepared)
    assert call(repaired, forms[0]) is None and [call(repaired, form) for form in forms] == ["DENY_ALREADY_CLAIMED"] * 2


@pytest.fixture
def renaming(tmp_path, monkeypatch):
    """A host that shows the model other names than the tool has, and wraps an object in a list."""
    def coerce(name, args):
        if "user_id" in args:
            args["user id"] = args.pop("user_id")
        if isinstance(args.get("guests"), dict):
            args["guests"] = [args["guests"]]
        return args
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", types.SimpleNamespace(coerce_tool_args=coerce))
    tmp_path.chmod(0o700)
    made = NativeGateway(NativeActionAuthorizationStore(Ledger(tmp_path), PROFILE_ID), policy())
    made.now = lambda: NOW
    return made


def test_a_repair_that_takes_two_rounds(renaming, monkeypatch):
    def coerce(name, args):
        value = args.get("event")
        return {"event": json.loads(value)} if isinstance(value, str) else {"event": {{"_id": "$id"}.get(key, key): item for key, item in value.items()}}
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", types.SimpleNamespace(coerce_tool_args=coerce))
    prepare(renaming, {"event": {"_id": "e1"}}, ("event", "_id"))
    for form in ({"event": '{"_id": "e1"}'}, {"event": {"$id": "e1"}}):
        assert call(renaming, form) == "DENY_APPROVAL_REQUIRED"
    say_yes(renaming)
    assert call(renaming, {"event": '{"_id": "e1"}'}) is None and call(renaming, {"event": {"_id": "e1"}}) == "DENY_ALREADY_CLAIMED"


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


def test_a_renamed_key_is_one_call_in_every_spelling(renaming, monkeypatch):
    """Hermes makes the same call of both, so both are the one action."""
    def coerce(name, args):
        return {{"user_id": "user id"}.get(key, key): int(float(value)) if key in ("user_id", "user id") else value for key, value in args.items()}
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", types.SimpleNamespace(coerce_tool_args=coerce))
    forms = [{"user_id": "2.0", "body": "first"}, {"user_id": 2, "body": "first"}, {"user id": 2, "body": "first"}]
    prepare(renaming, forms[0], ("user_id",))
    assert [call(renaming, form) for form in forms] == ["DENY_APPROVAL_REQUIRED"] * 3
    assert call(renaming, {"user_id": "2.0", "body": "second"}) == "DENY_ACTION_CHANGED" and call(renaming, {"user_id": 3, "body": "first"}) is None
    say_yes(renaming)
    assert call(renaming, forms[1]) is None and [call(renaming, form) for form in forms] == ["DENY_ALREADY_CLAIMED"] * 3


@pytest.mark.parametrize("args,path,other", [({"user_id": "A"}, ("user_id",), {"user_id": ["A"]}), ({"guests": {"id": 2}}, ("guests", "id"), {"guests": [{"id": "2"}]})])
def test_a_renamed_key_and_a_wrapped_object(renaming, args, path, other):
    prepare(renaming, args, path)
    assert call(renaming, args) == "DENY_APPROVAL_REQUIRED" and call(renaming, other) in {"DENY_ACTION_CHANGED", "DENY_APPROVAL_REQUIRED"}
    say_yes(renaming)
    assert call(renaming, args) is None and call(renaming, args) == "DENY_ALREADY_CLAIMED" and call(renaming, other) is not None


def test_two_names_that_only_look_alike(renaming):
    prepare(renaming, {"user-id": "A"}, ("user-id",))
    assert call(renaming, {"user.id": "A"}) is None and call(renaming, {"user-id": "A"}) == "DENY_APPROVAL_REQUIRED"


def test_prepared_before_the_tool_was_there(repaired, monkeypatch):
    """The schema comes later: the very call that was approved still runs, once."""
    known = sys.modules["tools.arg_coercion"]
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", types.SimpleNamespace(coerce_tool_args=lambda name, args: args))
    args = {"to": "ana@example.invalid", "n": "2"}
    prepare(repaired, args, ("to",)), say_yes(repaired)
    monkeypatch.setitem(sys.modules, "tools.arg_coercion", known)
    assert call(repaired, {"to": ["ana@example.invalid"], "n": 2}) == "DENY_ACTION_CHANGED"
    assert call(repaired, args) is None and call(repaired, args) == "DENY_ALREADY_CLAIMED"


def test_an_unrelated_call_isnt_repaired_twice(repaired, monkeypatch):
    prepare(repaired, {"to": ["ana@example.invalid"], "n": 2}, ("to",))
    monkeypatch.setattr(type(repaired.store), "as_received", lambda *args: pytest.fail("only for a tool with a prepared action"))
    assert call(repaired, {"to": "x"}, "other_tool") is None
