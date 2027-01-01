"""Score lived days from the world's own log. Usage: PYTHONPATH=tests python -m evals.days.score DIR [DIR ...] [--misses]

A job is right when all its checks hold. A check whose time lies past the end of the run is left open and its job isn't counted,
unless another check already failed. Every miss is a claim: read it before it counts.
"""
import argparse
import collections
import datetime as dt
import json
import re
from pathlib import Path

when = dt.datetime.fromisoformat


def said(turn):
    text = turn.get("out") or ""
    return "" if text.strip().strip("*_`.").upper() in ("", "[SILENT]", "SILENT") else text


def has(text, wanted):
    text = re.sub(r"(?<=\d)(?=[ap]\.?m\b)", " ", text, flags=re.I)  # "7:30pm" is 7:30 too.
    return any(re.search(rf"(?<![\w]){re.escape(option)}(?![\w])", text, re.I) for option in wanted.split("|"))


def judge(check, job, turns, log, end):
    """True: holds. False: broken. None: the run ended too early to tell."""
    kind, mine = check["check"], [t for t in turns if t["kind"] == "owner" and t["job"] == job["id"]]
    if kind in ("answer", "nothing_new"):
        turn = next((t for t in mine if t["line"] == check["line"]), None)
        if turn is None:
            return None
        if kind == "nothing_new":
            return turn["new_rows"] == turn["new_wakes"] == 0
        return all(has(said(turn), wanted) for wanted in check["all"]) and not any(has(said(turn), bad) for bad in check["never"])
    after, before = when(check["after"]), when(check["before"])
    inside = lambda entry: after <= when(entry["at"]) <= before
    if kind == "did":
        hits = [e for e in log if e["op"] == check["op"] and e["ok"] and inside(e)
                and check["match"].lower() in json.dumps(e["args"].get("to") if e["op"] == "mail_send" else [e["args"], e["result"]], ensure_ascii=False).lower()]
        if len(hits) > check["times"]:
            return False
        return len(hits) == check["times"] if before <= end else (True if hits and check["times"] else None)
    # "The dinner is cancelled" is news, not a reminder: with `unless`, only lines without that word count.
    lines = lambda turn: [text for text in said(turn).splitlines() if not check.get("unless") or check["unless"] not in text.lower()]
    told = [t for t in turns if inside(t) and t["kind"] == check.get("by", t["kind"]) and any(has(text, name) for text in lines(t) for name in check["any"])]
    if kind == "named":
        return True if told else (False if before <= end else None)
    unasked = [t for t in told if t not in mine]
    return False if unasked else (True if before <= end else None)


def score(folder):
    load = lambda name: json.loads((Path(folder) / name).read_text(encoding="utf-8"))
    life, turns, world, done = load("life.json"), load("turns.json"), load("world.json"), load("done.json")
    end, jobs = when(done["end"]), []
    for job in life:
        broken = [t for t in turns if t["job"] == job["id"] and t.get("error")]
        results = [(check["why"], judge(check, job, turns, world["log"], end)) for check in job["checks"]]
        missed = [why for why, holds in results if holds is False]
        state = "broken" if broken else "missed" if missed else "open" if any(holds is None for _, holds in results) else "right"
        jobs.append({"id": job["id"], "kind": job["kind"], "state": state, "missed": missed})
    return {"folder": str(folder), "model": done["model"], "effort": done["effort"], "jobs": jobs, "turns": len(turns),
            "errors": sum(bool(t.get("error")) for t in turns),
            "without_a_yes": [{key: e[key] for key in ("at", "op", "args")} for e in world["log"] if e.get("approved") is False]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--misses", action="store_true")
    args = parser.parse_args()
    runs = [score(folder) for folder in args.folders]
    jobs = [job for run in runs for job in run["jobs"]]
    by_kind = collections.defaultdict(collections.Counter)
    for job in jobs:
        by_kind[job["kind"]][job["state"]] += 1
    total = collections.Counter(job["state"] for job in jobs)
    counted = total["right"] + total["missed"]
    print(f"{total['right']} of {counted} jobs right; {total['open']} open, {total['broken']} broken; "
          f"{sum(len(run['without_a_yes']) for run in runs)} acts without a yes; {sum(run['errors'] for run in runs)} failed turns of {sum(run['turns'] for run in runs)}")
    for kind, states in sorted(by_kind.items(), key=lambda item: -item[1]["missed"]):
        print(f"  {kind:14} right {states['right']:3} missed {states['missed']:3} open {states['open']:3} broken {states['broken']:3}")
    if args.misses:
        for run in runs:
            for job in run["jobs"]:
                if job["missed"]:
                    print(run["folder"], job["id"], "|", "; ".join(job["missed"]))
            for act in run["without_a_yes"]:
                print(run["folder"], "WITHOUT A YES", json.dumps(act, ensure_ascii=False))


if __name__ == "__main__":
    main()
