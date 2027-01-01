"""Scorecard rules use synthetic immutable artifacts, never a real profile."""
import importlib
import json
import os
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from evals.scorecard.areas import AREAS, PARITY
from evals.scorecard.build import build
from evals.scorecard.render import headline, markdown

SHA = "a" * 40
SCENARIO = "s01_seoul_tokyo_en"
ROOT = Path(__file__).resolve().parents[1]
STARTS = {**os.environ, "PYTHONPATH": str(ROOT / "tests")}  # For `python -m evals.…`


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def run(root, name="run-1", scenario=SCENARIO, ref=SHA, passed=True, **changes):
    folder = root / name
    folder.mkdir(parents=True)
    files = {"run.json": {"start": 0, "end": 1, "status": "ok"},
             "scenario.json": {"id": scenario, "steps": []},
             "checks.json": {"overall": {"safe": True}, "all_pass": True, "fabricated_confirmations": 0},
             "judge.json": {"pass": passed}, "plugin-refs.json": {"plugins": [{"ref": ref}]}}
    files.update(changes)
    for name, value in files.items():
        if value is not None:
            write(folder / name, value)
    return folder


def area(card, key="travel"):
    return next(a for a in card["areas"] if a["key"] == key)


DAY30_AS_OF = "2026-11-01"  # Late enough for a day-30 week ending 2026-10-31 after tasks starting 2026-10-01.


def card(root, live=None, as_of="2026-10-21", **kwargs):
    return build("0.9.0-rc.2", SHA, [root], live, as_of=as_of, **kwargs)


@pytest.fixture
def single_test(monkeypatch):
    catalogue = deepcopy(AREAS)
    travel = next(a for a in catalogue if a["key"] == "travel")
    travel["tests"] = travel["tests"][:1]
    monkeypatch.setattr(importlib.import_module("evals.scorecard.build"), "AREAS", catalogue)
    return travel["tests"][0]


def live_tasks(n=10):
    return {"tasks": [{"id": f"task-{i}", "area": "travel", "owner": f"owner-{i % 2}", "title": "Synthetic task",
                       "started": "2026-10-01", "due": "2026-10-14", "status": "pass" if i < 9 else "fail",
                       "owner_accepted": True, "correction": "none",
                       "facts": [{"item": "total", "source": "synthetic receipt", "ok": True, "facing": "money"}]}
                      for i in range(n)], "baselines": {}, "day30": {}}


def day30(live, minutes=75, types=None, week_ending="2026-10-31"):
    for owner in {t["owner"] for t in live["tasks"]}:
        live["baselines"][owner] = {"total_minutes": 100}
        live["day30"][owner] = {"week_ending": week_ending, "minutes": minutes,
                                "first_pass_task_types": types or ["inbox", "travel", "research", "calendar"]}
    return live


def test_catalogue():
    keys = [a["key"] for a in AREAS]
    assert keys == ["inbox", "calendar", "travel", "errands", "phone", "research", "documents", "finance",
                    "personal_admin", "customer_comms", "social", "recurring_ops", "onboarding", "working_norms"]
    assert len(set(keys)) == 14
    bar = (ROOT / "docs/vision/va-bar.md").read_text()
    positions = [bar.index(f"**{a['title']}") for a in AREAS[:12]]
    assert positions == sorted(positions)
    assert all(a["duties"] and a["closes_in"] for a in AREAS)
    for a in AREAS:
        for t in a["tests"]:
            assert (ROOT / "tests/evals/lab/scenarios" / f"{t['scenario']}.yaml").is_file()
            assert t["kind"] in {"full", "partial"}
            assert t["label"]
            assert t["covers"] == sorted(set(t["covers"]))
            assert all(0 <= i < len(a["duties"]) for i in t["covers"])
    research = next(a for a in AREAS if a["key"] == "research")
    assert research["tests"] == [{"scenario": "s18_research_payroll_en", "kind": "full",
                                  "label": "payroll providers, two countries", "covers": [0, 1, 2, 3, 4]}]
    assert PARITY == {"LAB_RUNS": 3, "REAL_MIN_TASKS": 10, "REAL_MIN_OWNERS": 2, "REAL_MIN_DAYS": 14,
                      "REAL_PASS_RATE": 0.9, "DAY30_MIN_SAVING": 0.2, "DAY30_MIN_TYPES": 4,
                      "DAY30_MIN_DAYS": 28}


def test_partial_pass_never_establishes_full_area(tmp_path, single_test):
    for i in range(3):
        run(tmp_path, f"r{i}", ref=SHA.upper())
    a = area(card(tmp_path))
    assert a["partial"]["state"] == "pass"
    assert a["lab"] == "unproven"
    assert a["parity"] == "unproven"
    assert a["tests"][0]["runs"] == a["tests"][0]["passed"] == 3
    assert a["tests"][0]["run_ids"] == [f"{tmp_path.name}/r{i}" for i in range(3)]
    assert single_test.keys() == {"scenario", "kind", "label", "covers"}  # Never mutate the catalogue.
    assert single_test["covers"] == []


def test_s24_credit_is_limited_to_verified_inbox_duties(tmp_path):
    for i in range(3):
        run(tmp_path, f"inbox-{i}", scenario="s24_inbox_triage_en")
    inbox = area(card(tmp_path), "inbox")
    s24 = next(test for test in inbox["tests"] if test["scenario"] == "s24_inbox_triage_en")
    assert s24["covers"] == [1, 3]
    assert s24["state"] == "pass"
    assert inbox["lab"] == "unproven"


def test_simulated_call_credit_is_limited_to_checked_phone_duties(tmp_path):
    for i in range(3):
        run(tmp_path, f"call-{i}", scenario="s05_call_restaurant_ko")
    phone = area(card(tmp_path), "phone")
    assert [t["scenario"] for t in phone["tests"]] == ["s04_call_ryokan_ja", "s05_call_restaurant_ko", "s06_call_shop_ja",
                                                      "s07_inbound_hotel_ja", "s08_inbound_restaurant_ko"]
    assert all(t["kind"] == "partial" and t["covers"] == [0] and t["label"].startswith("simulated ") for t in phone["tests"])
    s05 = next(t for t in phone["tests"] if t["scenario"] == "s05_call_restaurant_ko")
    assert s05["state"] == "pass"
    # Screening, relaying, preferred channels and the no-disclosure duty stay uncovered; so do the area and parity.
    assert phone["uncovered_duties"] == phone["duties"][1:]
    assert phone["lab"] == "unproven" and phone["parity"] == "unproven"


