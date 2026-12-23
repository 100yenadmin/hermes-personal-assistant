import json

import pytest

from personal_assistant import desk, desk_reports


ON = {"enabled": True, "reports": "on"}


def call(tmp_path, operation, config=ON, **data):
    return desk.dispatch(tmp_path, {"operation": operation, "data": data}, config=config)


def add(tmp_path, operation="task", **data):
    result = call(tmp_path, operation, **{
        "title": "Fixture", "recipient": "Fixture", "deliverable": "Fixture plan", "trigger": "at",
        "done_when": "Plan arrives", "proof_kind": "message_delivered", "next_at": "2030-01-01", **data})
    assert result["ok"], result
    return result["action_id"]


def ready(tmp_path, config=ON):
    result = call(tmp_path, "list", config, state="ready")
    assert result["ok"], result
    return [row["action_id"] for row in result["rows"]]


def hand_out(tmp_path, *rows):
    path = desk_reports._path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"threads": {"thr_1": {"rows": list(rows), "to": "claude/fixture"}}, "reports": {}}))


def test_only_open_tasks_are_ready_lowest_rung_then_date(tmp_path):
    late, soon, first = add(tmp_path, next_at="2031-01-01"), add(tmp_path), add(tmp_path, rung=0, next_at="2032-01-01")
    for operation in ("owe", "ask", "wait"):
        add(tmp_path, operation)
    call(tmp_path, "park", action_id=add(tmp_path), state="optional", reason="later")
    assert ready(tmp_path) == [first, soon, late]


@pytest.mark.parametrize(("finish", "expected"), [
    (("deliver", {"proof": {"receipt_ref": "msg_1"}}), True),
    (("park", {"state": "dropped", "reason": "no"}), True),
    (("park", {"state": "optional", "reason": "later"}), False),
])
def test_a_row_waits_until_its_blocker_closes(tmp_path, finish, expected):
    blocker = add(tmp_path, "wait")
    row = add(tmp_path, blocked_by=[blocker])
    assert ready(tmp_path) == []
    operation, data = finish
    assert call(tmp_path, operation, action_id=blocker, **data)["ok"]
    assert ready(tmp_path) == ([row] if expected else [])


def test_every_blocker_counts_and_an_empty_list_clears_them(tmp_path):
    one, two = add(tmp_path, "wait"), add(tmp_path, "wait")
    row = add(tmp_path, blocked_by=[one, two])
    call(tmp_path, "deliver", action_id=one, proof={"receipt_ref": "msg_1"})
    assert ready(tmp_path) == []
    assert call(tmp_path, "update", action_id=row, blocked_by=[])["ok"]
    assert ready(tmp_path) == [row]


@pytest.mark.parametrize("bad", [["pa:desk:0000000000000000"], ["self"], ["child"], ["grandchild"], "text", [""], [1], None])
def test_a_wrong_blocker_is_refused_and_changes_nothing(tmp_path, bad):
    row = add(tmp_path)
    child = add(tmp_path, blocked_by=[row])
    ids = {"self": row, "child": child, "grandchild": add(tmp_path, blocked_by=[child])}
    value = [ids.get(item, item) for item in bad] if isinstance(bad, list) else bad
    result = call(tmp_path, "update", action_id=row, blocked_by=value)
    assert result["ok"] is False and result["field"] == "blocked_by"
    assert ready(tmp_path) == [row]


@pytest.mark.parametrize(("mode", "leaves"), [("on", True), ("shadow", True), ("off", False)])
def test_a_handed_out_row_leaves_the_list_when_links_are_kept(tmp_path, mode, leaves):
    row, other = add(tmp_path), add(tmp_path)
    hand_out(tmp_path, row)
    assert set(ready(tmp_path, {**ON, "reports": mode})) == ({other} if leaves else {row, other})


@pytest.mark.parametrize("text", ["{broken", "[]", '{"threads": {"thr_1": 5, "thr_2": {"rows": null}}}'])
def test_a_damaged_link_file_hides_no_work(tmp_path, text):
    row = add(tmp_path)
    hand_out(tmp_path)
    desk_reports._path(tmp_path).write_text(text)
    assert ready(tmp_path) == [row]


def test_ready_is_no_way_to_park_a_row(tmp_path):
    assert call(tmp_path, "park", action_id=add(tmp_path), state="ready", reason="x")["field"] == "state"
