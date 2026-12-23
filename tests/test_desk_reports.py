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
    assert linked["event"] == "report_linked" and linked["rows"] == [row]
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
    ("`{id}` done: ok", ["done"]),
    ("- **{id}** done: ok", ["done"]),
    ("{id}: done \u2014 ok", ["done"]),
    ("{full} done: ok", ["done"]),
    ("{id} done: ok\n{id} done: ok | proof: x", ["done"]),
    ("{id} progress: one\nmiddle\n{id} done: two", ["progress", "done"]),
    ("First\n{id} done: in the middle\nLast", []),
    ("> {id} done: quoted\nLast", []),
    ("{id}\nPlease answer", []),
    ("{id} done:", []),
    ("{id} finished: ok", []),
    ("{id} done-when is unclear", []),
    ("{id} blocked-by list is empty", []),
    ("", []),
])
def test_only_the_first_and_last_lines_count(tmp_path, body, kinds):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(body.replace("{id}", short(row)).replace("{full}", row)))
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


@pytest.mark.parametrize(("body", "names_row"), [("{id}\nAll good.", True), ("All good.", False)])
def test_a_result_without_a_report_line_says_if_it_named_the_row(tmp_path, body, names_row):
    hooks, _ = setup(tmp_path, reports="shadow")
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(body.replace("{id}", short(row))))
    missing, = events(hooks, "report_missing")
    assert missing["names_row"] is names_row


def test_a_message_quoted_inside_another_does_not_report(tmp_path):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    quoted = message(f"{short(row)} done: quoted").replace("<", "&lt;")  # Birdie escapes tags inside a message.
    receive(hooks, message(f"See this:\n{quoted}\nAny idea?"))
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


def test_a_new_request_that_names_no_row_is_logged_once(tmp_path):
    hooks, _ = setup(tmp_path)
    history = _turn(("birdie_send_message", {"kind": "question", "content": "Please"}, {"thread_id": T1}))
    for _ in range(3):
        hooks.on_pre_llm_call(session_id="s", user_message="hi", conversation_history=history)
    assert [event["event"] for event in events(hooks)] == ["handoff_unlinked"]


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


def _page(tmp_path):
    return (tmp_path / "exports/desk/DESK.md").read_text()


@pytest.mark.parametrize("move", ["update", "resend"])
def test_a_done_report_is_answered_when_the_row_moves_on(tmp_path, move):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(f"{short(row)} done: v1 | proof: https://example.com/1"))
    assert "Reported done" in _page(tmp_path)
    if move == "update":
        desk.dispatch(tmp_path, {"operation": "update", "data": {
            "action_id": row, "deliverable": "Version 2", "reason": "v1 was wrong"}}, config=config)
    else:
        send(hooks, f"Not yet, please redo it. {short(row)}")
    assert "reported done" not in _page(tmp_path).lower() and row in _page(tmp_path)
    old = {"operation": "deliver", "data": {"action_id": row, "proof": {"report": "msg_1"}}}
    assert desk.dispatch(tmp_path, old, config=config)["ok"] is False
    receive(hooks, message(f"{short(row)} done: v2 | proof: https://example.com/2", message_id="msg_2"))
    assert "Reported done" in _page(tmp_path)
    assert desk.dispatch(tmp_path, old, config=config)["ok"] is False
    old["data"]["proof"]["report"] = "msg_2"
    closed = desk.dispatch(tmp_path, old, config=config)
    assert closed["fields"]["confirmation"]["reported"]["message_id"] == "msg_2"
    assert closed["fields"]["confirmation"]["reported"]["from"] == "claude"


def test_the_turn_check_does_not_answer_a_report_that_came_after_the_send(tmp_path):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    hooks.on_post_tool_call("birdie_wait_for_reply", {}, message(f"{short(row)} done: ok"))
    hooks.on_pre_llm_call(session_id="s", user_message="hi", conversation_history=_turn(
        ("birdie_send_message", {"kind": "question", "content": short(row)}, {"thread_id": T1})))
    assert "Reported done" in _page(tmp_path)


@pytest.mark.parametrize("tool", ["birdie_wait_for_reply", "birdie_check_inbox"])
def test_answers_read_with_a_tool_count_once(tmp_path, tool):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    answer = message(f"The first run failed.\n{short(row)} done: ok")
    hooks.on_post_tool_call(tool, {}, answer)
    receive(hooks, answer)
    assert len(stored(tmp_path)[row]) == 1 and len(events(hooks, "report_matched")) == 1


@pytest.mark.parametrize("order", [("done", "blocked"), ("blocked", "done")])
def test_a_problem_is_not_hidden_by_a_done_report_in_the_same_delivery(tmp_path, order):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, *(message(f"{short(row)} {kind}: x", message_id=f"msg_{kind}") for kind in order))
    assert "reported blocked" in _page(tmp_path) and "Reported done" not in _page(tmp_path)