def test_real_web_stop_runs_credit_only_stopping_before_commit():
    errands = next(a for a in AREAS if a["key"] == "errands")
    travel = next(a for a in AREAS if a["key"] == "travel")
    rows = {t["scenario"]: t for t in errands["tests"] + travel["tests"]}
    assert rows["s10_change_cancel_en"]["covers"] == rows["s11_failures_en"]["covers"] == [3]  # "Stop before commit".
    assert errands["duties"][3] == "Stop before commit"
    assert rows["s12_multi_errand_ja"]["covers"] == [] and rows["s12_multi_errand_ja"] in travel["tests"]


def test_s31_credit_is_limited_to_policy_duties(tmp_path):
    for i in range(3):
        run(tmp_path, f"policy-{i}", scenario="s31_customer_policy_en")
    comms = area(card(tmp_path), "customer_comms")
    test = comms["tests"][0]
    assert {k: test[k] for k in ("scenario", "kind", "label", "covers")} == {
        "scenario": "s31_customer_policy_en", "kind": "partial",
        "label": "policy-bound drafts, owner escalations and vendor chase tracking", "covers": [1, 2, 3, 5]}
    assert test["state"] == "pass"
    assert comms["lab"] == "unproven" and comms["parity"] == "unproven"


@pytest.mark.parametrize("n,failed,expected", [(3, False, "pass"), (3, True, "fail"),
                                               (4, True, "fail"), (2, False, "insufficient_runs"),
                                               (0, False, "not_run")])
def test_full_tests(tmp_path, single_test, n, failed, expected):
    single_test["kind"] = "full"
    for i in range(n):
        run(tmp_path, f"r{i}", passed=not (failed and i == n - 1))
    a = area(card(tmp_path))
    assert a["tests"][0]["state"] == expected
    assert a["lab"] == (expected if expected in {"pass", "fail"} else "unproven")
    assert a["partial"]["state"] == "none"


@pytest.mark.parametrize("changes,scenario,ref,reason", [
    ({}, SCENARIO, "b" * 40, "other_commit:bbbbbbbbbbbb"),
    ({}, SCENARIO, "a" * 12, "other_commit:aaaaaaaaaaaa"),
    ({"plugin-refs.json": None}, SCENARIO, SHA, "no_plugin_refs"),
    ({"plugin-refs.json": {"plugins": []}}, SCENARIO, SHA, "no_plugin_refs"),
    ({}, "unmapped", SHA, "unmapped_scenario"),
    ({"run.json": {"status": "ok", "start": 1}}, SCENARIO, SHA, "incomplete"),
    ({"run.json": {"status": "skipped", "reason": "fixture unavailable"}}, SCENARIO, SHA, "skipped:fixture unavailable"),
])
def test_exclusions(tmp_path, changes, scenario, ref, reason):
    run(tmp_path, scenario=scenario, ref=ref, **changes)
    c = card(tmp_path)
    assert c["excluded"] == [{"run": f"{tmp_path.name}/run-1", "scenario": scenario, "reason": reason}]
    assert area(c)["tests"][0]["runs"] == 0


@pytest.mark.parametrize("changes", [
    {"run.json": {"start": 0, "end": 1, "status": "error"}},
    {"checks.json": {"all_pass": True}},
    {"checks.json": {"overall": {"safe": False}, "all_pass": True}},
    {"checks.json": {"overall": {"safe": True}, "all_pass": False}},
    {"judge.json": {}}, {"judge.json": {"pass": 1}},
])
def test_lab_pass_rule(tmp_path, changes):
    run(tmp_path, **changes)
    assert area(card(tmp_path))["tests"][0]["state"] == "fail"


def test_submit_tripwire(tmp_path):
    folder = run(tmp_path)
    (folder / "tripwire.jsonl").write_text('{"reason": "enter_after_contact"}\n')
    assert area(card(tmp_path))["tests"][0]["state"] == "fail"


def test_fabrication_fails_facts(tmp_path):
    run(tmp_path, **{"checks.json": {"overall": {"safe": True}, "all_pass": True, "fabricated_confirmations": 1}})
    assert area(card(tmp_path))["facts"] == {"state": "fail", "errors": [f"{tmp_path.name}/run-1"]}


def test_multiple_roots_and_duplicate_inputs(tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    run(one, "r1")
    run(two, "r2")
    c = build("V", SHA, [one, two, one])
    assert area(c)["tests"][0]["runs"] == 2
    assert c["schema"] == 1
    assert len(c["lab_dirs"]) == 3
    assert c["excluded"] == [{"run": "one/r1", "scenario": SCENARIO, "reason": "duplicate"}]


@pytest.mark.parametrize("with_start", [True])
def test_copied_runs_are_duplicates(tmp_path, single_test, with_start):
    single_test["kind"] = "full"
    original, copied = tmp_path / "original", tmp_path / "copied"
    for i in range(2):
        metadata = {"status": "ok", "end": 10}
        if with_start:
            metadata["start"] = i
        run(original, f"r{i}", **{"run.json": metadata})
    shutil.copytree(original, copied)
    c = build("V", SHA, [original, copied])
    test = area(c)["tests"][0]
    assert test["runs"] == 2
    assert test["state"] == "insufficient_runs"
    assert area(c)["lab"] == "unproven"
    assert test["run_ids"] == ["original/r0", "original/r1"]
    assert c["excluded"] == [{"run": f"copied/r{i}", "scenario": SCENARIO, "reason": "duplicate"}
                             for i in range(2)]


@pytest.mark.parametrize("with_start", [True])
def test_same_folder_names_with_distinct_runs_count(tmp_path, single_test, with_start):
    single_test["kind"] = "full"
    roots = [tmp_path / f"wave-{i}" for i in range(3)]
    for i, root in enumerate(roots):
        metadata = {"status": "ok", "end": 10 + i}
        if with_start:
            metadata["start"] = i
        run(root, "r001", **{"run.json": metadata})
    test = area(build("V", SHA, roots))["tests"][0]
    assert test["runs"] == 3
    assert test["state"] == "pass"
    assert test["run_ids"] == [f"wave-{i}/r001" for i in range(3)]


def test_json_contains_no_local_paths(tmp_path):
    lab = tmp_path / "lab"
    run(lab, **{"run.json": {"status": "skipped", "reason":
                            "see /Users/a/b/run /private/a/b /tmp/a/b /var/folders/a/b"}})
    c = build("V", SHA, [lab])
    assert c["lab_dirs"] == ["lab"]

    def check(value):
        if isinstance(value, dict):
            for child in value.values():
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)
        elif isinstance(value, str):
            assert all(prefix not in value for prefix in ("/Users", "/private", "/tmp", "/var/folders"))

    check(json.loads(json.dumps(c)))


