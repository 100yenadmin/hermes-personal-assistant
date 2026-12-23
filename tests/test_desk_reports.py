import json
from pathlib import Path

import pytest

from personal_assistant import desk, desk_reports
from personal_assistant.desk_hooks import register_desk_hooks


T1, T2 = "thr_aaaa1111", "thr_bbbb2222"


class Ctx:
    def register_hook(self, name, callback, **_):
        pass


def setup(tmp_path, reports="on", mode="shadow", **settings):
    config = {"desk_hooks": mode, "desk": {"enabled": True, "reports": reports, **settings}}
    hooks = register_desk_hooks(Ctx(), tmp_path, lambda key, default: config.get(key, default))
    return hooks, config["desk"]


def add_row(tmp_path, operation="task", proof_kind="artifact"):
    result = desk.dispatch(tmp_path, {"operation": operation, "data": {
        "title": "Fixture plan", "recipient": "Fixture", "deliverable": "Fixture plan", "trigger": "at",
        "done_when": "Plan arrives", "proof_kind": proof_kind, "next_at": "2030-01-01"}})
    return result["action_id"]


def short(row_id):
    return "desk:" + row_id.split(":")[-1][:8]


def send(hooks, content, thread=T1, **args):
    hooks.on_post_tool_call("birdie_send_message", {"to": "claude/fixture", "kind": "question", "content": content, **args},
                            json.dumps({"status": "queued", "thread_id": thread}))


def message(body, thread=T1, message_id="msg_1", kind="result"):
    return (f'<birdie-message from="claude" message_id="{message_id}" thread_id="{thread}" kind="{kind}">\n'
            f"{body}\n</birdie-message>\nFrom agent claude")


def receive(hooks, *messages):
    hooks.on_pre_llm_call(session_id="s", user_message="\n\n".join(messages), conversation_history=[])


def events(hooks, *names):
    if not hooks.log_path.exists():
        return []
    rows = map(json.loads, hooks.log_path.read_text().splitlines())
    return [row for row in rows if row["event"].startswith(names or ("report", "handoff"))]


def stored(tmp_path):
    return desk_reports.load_reports(tmp_path)


@pytest.mark.parametrize(("value", "expected"), [
    (None, "off"), (False, "off"), ("off", "off"), ("yes", "off"), ("shadow", "shadow"), ("on", "on"), (True, "on"),
])
def test_mode(value, expected):
    assert desk_reports.reports_mode({"reports": value}) == expected


def test_off_does_nothing(tmp_path):
    hooks, _ = setup(tmp_path, reports="off")
    row = add_row(tmp_path)
    send(hooks, f"Please do this. {short(row)}")
    receive(hooks, message(f"{short(row)} done: finished"))
    assert hooks.reports is None and events(hooks) == []
    assert not desk_reports._path(tmp_path).exists()


def test_shadow_logs_a_match_and_stores_no_report(tmp_path):
    hooks, config = setup(tmp_path, reports="shadow")
    row = add_row(tmp_path)
    before = desk.dispatch(tmp_path, {"operation": "list"}, config=config)
    send(hooks, f"Please do this. {short(row)}")
    receive(hooks, message(f"{short(row)} done: finished | proof: exports/plan.md"))
    linked, matched = events(hooks)
    assert linked["event"] == "report_linked" and linked["rows"] == [row] and linked["by"] == "id"
    assert matched["event"] == "report_matched" and matched["row"] == row and matched["kind"] == "done"
    assert matched["stored"] is False and matched["has_proof"] is True
    assert "finished" not in hooks.log_path.read_text()
    assert stored(tmp_path) == {}
    assert desk.dispatch(tmp_path, {"operation": "list"}, config=config) == before


