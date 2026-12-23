import json
from zoneinfo import ZoneInfo

import pytest

from personal_assistant import desk, desk_reports
from personal_assistant.entry import dispatch as pa
from personal_assistant.state import Ledger
from tools.desk_replay import InMemoryDesk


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


@pytest.mark.parametrize("text", ["{broken", "[]", '{"threads": {"thr_1": 5, "thr_2": {"rows": null}}}',
                                  '{"threads": {"thr_1": {"rows": 5}, "thr_2": {"rows": [["x"]]}}}'])
def test_a_damaged_link_file_hides_no_work(tmp_path, text):
    row = add(tmp_path)
    hand_out(tmp_path)
    desk_reports._path(tmp_path).write_text(text)
    assert ready(tmp_path) == [row]


def _stored(tmp_path, row, value):
    """A value saved before the desk owned blocked_by."""
    Ledger(tmp_path).put("action", row, {"blocked_by": value}, action_type="commitment")


@pytest.mark.parametrize(("value", "blocks"), [("one", True), (["one"], True), (5, False), ([5], False), (None, False)])
def test_a_blocker_saved_by_the_older_tool_still_holds_the_row(tmp_path, value, blocks):
    blocker, row = add(tmp_path, "wait"), add(tmp_path)
    _stored(tmp_path, row, [blocker] if value == ["one"] else blocker if value == "one" else value)
    assert ready(tmp_path) == ([] if blocks else [row])


def test_an_old_loop_does_not_hang_and_can_be_repaired(tmp_path):
    one, two = add(tmp_path), add(tmp_path)
    _stored(tmp_path, one, two), _stored(tmp_path, two, one)
    assert ready(tmp_path) == []
    assert call(tmp_path, "task", title="x", recipient="x", deliverable="x", trigger="at", done_when="x",
                proof_kind="artifact", next_at="2030-01-01", blocked_by=[one])["ok"]
    assert call(tmp_path, "update", action_id=one, blocked_by=[])["ok"]
    assert ready(tmp_path) == [one]


def test_the_other_tool_cannot_change_a_desk_rows_blockers(tmp_path):
    blocker, row = add(tmp_path, "wait"), add(tmp_path)
    with pytest.raises(ValueError, match="use pa_desk"):
        pa(tmp_path, {"operation": "action_upsert", "data": {"action_id": row, "fields": {"blocked_by": blocker}}})
    assert ready(tmp_path) == [row]


def test_a_new_row_needs_a_real_blocker_and_old_style_tasks_are_not_listed(tmp_path):
    result = call(tmp_path, "task", title="x", recipient="x", deliverable="x", trigger="at", done_when="x",
                  proof_kind="artifact", next_at="2030-01-01", blocked_by=["pa:desk:0000000000000000"])
    assert result["field"] == "blocked_by"
    Ledger(tmp_path).put("action", "old", {"loop_kind": "task", "title": "x"}, action_type="commitment", status="pending")
    assert ready(tmp_path) == []


def test_dates_sort_by_moment_not_by_text(tmp_path):
    later = add(tmp_path, next_at="2030-01-01T09:00:00-08:00")
    sooner = add(tmp_path, next_at="2030-01-01T10:00:00+09:00")
    assert ready(tmp_path) == [sooner, later]


def test_a_date_without_a_time_is_read_in_the_owners_zone(tmp_path):
    Ledger(tmp_path).put("action", "pa:preferences", {"timezone": "Asia/Tokyo"}, action_type="preference")
    second = add(tmp_path, next_at="2029-12-31T16:00:00+00:00")
    first = add(tmp_path, next_at="2030-01-01")  # Midnight in Tokyo is 15:00 UTC the day before.
    assert ready(tmp_path) == [first, second]


def test_an_old_row_without_a_date_does_not_break_the_list(tmp_path):
    undated, dated = add(tmp_path), add(tmp_path)
    Ledger(tmp_path).put("action", undated, {"chase_at": None}, action_type="commitment")
    assert ready(tmp_path) == [dated, undated]


def test_ready_is_no_way_to_park_a_row(tmp_path):
    assert call(tmp_path, "park", action_id=add(tmp_path), state="ready", reason="x")["field"] == "state"


def test_dates_in_the_repeated_hour_sort_by_the_real_time(tmp_path):
    second = add(tmp_path, next_at="2030-11-03T01:15:00-05:00")
    first = add(tmp_path, next_at="2030-11-03T01:45:00-04:00")
    rows = desk._ready_rows(list(desk._rows(Ledger(tmp_path))), set(), ZoneInfo("America/New_York"))
    assert [row["action_id"] for row in rows] == [first, second]


def test_the_replay_model_lists_open_tasks_as_ready(tmp_path):
    model = InMemoryDesk(tmp_path)
    model.rows = {name: {"action_id": name, "kind": kind, "state": state} for name, kind, state in
                  [("a", "task", "open"), ("b", "wait", "open"), ("c", "task", "closed")]}
    result = model.dispatch({"operation": "list", "data": {"state": "ready"}}, at="2030-01-01T00:00:00Z")
    assert [row["action_id"] for row in result["rows"]] == ["a"]


@pytest.mark.parametrize("zone", ["America/New_York", "Asia/Tokyo"])
def test_a_date_at_the_edge_does_not_break_the_list(tmp_path, zone):
    far, undated = add(tmp_path, next_at="9999-12-31T23:59:59"), add(tmp_path)
    rows = desk._ready_rows(list(desk._rows(Ledger(tmp_path))), set(), ZoneInfo(zone))
    assert [row["action_id"] for row in rows] == [undated, far]