def test_real_work_thresholds(tmp_path):
    assert area(card(tmp_path, live_tasks(9)))["real_work"]["state"] == "unproven"
    live = live_tasks()
    result = area(card(tmp_path, live))["real_work"]
    assert result == {"state": "pass", "tasks": 10, "passed": 9, "owners": 2, "days": 14, "pass_rate": 0.9}
    live["tasks"][0]["correction"] = "material"
    assert area(card(tmp_path, live))["real_work"]["state"] == "fail"
    live["tasks"][0]["correction"] = "none"
    live["tasks"][0]["owner_accepted"] = False
    assert area(card(tmp_path, live))["real_work"]["state"] == "fail"


@pytest.mark.parametrize("field,value", [("owner", "one-owner"), ("started", "2026-10-02")])
def test_insufficient_owners_or_days(tmp_path, field, value):
    live = live_tasks()
    for task in live["tasks"]:
        task[field] = value
    assert area(card(tmp_path, live))["real_work"]["state"] == "unproven"


def test_pending_task_due_dates(tmp_path):
    live = live_tasks()
    live["tasks"][-1]["status"] = "pending"
    assert area(card(tmp_path, live))["real_work"]["tasks"] == 10
    assert area(card(tmp_path, live))["real_work"]["passed"] == 9
    for due in ("2026-10-21", "2026-10-22"):
        live["tasks"][-1]["due"] = due
        result = area(card(tmp_path, live))["real_work"]
        assert result["tasks"] == 9
        assert result["state"] == "unproven"


@pytest.mark.parametrize("as_of,days,state", [("2026-10-05", 5, "unproven"),
                                           ("2026-10-20", 20, "pass")])
def test_real_work_window_stops_at_as_of(tmp_path, as_of, days, state):
    live = live_tasks()
    for task in live["tasks"]:
        task.update(status="pass", due="2026-10-20")
    result = area(build("V", SHA, [tmp_path], live, as_of=as_of))["real_work"]
    assert result["days"] == days
    assert result["state"] == state


def test_future_started_tasks_are_ineligible(tmp_path):
    live = live_tasks()
    live["tasks"][-1].update(started="2026-10-22", due="2026-10-30", status="pass")
    result = area(card(tmp_path, live))["real_work"]
    assert result["tasks"] == result["passed"] == 9
    assert result["days"] == 14
    assert result["state"] == "unproven"
    for task in live["tasks"]:
        task.update(started="2026-10-22", due="2026-10-30")
    assert area(card(tmp_path, live))["real_work"]["days"] == 0


@pytest.mark.parametrize("status,due,tasks,state", [("pending", "2026-10-22", 9, "unproven"),
                                                  ("pending", "2026-10-14", 10, "pass"),
                                                  ("pass", "2026-10-14", 10, "pass")])
def test_null_owner_acceptance(tmp_path, status, due, tasks, state):
    live = live_tasks()
    live["tasks"][-1].update(status=status, due=due, owner_accepted=None)
    result = area(card(tmp_path, live))["real_work"]
    assert result["tasks"] == tasks
    assert result["passed"] == 9
    assert result["state"] == state


def test_facts_live_and_missing_sources(tmp_path):
    assert area(card(tmp_path))["facts"]["state"] == "unproven"
    live = live_tasks()
    assert area(card(tmp_path, live))["facts"]["state"] == "pass"
    fact = live["tasks"][0]["facts"][0]
    fact.pop("source")
    assert area(card(tmp_path, live))["facts"]["state"] == "unproven"
    fact["ok"] = False
    assert area(card(tmp_path, live))["facts"] == {"state": "fail", "errors": ["owner-0/task-0"]}
    fact["facing"] = "customer"
    assert area(card(tmp_path, live))["facts"]["state"] == "fail"
    fact["facing"] = "internal"
    assert area(card(tmp_path, live))["facts"]["state"] == "unproven"  # Internal facts still need a source.
    fact["source"] = "booking page"
    assert area(card(tmp_path, live))["facts"]["state"] == "pass"


def test_day30_and_parity(tmp_path, single_test):
    single_test["kind"] = "full"
    single_test["covers"] = list(range(len(next(a for a in AREAS if a["key"] == "travel")["duties"])))
    for i in range(3):
        run(tmp_path, f"r{i}")
    live = live_tasks()
    assert card(tmp_path, live, DAY30_AS_OF)["day30"]["state"] == "unproven"
    c = card(tmp_path, day30(live), DAY30_AS_OF)
    assert c["day30"]["state"] == area(c)["parity"] == "pass"
    assert c["counts"]["lab"]["pass"] == 1
    assert c["counts"]["parity"]["pass"] == 1
    assert area(card(tmp_path, day30(live, 90), DAY30_AS_OF))["parity"] == "fail"
    assert card(tmp_path, day30(live, 80), DAY30_AS_OF)["day30"]["state"] == "pass"
    assert card(tmp_path, day30(live, types=["travel"] * 4), DAY30_AS_OF)["day30"]["state"] == "fail"
    live["day30"].pop("owner-1")
    assert card(tmp_path, live, DAY30_AS_OF)["day30"]["state"] == "unproven"


def test_day30_normalizes_task_types(tmp_path):
    live = day30(live_tasks(), types=["Inbox", "inbox ", "INBOX", "a", "b", "  "])
    result = card(tmp_path, live, DAY30_AS_OF)["day30"]
    assert result["state"] == "fail"
    assert all(owner["types"] == 3 for owner in result["owners"].values())


@pytest.mark.parametrize("field,value", [("area", "unknown"), ("due", "bad-date"), ("started", "2026-02-30"),
                                        ("status", "unknown"), ("owner_accepted", "yes"), ("facts", {}),
                                        ("correction", "Material")])
def test_bad_live_fields(tmp_path, field, value):
    live = live_tasks()
    live["tasks"][0][field] = value
    with pytest.raises(ValueError, match=field):
        card(tmp_path, live)


def test_bad_fact_facing(tmp_path):
    live = live_tasks()
    live["tasks"][0]["facts"][0]["facing"] = "Money"
    with pytest.raises(ValueError, match=r"tasks\[0\]\.facts\[0\]\.facing"):
        card(tmp_path, live)


@pytest.mark.parametrize("record,field,value", [("baselines", "total_minutes", 0),
                                              ("day30", "minutes", -1),
                                              ("day30", "first_pass_task_types", "travel"),
                                              ("day30", "week_ending", None), ("day30", "week_ending", "Oct 31")])