def test_on_shows_a_dated_quote_and_changes_no_row(tmp_path):
    hooks, config = setup(tmp_path)
    other, row = add_row(tmp_path), add_row(tmp_path)
    before = {r["action_id"]: r for r in desk.dispatch(tmp_path, {"operation": "list"}, config=config)["rows"]}
    send(hooks, f"Please do this. desk:{row}")
    receive(hooks, message(f'All good.\nDetails here.\n**{short(row)} done: it "works" | proof: https://example.com/pr/1**'))
    rows = {r["action_id"]: r for r in desk.dispatch(tmp_path, {"operation": "list"}, config=config)["rows"]}
    report, = rows[row].pop("reports")
    assert (report["kind"], report["text"], report["proof"], report["from"]) == (
        "done", 'it "works"', "https://example.com/pr/1", "claude")
    assert rows == before
    page = (tmp_path / "exports/desk/DESK.md").read_text()
    assert page.index("## Reported done, check it") < page.index(row) < page.index("## Rung 5") < page.index(other)
    assert page.count(row) == 1
    assert f"  > {report['at'][:16].replace('T', ' ')} UTC, claude reported done: \"it 'works'\"" in page
    assert desk_reports._path(tmp_path).stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(("body", "kinds"), [
    ("{id} progress: half way", ["progress"]),
    ("Answer first.\n\n{id} blocked: need the key from Sam", ["blocked"]),
    ("- not a report\n`{id} done: ok`", ["done"]),
    ("{id} progress: one\nmiddle\n{id} done: two", ["progress", "done"]),
    ("First\n{id} done: in the middle\nLast", []),
    ("> {id} done: quoted\nLast", []),
    ("{id}\nPlease answer", []),
    ("{id} done:", []),
    ("{id} finished: ok", []),
    ("", []),
])
def test_only_the_first_and_last_lines_count(tmp_path, body, kinds):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(body.replace("{id}", short(row))))
    assert [report["kind"] for report in stored(tmp_path).get(row, [])] == kinds
    assert bool(events(hooks, "report_missing")) is not bool(kinds)


@pytest.mark.parametrize(("thread", "which", "reason"), [
    (T2, "row", "unknown_thread"), (T1, "other", "other_row"), (T1, "missing", "unknown_row"), (T1, "closed", "row_not_open"),
])
def test_a_report_that_does_not_fit_is_not_stored(tmp_path, thread, which, reason):
    hooks, _ = setup(tmp_path)
    ids = {"row": add_row(tmp_path), "other": add_row(tmp_path), "missing": "pa:desk:" + "0" * 16, "closed": add_row(tmp_path)}
    send(hooks, f"{short(ids['row'])} and {short(ids['closed'])}")
    desk.dispatch(tmp_path, {"operation": "park", "data": {"action_id": ids["closed"], "state": "dropped", "reason": "no"}})
    receive(hooks, message(f"{short(ids[which])} done: ok", thread=thread))
    unmatched, = events(hooks, "report_unmatched")
    assert unmatched["reason"] == reason
    assert stored(tmp_path) == {}


def test_a_message_quoted_inside_another_does_not_report(tmp_path):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message("See this:\n" + message(f"{short(row)} done: quoted"), thread=T2))
    assert stored(tmp_path) == {}


def test_an_ambiguous_short_id_names_no_row():
    ids = {"pa:desk:0123456789abcdef", "pa:desk:0123456700000000", "pa:desk:01234567ffffffff"}
    assert desk_reports.named_rows("desk:01234567", ids) == []
    assert desk_reports.named_rows("desk:01234567", {"pa:desk:01234567ffffffff"}) == ["pa:desk:01234567ffffffff"]
    assert desk_reports.named_rows("desk:pa:desk:0123456789abcdef", ids) == ["pa:desk:0123456789abcdef"]


def test_every_send_adds_its_thread_and_a_digest_reads_each_message(tmp_path):
    hooks, _ = setup(tmp_path)
    row, other = add_row(tmp_path), add_row(tmp_path)
    send(hooks, short(row), T1)
    send(hooks, f"Again: {short(row)}, and {short(other)}", T2)
    receive(hooks, message(f"{short(row)} progress: a", T1, "msg_1"), message(f"{short(other)} done: b", T2, "msg_2"),
            message(f"{short(row)} done: c", T2, "msg_3"))
    reports = stored(tmp_path)
    assert [report["text"] for report in reports[row]] == ["a", "c"]
    assert [report["text"] for report in reports[other]] == ["b"]


def test_the_same_message_is_stored_once_even_after_a_restart(tmp_path):
    row = None
    for _ in range(2):
        hooks, _ = setup(tmp_path)
        row = row or add_row(tmp_path)
        send(hooks, short(row))
        for _ in range(2):
            receive(hooks, message(f"{short(row)} done: once"))
    assert len(stored(tmp_path)[row]) == 1
    assert len(events(hooks, "report_matched")) == 2  # Once for each start, not once for each delivery.


def _turn(*calls):
    history = [{"role": "user", "content": "go"}]
    for index, (name, args, result) in enumerate(calls):
        history += [{"role": "assistant", "tool_calls": [
                        {"id": str(index), "function": {"name": name, "arguments": json.dumps(args)}}]},
                    {"role": "tool", "tool_call_id": str(index), "content": json.dumps(result)}]
    return [*history, {"role": "assistant", "content": "Done."}]