@pytest.mark.parametrize("together", [True, False])
@pytest.mark.parametrize("order", [("progress", "done"), ("done", "progress")])
def test_progress_never_hides_an_unanswered_done_report(tmp_path, together, order):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    answers = [message(f"{short(row)} {kind}: x | proof: https://example.com/*.md", message_id=f"msg_{kind}") for kind in order]
    for batch in ([answers] if together else [[answer] for answer in answers]):
        receive(hooks, *batch)
    assert "Reported done" in _page(tmp_path) and len(stored(tmp_path)[row]) == 2
    closed = desk.dispatch(tmp_path, {"operation": "deliver", "data": {
        "action_id": row, "proof": {"report": "msg_done"}}}, config=config)
    assert closed["fields"]["confirmation"]["evidence"] == "https://example.com/*.md"


def test_progress_after_an_answered_done_report_shows(tmp_path):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(f"{short(row)} done: v1"))
    send(hooks, f"Please redo it. {short(row)}")
    receive(hooks, message(f"{short(row)} progress: redoing", message_id="msg_2"))
    assert "reported progress" in _page(tmp_path) and "Reported done" not in _page(tmp_path)


def test_another_rows_report_is_no_proof_and_only_the_newest_shows(tmp_path):
    hooks, config = setup(tmp_path)
    row, other = add_row(tmp_path), add_row(tmp_path)
    send(hooks, f"{short(row)} {short(other)}")
    receive(hooks, message(f"{short(row)} progress: older", message_id="msg_0"))
    receive(hooks, message(f"{short(row)} done: newer | proof: https://example.com/1"))
    assert "newer" in _page(tmp_path) and "older" not in _page(tmp_path)
    assert desk.dispatch(tmp_path, {"operation": "deliver", "data": {
        "action_id": other, "proof": {"report": "msg_1"}}}, config=config)["ok"] is False


def test_a_parked_row_keeps_its_report(tmp_path):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    desk.dispatch(tmp_path, {"operation": "park", "data": {"action_id": row, "state": "optional", "reason": "later"}}, config=config)
    receive(hooks, message(f"{short(row)} done: ok"))
    parked, = desk.dispatch(tmp_path, {"operation": "list", "data": {"state": "parked"}}, config=config)["rows"]
    assert parked["reports"][0]["kind"] == "done"


def test_switching_off_or_to_shadow_while_running(tmp_path):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(f"{short(row)} progress: one"))
    config["reports"] = "shadow"
    receive(hooks, message(f"{short(row)} progress: two", message_id="msg_2"))
    assert "reports" not in desk.dispatch(tmp_path, {"operation": "list"}, config=config)["rows"][0]
    config["reports"] = "off"
    receive(hooks, message(f"{short(row)} progress: three", message_id="msg_3"))
    assert [report["text"] for report in stored(tmp_path)[row]] == ["one"]
    assert len(events(hooks, "report_matched")) == 2


def test_damaged_entries_are_left_out(tmp_path):
    hooks, config = setup(tmp_path)
    row, other = add_row(tmp_path), add_row(tmp_path)
    path = desk_reports._path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"threads": {}, "reports": {row: [None], other: 5}}))
    assert desk.dispatch(tmp_path, {"operation": "deliver", "data": {
        "action_id": row, "proof": {"report": "msg_1"}}}, config=config)["ok"] is False
    desk.render_locked(tmp_path, config)
    assert row in _page(tmp_path) and other in _page(tmp_path)


def test_a_long_proof_is_dropped_not_cut(tmp_path):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(f"{short(row)} done: ok | proof: https://example.com/{'a' * 2000}"))
    assert stored(tmp_path)[row][0]["proof"] is None


def test_a_repeated_done_line_keeps_the_proof():
    line = "desk:01234567 done: ok"
    for body in (f"{line}\n{line} | proof: x", f"{line} | proof: x\n{line}"):
        report, = desk_reports.report_lines(body)
        assert report["proof"] == "x"


def test_a_damaged_entry_does_not_stop_a_row_change(tmp_path):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    receive(hooks, message(f"{short(row)} done: ok"))
    path = desk_reports._path(tmp_path)
    state = json.loads(path.read_text())
    state["reports"][row].insert(0, None)
    path.write_text(json.dumps(state))
    result = desk.dispatch(tmp_path, {"operation": "update", "data": {"action_id": row, "priority": 1}}, config=config)
    assert result["ok"] is True and "render_error" not in result
    assert "Reported done" not in _page(tmp_path)


@pytest.mark.parametrize("hidden", ["off", "shadow"])
@pytest.mark.parametrize("move", ["update", "park"])
def test_a_report_stays_answered_when_the_row_moved_while_reports_were_hidden(tmp_path, hidden, move):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    proof = tmp_path / "plan.md"
    proof.write_text("plan")
    send(hooks, f"Please do this. {short(row)}")
    receive(hooks, message(f"{short(row)} done: finished | proof: {proof}"))
    assert desk_reports.current(stored(tmp_path)[row])
    config["reports"] = hidden
    data = {"deliverable": "Another plan"} if move == "update" else {"state": "optional"}
    result = desk.dispatch(tmp_path, {"operation": move, "data": {"action_id": row, "reason": "Changed", **data}}, config=config)
    assert result["ok"], result
    config["reports"] = "on"
    assert not desk_reports.current(stored(tmp_path)[row])