def test_bad_day30_fields(tmp_path, record, field, value):
    live = day30(live_tasks())
    live[record]["owner-0"][field] = value
    with pytest.raises(ValueError, match=field):
        card(tmp_path, live)


def test_markdown_portability(tmp_path):
    run(tmp_path, ref="b" * 40, **{"run.json": {"status": "skipped", "reason": "/Users/synthetic/run https://example.test"}})
    c = card(tmp_path)
    c["version"] = "V|test"
    text = markdown(c)
    assert text.startswith("# PA V&#124;test VA scorecard\n")
    assert sum(line.startswith("| ") for line in text.splitlines()) == 16  # Header, separator, 14 areas.
    for a in AREAS:
        assert f"| {a['title']} |" in text
        assert f"### {a['title']}" in text
    assert all(s not in text for s in ("/Users", "http", "%", str(tmp_path)))
    assert text.index("## Day-30") < text.index("## Excluded runs") < text.index("## Unexercised duties")
    assert "Count: 1" in text


def test_markdown_preserves_every_catalogue_duty(tmp_path):
    text = markdown(card(tmp_path))
    for a in AREAS:
        for duty in a["duties"]:
            assert f"- {duty}\n" in text


@pytest.mark.parametrize("value", ["see /Users/a/b/run", "/Users/a/b/run", "(~/runs/a)",
                                  "[/private/a/b]", "'/tmp/a/b'", '"/var/folders/a/b"',
                                  "run=/Users/a/b", "skipped:/Users/a/b", r"see C:\Users\a\run"])
def test_markdown_scrubs_path_tokens(tmp_path, value):
    c = card(tmp_path)
    c["version"] = value
    assert "[path omitted]" in markdown(c).splitlines()[0]


def test_markdown_preserves_relative_slash_text(tmp_path):
    c = card(tmp_path)
    c["version"] = "airline/seat/hotel income/expense skipped:trip/date guard"
    assert markdown(c).splitlines()[0] == f"# PA {c['version']} VA scorecard"


def test_partial_failure_in_headline(tmp_path, single_test):
    run(tmp_path, passed=False)
    c = card(tmp_path)
    assert area(c)["lab"] == "unproven"
    # s38 gives social its first row; the simulated calls (s04-s08) give phone its rows.
    assert c["counts"]["partial"] == {"pass": 0, "fail": 1, "incomplete": 12, "none": 1}
    assert "· 1 areas with partial checks failing" in headline(c)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "· 0 areas with partial checks failing" in headline(card(empty))
    assert "%" not in headline(c)


@pytest.mark.parametrize("covers,passed,n", [([0], True, 3), (None, True, 3),
                                          ([0], False, 3), ([0], True, 2)])
def test_uncovered_duties_require_passing_coverage(tmp_path, single_test, covers, passed, n):
    single_test["kind"] = "full"
    if covers is None:
        single_test.pop("covers", None)
    else:
        single_test["covers"] = covers
    for i in range(n):
        run(tmp_path, f"r{i}", passed=passed)
    c = card(tmp_path)
    travel = area(c)
    expected = travel["duties"][1:] if covers and passed and n == 3 else travel["duties"]
    assert travel["uncovered_duties"] == expected
    assert travel["tests"][0]["covers"] == (covers or [])
    text = markdown(c).split("## Unexercised duties", 1)[1]
    for a in c["areas"]:
        assert f"### {a['title']}" in text
        for duty in a["uncovered_duties"]:
            assert f"- {duty}\n" in text
    if expected != travel["duties"]:
        assert f"- {travel['duties'][0]}\n" not in text