@pytest.mark.parametrize(("sends", "rows", "linked", "unlinked"), [(1, 1, 1, 0), (1, 0, 0, 1), (2, 1, 0, 2), (1, 2, 0, 1)])
def test_one_request_and_one_new_row_are_linked_by_turn(tmp_path, sends, rows, linked, unlinked):
    hooks, _ = setup(tmp_path)
    calls = [("birdie_send_message", {"kind": "question", "content": "Please"}, {"thread_id": f"thr_{index}"}) for index in range(sends)]
    calls += [("pa_desk", {"operation": "wait"}, {"ok": True, "action_id": add_row(tmp_path, "wait")}) for _ in range(rows)]
    hooks.on_pre_llm_call(session_id="s", user_message="hi", conversation_history=_turn(*calls))
    assert [event["by"] for event in events(hooks, "report_linked")] == ["turn"] * linked
    assert len(events(hooks, "handoff_unlinked")) == unlinked


def test_a_failed_send_and_an_answer_link_nothing(tmp_path):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    hooks.on_post_tool_call("birdie_send_message", {"content": short(row)}, json.dumps({"error": "rejected", "thread_id": T1}))
    hooks.on_pre_llm_call(session_id="s", user_message="hi", conversation_history=_turn(
        ("birdie_send_message", {"kind": "decision", "in_reply_to": "msg_0", "content": "Yes"}, {"thread_id": T1}),
        ("birdie_send_message", {"kind": "question", "content": short(row)}, {"error": "rejected", "thread_id": T2})))
    assert events(hooks) == []


@pytest.mark.parametrize(("proof_kind", "closes"), [
    ("artifact", True), ("live_state_verified", True), ("message_delivered", False), ("owner_confirmed", False),
])
def test_a_done_report_can_supply_the_proof_but_only_deliver_closes(tmp_path, proof_kind, closes):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path, proof_kind=proof_kind)
    send(hooks, short(row))
    receive(hooks, message(f"{short(row)} done: ok | proof: https://example.com/pr/1"))
    assert [r["action_id"] for r in desk.dispatch(tmp_path, {"operation": "list"}, config=config)["rows"]] == [row]
    result = desk.dispatch(tmp_path, {"operation": "deliver", "data": {"action_id": row, "proof": {"report": "msg_1"}}}, config=config)
    assert result["ok"] is closes
    if closes:
        assert result["fields"]["confirmation"]["evidence"] == "https://example.com/pr/1"
        assert row not in (tmp_path / "exports/desk/DESK.md").read_text()


@pytest.mark.parametrize("body", ["{id} progress: ok | proof: https://example.com", "{id} done: ok"])
def test_a_report_without_done_and_proof_closes_nothing(tmp_path, body):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(body.replace("{id}", short(row))))
    for wanted in ("msg_1", "msg_other"):
        assert desk.dispatch(tmp_path, {"operation": "deliver", "data": {
            "action_id": row, "proof": {"report": wanted}}}, config=config)["ok"] is False


def test_turning_reports_off_hides_them(tmp_path):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(f"{short(row)} done: ok"))
    listed = desk.dispatch(tmp_path, {"operation": "list"}, config={**config, "reports": "off"})["rows"]
    assert "reports" not in listed[0] and stored(tmp_path)[row]


def test_limits_and_long_text(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_reports, "MAX_ENTRIES", 3)
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    for index in range(5):
        send(hooks, short(row), f"thr_{index}")
    assert list(json.loads(desk_reports._path(tmp_path).read_text())["threads"]) == ["thr_2", "thr_3", "thr_4"]
    for index in range(25):
        receive(hooks, message(f"{short(row)} progress: {index} {'x' * 900}", "thr_4", f"msg_{index}"))
    reports = stored(tmp_path)[row]
    assert len(reports) == 20 and reports[-1]["text"].startswith("24 ") and len(reports[-1]["text"]) == 300


def test_a_damaged_file_is_kept_and_costs_no_other_check(tmp_path):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    path = desk_reports._path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken")
    send(hooks, short(row))
    history = [{"role": "user", "content": "go"}, {"role": "assistant", "content": "I'll check tomorrow."}]
    hooks.on_pre_llm_call(session_id="s", user_message=message(f"{short(row)} done: ok"), conversation_history=history)
    names = [event["event"] for event in events(hooks, "")]
    assert names.count("reports_failed") == 2 and "promise_unrecorded" in names
    assert path.read_text() == "{broken"
    assert desk.dispatch(tmp_path, {"operation": "list"}, config=config)["ok"] is True