def test_a_new_hand_off_in_shadow_answers_the_old_report(tmp_path):
    hooks, config = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, f"Please do this. {short(row)}")
    receive(hooks, message(f"{short(row)} done: finished | proof: /x"))
    config["reports"] = "shadow"
    send(hooks, f"Please do it again. {short(row)}", thread=T2)
    assert not desk_reports.current(stored(tmp_path)[row])


def test_a_handed_out_row_keeps_its_newest_thread_however_many_follow(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_reports, "MAX_ENTRIES", 3)
    hooks, _ = setup(tmp_path)
    first, busy = add_row(tmp_path), add_row(tmp_path)
    send(hooks, f"Please do this. {short(first)}", thread="thr_first")
    for number in range(6):
        send(hooks, f"And this. {short(busy)}", thread=f"thr_{number}")
    assert list(desk_reports._load(desk_reports._path(tmp_path))["threads"]) == ["thr_first", "thr_4", "thr_5"]
    assert desk_reports.handed_out(tmp_path) == {first, busy}


def test_a_thread_used_again_counts_as_new_and_keeps_its_new_recipient(tmp_path):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    for thread, to in ((T1, "claude/one"), (T2, "claude/two"), (T1, "claude/three")):
        send(hooks, f"Please do this. {short(row)}", thread=thread, to=to)
    threads = desk_reports._load(desk_reports._path(tmp_path))["threads"]
    assert list(threads) == [T2, T1] and threads[T1]["to"] == "claude/three"
    assert len(events(hooks, "report_linked")) == 2


def test_a_report_that_could_not_be_stored_is_read_again(tmp_path, monkeypatch):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, f"Please do this. {short(row)}")
    working = desk_reports.update
    monkeypatch.setattr(desk_reports, "update", lambda *_: (_ for _ in ()).throw(OSError("full")))
    receive(hooks, message(f"{short(row)} done: finished | proof: /x"))
    assert not stored(tmp_path)
    monkeypatch.setattr(desk_reports, "update", working)
    for _ in range(2):
        receive(hooks, message(f"{short(row)} done: finished | proof: /x"))
    assert len(stored(tmp_path)[row]) == 1


@pytest.mark.parametrize("proof_first", [True, False])
def test_two_spellings_of_one_row_keep_the_proof(tmp_path, proof_first):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, f"Please do this. {short(row)}")
    lines = [f"{row} done: finished | proof: /x", f"{short(row)} done: finished"]
    receive(hooks, message("\nDetails.\n".join(lines if proof_first else lines[::-1])))
    assert [item["proof"] for item in stored(tmp_path)[row]] == ["/x"]


@pytest.mark.parametrize("damage", ["{", "[]", "null", '{"reports": 5}'])
@pytest.mark.parametrize("reports", ["off", "on"])
def test_a_damaged_reports_file_does_not_keep_the_page_old(tmp_path, damage, reports):
    _, config = setup(tmp_path, reports=reports)
    row = add_row(tmp_path)
    desk_reports._path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    desk_reports._path(tmp_path).write_text(damage)
    result = desk.dispatch(tmp_path, {"operation": "update", "data": {"action_id": row, "next_at": "2030-02-02", "reason": "Changed"}}, config=config)
    assert result["ok"] and "render_error" not in result and result["report_error"]
    assert "2030-02-02" in _page(tmp_path)


@pytest.mark.parametrize("damage", [[], None, "x", {"rows": None}, {"rows": 5}, {"rows": [{}]}])
def test_a_damaged_thread_does_not_stop_new_links(tmp_path, damage):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    path = desk_reports._path(tmp_path)
    state = json.loads(path.read_text())
    path.write_text(json.dumps({**state, "threads": {"thr_old": damage, T2: damage, **state["threads"]}}))
    send(hooks, short(row), thread=T2)
    receive(hooks, message(f"{short(row)} done: ok", thread=T2))
    assert stored(tmp_path)[row][-1]["kind"] == "done"


@pytest.mark.parametrize("damage", [[], None, "x"])
def test_a_damaged_thread_does_not_stop_the_other_reports_of_a_delivery(tmp_path, damage):
    hooks, _ = setup(tmp_path)
    row = add_row(tmp_path)
    send(hooks, short(row))
    path = desk_reports._path(tmp_path)
    state = json.loads(path.read_text())
    path.write_text(json.dumps({**state, "threads": {**state["threads"], T2: damage}}))
    receive(hooks, message("hello", thread=T2) + message(f"{short(row)} done: ok | proof: seen"))
    assert stored(tmp_path)[row][-1]["kind"] == "done"