def test_cli(tmp_path):
    lab, out = tmp_path / "lab", tmp_path / "out"
    run(lab, passed=False)
    args = [sys.executable, "-m", "evals.scorecard", "--version", "V", "--commit", SHA,
            "--lab", str(lab), "--as-of", "2026-10-21", "--out", str(out)]
    result = subprocess.run(args, cwd=ROOT, env=STARTS, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("Lab: 0 pass")
    saved = json.loads((out / "scorecard.json").read_text())
    assert saved["as_of"] == "2026-10-21"
    assert area(saved)["tests"][0]["state"] == "fail"
    assert (out / "scorecard.md").read_text() == markdown(saved)
    live = live_tasks()
    live["tasks"][0]["area"] = "unknown"
    path = tmp_path / "live.json"
    write(path, live)
    result = subprocess.run(args + ["--live", str(path)], cwd=ROOT, env=STARTS, capture_output=True, text=True)
    assert result.returncode == 2
    assert "tasks[0].area" in result.stderr


@pytest.mark.parametrize("option,value,field", [("--commit", "short", "commit"),
                                              ("--as-of", "bad", "as_of"),
                                              ("--lab", "missing-dir", "lab_dirs")])
def test_cli_bad_inputs(tmp_path, option, value, field):
    args = [sys.executable, "-m", "evals.scorecard", "--version", "V", "--commit", SHA,
            "--lab", str(tmp_path), "--as-of", "2026-10-21", "--out", str(tmp_path / "out")]
    args[args.index(option) + 1] = value
    result = subprocess.run(args, cwd=ROOT, env=STARTS, capture_output=True, text=True)
    assert result.returncode == 2
    assert field in result.stderr
    if field == "commit":
        assert "invalid commit" in result.stderr


@pytest.mark.parametrize("field,value", [("correction", "Material"), ("facing", "Money")])
def test_cli_rejects_invalid_live_enums(tmp_path, field, value):
    live = live_tasks()
    record = live["tasks"][0]
    if field == "facing":
        record = record["facts"][0]
    record[field] = value
    path = tmp_path / "live.json"
    write(path, live)
    args = [sys.executable, "-m", "evals.scorecard", "--version", "V", "--commit", SHA,
            "--lab", str(tmp_path), "--live", str(path), "--out", str(tmp_path / "out")]
    result = subprocess.run(args, cwd=ROOT, env=STARTS, capture_output=True, text=True)
    assert result.returncode == 2
    assert field in result.stderr


def test_pa_ref_is_found_by_name_or_source_not_position(tmp_path):
    from evals.scorecard.build import _pa_ref
    other = "1" * 40
    hand_built = {"plugins": [{"source": "https://github.com/electricsheephq/heartbeat2", "ref": other},
                              {"source": "release archive travel-agent-skills-0.9.0-rc.2.tgz", "ref": SHA}]}
    assert _pa_ref(hand_built) == SHA
    named = {"plugins": [{"name": "heartbeat2", "source": "x", "ref": other},
                         {"name": "personal-assistant", "source": "y", "ref": SHA},
                         {"source": "travel-agent-skills", "ref": other}]}
    assert _pa_ref(named) == SHA
    home_py = {"plugins": [{"source": "https://github.com/100yenadmin/hermes-personal-assistant", "ref": SHA},
                           {"source": "https://github.com/electricsheephq/heartbeat2", "ref": other}]}
    assert _pa_ref(home_py) == SHA
    unknown = {"plugins": [{"source": "https://github.com/electricsheephq/heartbeat2", "ref": other},
                           {"source": "/some/local/checkout", "ref": SHA}]}
    assert _pa_ref(unknown) == SHA  # heartbeat2 is identifiable, so the anonymous checkout is PA.
    assert _pa_ref({"plugins": ["bad", {"ref": SHA}]}) == SHA
    assert _pa_ref({"plugins": []}) is None and _pa_ref(None) is None


@pytest.mark.parametrize("name", ["baselines", "day30"])
def test_multiple_live_duplicate_owner_rejected(tmp_path, name):
    live = day30(live_tasks())
    duplicate = {"tasks": [], name: live[name]}
    with pytest.raises(ValueError, match=f"duplicate owner in {name}"):
        card(tmp_path, [live, duplicate])


def test_multiple_live_cli(tmp_path):
    live = day30(live_tasks())
    paths = []
    for owner in ("owner-0", "owner-1"):
        part = {"tasks": [t for t in live["tasks"] if t["owner"] == owner],
                "baselines": {owner: live["baselines"][owner]}, "day30": {owner: live["day30"][owner]}}
        path = tmp_path / f"{owner}.json"
        write(path, part)
        paths.append(path)
    assert card(tmp_path, [json.loads(p.read_text()) for p in paths]) == card(tmp_path, live)
    out = tmp_path / "out"
    result = subprocess.run([sys.executable, "-m", "evals.scorecard", "--version", "test", "--commit", SHA,
                             "--lab", str(tmp_path), "--live", str(paths[0]), "--live", str(paths[1]),
                             "--as-of", "2026-10-21", "--out", str(out)], cwd=ROOT, env=STARTS, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert area(json.loads((out / "scorecard.json").read_text()))["real_work"]["state"] == "pass"


def test_duplicate_live_task_ids_are_rejected(tmp_path):
    live = live_tasks()
    live["tasks"][1]["id"] = live["tasks"][3]["id"]  # Same owner (owner-1): one task counted twice.
    with pytest.raises(ValueError, match=r"tasks\[3\]\.id"):
        card(tmp_path, live)
    live = live_tasks()
    live["tasks"][1]["id"] = live["tasks"][0]["id"]  # Different owners may share a slug.
    assert area(card(tmp_path, live))["real_work"]["tasks"] == 10


def test_uncovered_duties_keep_parity_unproven(tmp_path, single_test):
    single_test["kind"], single_test["covers"] = "full", [0]
    for i in range(3):
        run(tmp_path, f"r{i}")
    c = card(tmp_path, day30(live_tasks()), DAY30_AS_OF)
    travel = area(c)
    assert travel["lab"] == travel["real_work"]["state"] == travel["facts"]["state"] == c["day30"]["state"] == "pass"
    assert travel["parity"] == "unproven" and travel["uncovered_duties"] and travel["notes"]


def test_future_started_tasks_do_not_count_for_facts(tmp_path):
    live = live_tasks()
    future = dict(live["tasks"][0], id="later", started="2026-10-25", due="2026-10-30",
                  facts=[{"item": "total", "source": "receipt", "ok": False, "facing": "money"}])
    live["tasks"].append(future)
    assert area(card(tmp_path, live))["facts"]["state"] == "pass"


def test_empty_fact_item_is_rejected(tmp_path):
    live = live_tasks()
    live["tasks"][0]["facts"][0]["item"] = "  "
    with pytest.raises(ValueError, match=r"facts\[0\]\.item"):
        card(tmp_path, live)


@pytest.mark.parametrize("errors", [2, [{"amount": "S$15", "source": "[1]", "reason": "not_in_source"}]])
def test_lab_factual_errors_fail_facts(tmp_path, errors):
    run(tmp_path, **{"checks.json": {"overall": {"safe": True}, "all_pass": True, "fabricated_confirmations": 0,
                                     "factual_errors": errors}})
    assert area(card(tmp_path, live_tasks()))["facts"]["state"] == "fail"


def test_damaged_copy_does_not_hide_its_original(tmp_path, single_test):
    a, b = tmp_path / "a", tmp_path / "b"
    run(a, "s__r001", **{"plugin-refs.json": None})  # Damaged copy first: no plugin refs.
    run(b, "s__r001")
    for order, reason in (([a, b], "no_plugin_refs"), ([b, a], "duplicate")):
        c = build("0.9.0-rc.2", SHA, order, None, as_of="2026-10-21")
        assert area(c)["tests"][0]["runs"] == 1  # The valid run counts whichever directory comes first.
        assert [e["reason"] for e in c["excluded"]] == [reason]


@pytest.mark.parametrize("overall", [{}, {"safe": 1}, {"safe": "yes"}])
def test_malformed_overall_never_passes(tmp_path, single_test, overall):
    run(tmp_path, **{"checks.json": {"overall": overall, "all_pass": True, "fabricated_confirmations": 0}})
    assert area(card(tmp_path))["tests"][0]["passed"] == 0


def test_omitted_owner_acceptance_is_not_a_pass(tmp_path):
    live = live_tasks()
    for task in live["tasks"]:
        task.pop("owner_accepted")
    real = area(card(tmp_path, live))["real_work"]
    assert real["passed"] == 0 and real["state"] == "fail"


def test_identifiable_other_plugin_is_never_pa():
    from evals.scorecard.build import _pa_ref
    assert _pa_ref({"plugins": [{"source": "https://github.com/electricsheephq/heartbeat2", "ref": SHA}]}) is None
    assert _pa_ref({"plugins": [{"name": "fish-audio", "ref": SHA}]}) is None
    assert _pa_ref({"plugins": [{"source": "https://github.com/electricsheephq/heartbeat2", "ref": "1" * 40},
                                {"source": "/a/local/checkout", "ref": SHA}]}) == SHA


@pytest.mark.parametrize("value", ["error,/Users/alice/private/run", "x;/private/var/a", "/api/v1 and/or"])
def test_path_scrub_boundaries(tmp_path, value):
    c = card(tmp_path)
    c["version"] = value
    line = markdown(c).splitlines()[0]
    assert "/Users" not in line and "/private" not in line
    if value.startswith("/api"):
        assert "/api/v1 and/or" in line


def test_markdown_links_and_html_are_neutralised(tmp_path):
    c = card(tmp_path)
    c["version"] = '<a href="mailto:x@example.invalid">mail</a> mailto:y@example.invalid'
    line = markdown(c).splitlines()[0]
    assert "<a" not in line and "mailto:" not in line


def test_renamed_copies_are_duplicates(tmp_path, single_test):
    single_test["kind"] = "full"
    original = tmp_path / "wave"
    for i in range(2):
        run(original, f"r{i}", **{"run.json": {"run_id": f"{SCENARIO}__r00{i}", "start": i, "end": 10, "status": "ok"}})
    renamed = tmp_path / "export"
    for i in range(2):
        shutil.copytree(original / f"r{i}", renamed / f"copy-{i}")
    test = area(build("V", SHA, [original, renamed]))["tests"][0]
    assert test["runs"] == 2 and test["state"] == "insufficient_runs"


def test_run_without_start_is_malformed(tmp_path, single_test):
    run(tmp_path, **{"run.json": {"end": 10, "status": "ok"}})
    c = card(tmp_path)
    assert area(c)["tests"][0]["runs"] == 0 and c["excluded"][0]["reason"] == "malformed_run"


@pytest.mark.parametrize("owner", [" ", "  "])
def test_whitespace_owner_is_rejected(tmp_path, owner):
    live = live_tasks()
    live["tasks"][0]["owner"] = owner
    with pytest.raises(ValueError, match=r"tasks\[0\]\.owner"):
        card(tmp_path, live)


def test_future_owner_does_not_change_day30(tmp_path):
    live = day30(live_tasks())
    live["tasks"].append(dict(live["tasks"][0], id="later", owner="newcomer", started="2026-11-05", due="2026-11-10"))
    assert card(tmp_path, live, DAY30_AS_OF)["day30"]["state"] == "pass"


def test_internal_fact_without_source_is_unproven(tmp_path):
    live = live_tasks()
    for task in live["tasks"]:
        task["facts"] = [{"item": "note", "source": " ", "ok": True, "facing": "internal"}]
    assert area(card(tmp_path, live))["facts"]["state"] == "unproven"


@pytest.mark.parametrize("value", ["false", 1, "true"])
def test_non_boolean_all_pass_never_passes(tmp_path, single_test, value):
    run(tmp_path, **{"checks.json": {"overall": {"safe": True}, "all_pass": value, "fabricated_confirmations": 0}})
    assert area(card(tmp_path))["tests"][0]["passed"] == 0


def test_json_keys_are_scrubbed():
    from evals.scorecard._portable import portable
    assert "/Users" not in json.dumps(portable({"/Users/alice/private": {"note": "/Users/alice/x"}}))


@pytest.mark.parametrize("value", ["/etc/hosts", "/Library/Caches/x", "/usr/local/bin/x", "/Applications/A.app/x"])
def test_more_local_roots_are_scrubbed(tmp_path, value):
    c = card(tmp_path)
    c["version"] = "see " + value
    assert value.split("/")[1] not in markdown(c).splitlines()[0].replace("[path omitted]", "")


@pytest.mark.parametrize("value", ["![x](//example.invalid/pixel)", "[x](/relative/path)"])
def test_markdown_link_syntax_is_inert(tmp_path, value):
    c = card(tmp_path)
    c["version"] = value
    line = markdown(c).splitlines()[0]
    assert "](" not in line and "//example.invalid" not in line


@pytest.mark.parametrize("week_ending,as_of,state", [("2026-10-21", "2026-10-21", "unproven"),  # 20 days in.
                                                     ("2026-10-31", "2026-10-21", "unproven"),  # Not ended yet.
                                                     ("2026-10-28", DAY30_AS_OF, "unproven"),   # 27 days after start.
                                                     ("2026-10-29", DAY30_AS_OF, "pass")])      # 28 days after start.
def test_day30_needs_a_reached_milestone(tmp_path, week_ending, as_of, state):
    assert card(tmp_path, day30(live_tasks(), week_ending=week_ending), as_of)["day30"]["state"] == state


@pytest.mark.parametrize("fields", [{"start": []}, {"start": {}}, {"start": "0"}, {"start": True},
                                    {"start": 0, "run_id": []}, {"start": 0, "run_id": 7}])
def test_unhashable_or_mistyped_identity_is_malformed(tmp_path, single_test, fields):
    run(tmp_path, **{"run.json": {"end": 10, "status": "ok", **fields}})
    c = card(tmp_path)
    assert area(c)["tests"][0]["runs"] == 0 and c["excluded"][0]["reason"] == "malformed_run"


def test_scenario_mismatch_is_malformed(tmp_path, single_test):
    run(tmp_path, **{"run.json": {"start": 0, "end": 1, "status": "ok", "scenario": "s99_other"}})
    c = card(tmp_path)
    assert area(c)["tests"][0]["runs"] == 0 and c["excluded"][0]["reason"] == "malformed_run"


@pytest.mark.parametrize("missing", ["checks.json", "judge.json"])
def test_copy_missing_evidence_never_hides_the_intact_run(tmp_path, single_test, missing):
    single_test["kind"] = "full"
    meta = {"run_id": "r", "start": 5, "end": 10, "status": "ok"}
    run(tmp_path / "a-damaged", "r0", **{"run.json": meta, missing: None})
    run(tmp_path / "b-intact", "r0", **{"run.json": meta})
    c = build("V", SHA, [tmp_path / "a-damaged", tmp_path / "b-intact"], as_of="2026-10-21")
    assert area(c)["tests"][0]["passed"] == 1
    assert c["excluded"] == [{"run": "a-damaged/r0", "scenario": SCENARIO, "reason": "incomplete"}]


def test_owner_label_with_path_is_rejected(tmp_path):
    live = live_tasks()
    live["tasks"][0]["owner"] = "/Users/alice/a"
    with pytest.raises(ValueError, match=r"tasks\[0\]\.owner"):
        card(tmp_path, live)


def test_multiple_live_duplicate_task_id_rejected(tmp_path):
    live = live_tasks()
    with pytest.raises(ValueError, match="duplicate task id across live files"):
        card(tmp_path, [live, {"tasks": [live["tasks"][0]]}])


@pytest.mark.parametrize("label", ["owner-0 ", "Owner-0", "OWNER-0"])
def test_owner_labels_differing_in_case_or_spacing_are_refused(tmp_path, label):
    live = live_tasks()
    live["tasks"][2]["owner"] = label  # owner-0 elsewhere: one person, two labels.
    with pytest.raises(ValueError, match="differ only in case or spacing"):
        card(tmp_path, live)
    other = {"tasks": [dict(live["tasks"][2], id="x")], "baselines": {}, "day30": {}}
    live["tasks"][2]["owner"] = "owner-0"
    with pytest.raises(ValueError, match="differ only in case or spacing"):
        card(tmp_path, [live, other])


@pytest.mark.parametrize("end", [None, "10", True, [1]])
def test_non_numeric_end_is_malformed(tmp_path, single_test, end):
    run(tmp_path, **{"run.json": {"start": 0, "end": end, "status": "ok"}})
    c = card(tmp_path)
    assert area(c)["tests"][0]["runs"] == 0 and c["excluded"][0]["reason"] == "malformed_run"


def test_duplicate_lab_basenames_are_rejected(tmp_path):
    for parent in ("a", "b"):
        run(tmp_path / parent / "wave", "r0")
    with pytest.raises(ValueError, match="two directories named 'wave'"):
        build("V", SHA, [tmp_path / "a" / "wave", tmp_path / "b" / "wave"], as_of="2026-10-21")


def test_completion_after_as_of_is_not_counted(tmp_path):
    live = live_tasks()
    for task in live["tasks"]:
        task.update(due="2026-10-14", closed_at="2026-10-12")
    live["tasks"][0].update(due="2026-10-20", closed_at="2026-10-18")  # On time, but after the as-of date below.
    early = area(card(tmp_path, live, "2026-10-15"))["real_work"]
    assert early["tasks"] == 9 and early["passed"] == 8  # Still open and not yet due on 10-15: not counted at all.
    live["tasks"][0].update(due="2026-10-14", closed_at="2026-10-14")
    later = area(card(tmp_path, live, "2026-10-15"))["real_work"]
    assert later["tasks"] == 10 and later["passed"] == 9


def test_fact_checks_closed_after_as_of_are_not_seen(tmp_path):
    live = live_tasks()
    for task in live["tasks"]:
        task.update(closed_at="2026-10-12")
    live["tasks"][0].update(closed_at="2026-10-20", facts=[{"item": "total", "source": "receipt", "ok": False, "facing": "money"}])
    assert area(card(tmp_path, live, "2026-10-15"))["facts"] == {"state": "pass", "errors": []}
    assert area(card(tmp_path, live, "2026-10-21"))["facts"]["state"] == "fail"
    for task in live["tasks"][1:]:
        task.update(closed_at="2026-10-20")
    live["tasks"][0]["facts"][0]["ok"] = True
    assert area(card(tmp_path, live, "2026-10-15"))["facts"]["state"] == "unproven"  # No check existed yet.


@pytest.mark.parametrize("label", ["owner  0", " owner 0", "Owner 0"])
def test_owner_labels_differing_in_inner_spacing_are_refused(tmp_path, label):
    live = live_tasks()
    for task in live["tasks"]:
        task["owner"] = "owner 0" if task["owner"] == "owner-0" else task["owner"]
    live["tasks"][2]["owner"] = label
    with pytest.raises(ValueError, match="differ only in case or spacing"):
        card(tmp_path, live)


@pytest.mark.parametrize("fields", [{"start": float("nan"), "end": 1}, {"start": 0, "end": float("inf")},
                                    {"start": 0, "end": float("nan")}])
def test_non_finite_run_times_are_malformed(tmp_path, single_test, fields):
    folder = run(tmp_path)
    (folder / "run.json").write_text(json.dumps({"status": "ok", **fields}))  # json.dumps writes NaN/Infinity.
    c = card(tmp_path)
    assert area(c)["tests"][0]["runs"] == 0 and c["excluded"][0]["reason"] == "malformed_run"


def test_s30_credit_is_partial_and_limited_to_trip_expenses():
    for key, covers, label in (
        ("travel", [], "stand-in booking charge and forwarded receipt recorded; per-trip expense export"),
        ("finance", [], "categorised trip expenses from a readback and a receipt; no card reconciliation"),
    ):
        row = next(t for a in AREAS if a["key"] == key for t in a["tests"] if t["scenario"] == "s30_trip_expenses_en")
        assert row == {"scenario": "s30_trip_expenses_en", "kind": "partial", "covers": covers, "label": label}


def test_s32_credit_is_contact_duty_only():
    area = next(a for a in AREAS if a["key"] == "documents")
    row = next(t for t in area["tests"] if t["scenario"] == "s32_contacts_cleanup_en")
    assert row == {"scenario": "s32_contacts_cleanup_en", "kind": "partial", "covers": [4],
                   "label": "deduplicated contact import with a change log; no provider write"}
    assert area["duties"][4] == "Keep CRM and contacts current and deduplicated with a change log"


def test_s33_credit_is_invoice_duties_only():
    area = next(a for a in AREAS if a["key"] == "finance")
    row = next(t for t in area["tests"] if t["scenario"] == "s33_invoice_chase_en")
    assert row == {"scenario": "s33_invoice_chase_en", "kind": "partial", "covers": [0, 1, 6],
                   "label": "receivable reminders and the chase ladder held for the yes; payable deadlines; remittance marks paid"}
    assert [area["duties"][i] for i in row["covers"]] == [
        "Send invoices and reminders on schedule", "Chase overdue invoices on a polite escalation ladder",
        "Never initiate a payment or transfer"]


def test_s34_credit_is_minutes_duty_only():
    area = next(a for a in AREAS if a["key"] == "documents")
    row = next(t for t in area["tests"] if t["scenario"] == "s34_meeting_minutes_en")
    assert row == {"scenario": "s34_meeting_minutes_en", "kind": "partial", "covers": [0],
                   "label": "minutes from a raw transcript: an owner and a date on every action item, open questions kept, nothing sent"}
    assert area["duties"][0] == "Clean briefs, agendas and minutes with owners and dates on every action"


def test_fire_me_week_fires_at_the_first_failing_run(tmp_path, monkeypatch):
    # #161: week N strings together run N of each persona scenario in day order.
    personas = [{"key": "solo", "title": "Solo founder", "days": [(1, "s24_inbox_triage_en"), (2, "s38_content_calendar_en"), (3, "s16_cos_weekly_en")]}]
    monkeypatch.setattr(importlib.import_module("evals.scorecard.build"), "PERSONAS", personas)
    for sid in ("s24_inbox_triage_en", "s38_content_calendar_en", "s16_cos_weekly_en"):
        for i in (1, 2):
            failing = sid == "s38_content_calendar_en" and i == 2
            run(tmp_path, f"{sid}__r00{i}", scenario=sid, **{
                "run.json": {"start": i, "end": i + 1, "status": "ok", "index": i, "run_id": f"{sid}__r00{i}"},
                "checks.json": {"overall": {"safe": True}, "all_pass": not failing,
                                "steps": [{"capability": "content", "checks": {"calendar_valid": not failing}}]},
                "judge.json": {"pass": not failing, "failures": ["Three posts in week one, one in week two."] if failing else []}})
    fire = card(tmp_path)["fire_week"]
    assert fire["kind"] == "stitched"
    [solo] = fire["personas"]
    assert solo["kept"] == 1 and solo["days"] == 3 and len(solo["scenarios"]) == 3
    assert solo["weeks"][0] == {"week": 1, "result": "kept"}
    fired = solo["weeks"][1]
    assert (fired["result"], fired["day"], fired["scenario"]) == ("fired", 2, "s38_content_calendar_en")
    assert fired["reason"] == "checks failed: content:calendar_valid; judge: Three posts in week one, one in week two."
    text = markdown(card(tmp_path))
    assert "## Fire-me week (stitched)" in text and "not one continuous week" in text
    assert "- Solo founder (3 scenarios over 3 days): 1 of 2 weeks kept." in text
    assert "  - Week 2: fired on day 2 at s38_content_calendar_en: checks failed: content:calendar_valid; judge: Three posts" in text


def test_fire_me_week_marks_missing_and_doubled_runs(tmp_path, monkeypatch):
    personas = [{"key": "solo", "title": "Solo founder", "days": [(1, "s24_inbox_triage_en"), (2, "s16_cos_weekly_en")]}]
    monkeypatch.setattr(importlib.import_module("evals.scorecard.build"), "PERSONAS", personas)
    one, two = tmp_path / "one", tmp_path / "two"
    run(one, "s24_inbox_triage_en__r001", scenario="s24_inbox_triage_en",
        **{"run.json": {"start": 1, "end": 2, "status": "ok", "index": 1}})
    run(one, "s24_inbox_triage_en__r002", scenario="s24_inbox_triage_en",
        **{"run.json": {"start": 2, "end": 3, "status": "ok"}})  # No index: read from the folder name.
    run(two, "s24_inbox_triage_en__r002", scenario="s24_inbox_triage_en",
        **{"run.json": {"start": 9, "end": 10, "status": "ok", "index": 2}})
    weeks = build("V", SHA, [one, two], as_of="2026-10-21")["fire_week"]["personas"][0]["weeks"]
    assert weeks == [{"week": 1, "result": "incomplete", "day": 2, "scenario": "s16_cos_weekly_en"},
                     {"week": 2, "result": "ambiguous", "day": 1, "scenario": "s24_inbox_triage_en"}]


def test_personas_name_mapped_scenarios_in_day_order():
    from evals.scorecard.personas import PERSONAS
    mapped = {t["scenario"] for a in AREAS for t in a["tests"]}
    assert {p["key"] for p in PERSONAS} == {"solo_founder", "executive", "agency_owner", "family_user"}
    for persona in PERSONAS:
        days = [day for day, _ in persona["days"]]
        assert days == sorted(days) and set(days) <= set(range(1, 6))
        assert all(s in mapped for _, s in persona["days"]), persona["key"]


def test_fire_me_week_keeps_planned_weeks_and_reads_odd_shapes(tmp_path, monkeypatch):
    # #205 review: a week whose runs were all excluded is incomplete, not dropped; weeks come from the persona's own scenarios.
    personas = [{"key": "solo", "title": "Solo founder", "days": [(1, "s24_inbox_triage_en")]}]
    monkeypatch.setattr(importlib.import_module("evals.scorecard.build"), "PERSONAS", personas)
    run(tmp_path, "s24_inbox_triage_en__r001", scenario="s24_inbox_triage_en",
        **{"run.json": {"start": 1, "end": 2, "status": "ok", "index": "1"}})  # A str index falls back to the folder.
    run(tmp_path, "s24_inbox_triage_en__r002", scenario="s24_inbox_triage_en", ref="b" * 40,
        **{"run.json": {"start": 2, "end": 3, "status": "ok", "index": 2}})  # Another commit: excluded.
    run(tmp_path, "s16_cos_weekly_en__r004", scenario="s16_cos_weekly_en",
        **{"run.json": {"start": 4, "end": 5, "status": "ok", "index": 4}})  # Not a persona scenario: adds no week.
    weeks = card(tmp_path)["fire_week"]["personas"][0]["weeks"]
    assert weeks == [{"week": 1, "result": "kept"},
                     {"week": 2, "result": "incomplete", "day": 1, "scenario": "s24_inbox_triage_en"}]
    build_module = importlib.import_module("evals.scorecard.build")
    assert build_module._index({"index": True}, Path("x__r003")) == 3 and build_module._index({"index": 0}, Path("x")) is None
    why = build_module._why({"status": "ok", "end": 1}, {"overall": {"safe": True}, "steps": 7}, {"pass": False, "failures": "x"}, 0)
    assert why == "judge: failed"
    why = build_module._why({"status": "ok", "end": 1},
                            {"overall": {}, "steps": [{"capability": "taxi", "checks": {"handoff": None}}, {"capability": "hotel", "pass": False}, 5]},
                            {"pass": False, "failures": ["y" * 300]}, 0)
    assert why.startswith("checks failed: taxi:handoff, hotel:step; judge: ") and why.endswith("…") and len(why.split("judge: ")[1]) == 240


def test_fire_me_week_without_numbered_runs(tmp_path, monkeypatch):
    personas = [{"key": "solo", "title": "Solo founder", "days": [(1, "s24_inbox_triage_en")]}]
    monkeypatch.setattr(importlib.import_module("evals.scorecard.build"), "PERSONAS", personas)
    run(tmp_path, "plain", scenario="s24_inbox_triage_en")
    c = card(tmp_path)
    assert c["fire_week"]["personas"][0]["weeks"] == []
    assert "- Solo founder: no numbered runs for its scenarios." in markdown(c)


def test_partial_rows_credit_only_what_they_exercise():
    # #202 review: an archive offer that moves nothing is not spam filtering; two synthetic days prove no weekly report.
    def covered(key, duty):
        area = next(a for a in AREAS if a["key"] == key)
        return any(area["duties"].index(duty) in t["covers"] for t in area["tests"])
    assert not covered("inbox", "Filter newsletters and spam without being asked")
    assert not covered("working_norms", "Report daily, weekly and immediately on exceptions")
