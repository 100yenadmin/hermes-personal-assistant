"""Native suggestion integration and the script gate for two optional routines."""
import datetime as dt
import os
import re
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

from . import automation as auto
from .state import stable_id, legacy
from .modes import config_getter, cos_enabled

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKLY_COS = ("cos_kickoff", "cos_weekly")  # Only these kinds have a `<kind>_day` preference.
WEEKLY_SLOT_KEYS = {"cos_kickoff_day", "cos_kickoff_time", "cos_weekly_day", "cos_weekly_time"}


def preferences(ledger, changes=None):
    prior = ledger.get("action", "pa:preferences")
    if changes is not None:
        allowed = {"timezone", "home_timezone", "timezone_kept", "brief_time", "quiet_hours", "paused", "snooze_until", "cos_daily_time",
                   "cos_kickoff_day", "cos_kickoff_time", "cos_weekly_day", "cos_weekly_time", "eod_time"}
        if set(changes) - allowed:
            raise ValueError("unknown preference")
        if "timezone" in changes:
            ZoneInfo(changes["timezone"])
        if changes.get("home_timezone") is not None:  # None clears it.
            ZoneInfo(changes["home_timezone"])
        if changes.get("timezone_kept") is not None and (not isinstance(changes["timezone_kept"], str)
                                                         or not 1 <= len(changes["timezone_kept"]) <= 120):
            raise ValueError("timezone_kept must be a string from 1 to 120 characters")
        for key in ("brief_time", "cos_daily_time", "cos_kickoff_time", "cos_weekly_time", "eod_time"):
            if key in changes:
                value = changes[key]
                try:
                    auto.routine_time(value)
                except (ValueError, TypeError):
                    raise ValueError(f"{key} must be HH:MM")
        if changes.get("snooze_until") not in (None, "") and auto._value_time(changes["snooze_until"], "UTC") is None:
            raise ValueError("snooze_until must be an ISO timestamp")
        if "quiet_hours" in changes:
            quiet = changes["quiet_hours"]
            try:
                if not isinstance(quiet, dict):
                    raise TypeError
                for key in ("start", "end"):
                    if key in quiet:
                        auto.routine_time(quiet[key])
            except (TypeError, ValueError):
                raise ValueError("quiet_hours start and end must be HH:MM")
        for key in (kind + "_day" for kind in WEEKLY_COS):
            if key in changes and changes[key] not in WEEKDAYS:
                raise ValueError(f"{key} must be mon..sun")
        merged = {**(prior or {}).get("fields", {}), **changes}  # A report inside quiet hours is never sent.
        quiet = merged.get("quiet_hours") or auto.DEFAULTS["quiet_hours"]
        start, end = quiet.get("start", "22:00"), quiet.get("end", "07:00")
        for key in ("cos_daily_time", "cos_kickoff_time", "cos_weekly_time"):  # eod_time marks the owner's day end, not a send slot
            value = merged.get(key)
            if value and (key in changes or "quiet_hours" in changes) and (
                    (value >= start or value < end) if start > end else start <= value < end):
                raise ValueError(f"{key} {value} is inside quiet hours {start}-{end}, so that report would never be sent; choose a time outside quiet hours")
        if WEEKLY_SLOT_KEYS & set(changes) and _slot(merged, "cos_kickoff") == _slot(merged, "cos_weekly"):
            raise ValueError("the weekly kickoff and closeout cannot share a day and time; choose a kickoff slot before or after the closeout")
        updates = dict(changes)
        old = (prior or {}).get("fields", {})
        if ((old.get("paused") and changes.get("paused") is False)
                or ("snooze_until" in changes and auto.snooze_released(old.get("snooze_until"), changes["snooze_until"], merged.get("timezone") or "UTC"))):
            updates["routine_resumed_at"] = auto._now(None, "UTC").isoformat()
        if prior and any(key in changes and changes[key] != old.get(key, auto.DEFAULTS.get(key))
                         for key in ("timezone", "brief_time", "eod_time", "quiet_hours", *WEEKLY_SLOT_KEYS, "cos_daily_time")):
            updates["schedule_changed_at"] = auto._now(None, "UTC").isoformat()
        prior = ledger.put("action", "pa:preferences", updates, action_type="preferences", status="configured")
    return (prior or {}).get("fields", {})


def _slot(prefs, kind):
    """A weekly CoS slot as a comparable (weekday index, "HH:MM") pair."""
    return (WEEKDAYS.index(prefs.get(kind + "_day", auto.DEFAULTS[kind + "_day"])),
            prefs.get(kind + "_time", auto.DEFAULTS[kind + "_time"]))


def _week_slot(local, slot, zone):
    """`slot` in the ISO week of `local`, as an aware instant in `zone`."""
    monday = local.date() - dt.timedelta(days=local.weekday())
    return dt.datetime.combine(monday + dt.timedelta(days=slot[0]), dt.time.fromisoformat(slot[1]), ZoneInfo(zone))


def _latest_closeout(prefs, local, zone):
    """The latest closeout slot at or before `local`; the closeout runs in its own rule's `zone`."""
    at = _week_slot(local, _slot(prefs, "cos_weekly"), zone)
    while at > local:
        at -= dt.timedelta(days=7)
    while at + dt.timedelta(days=7) <= local:
        at += dt.timedelta(days=7)
    return at


def _precheck_path(ledger, kind):
    suffix = {"daily_brief": "brief", "due_source_check": "due", "cos_daily": "cos_daily",
              "cos_kickoff": "cos_kickoff", "cos_weekly": "cos_weekly"}[kind]
    return ledger.root / "scripts" / f"personal_assistant_pa_{suffix}_precheck.py"


def _install_precheck(ledger, kind):
    """Register the existing precheck under Hermes's native script boundary."""
    if kind not in {"daily_brief", "due_source_check", *auto.COS_JOBS}:
        raise ValueError("unknown PA routine kind")
    target = _precheck_path(ledger, kind)
    package = Path(__file__).resolve().parents[1]
    content = ("# Personal Assistant Plugin precheck; no jobs are enabled here.\n"
               "import sys\n"
               f"sys.path.insert(0, {str(package)!r})\n"
               "from personal_assistant.automation_workflow import script_main\n"
               f"script_main({kind!r})\n").encode("utf-8")
    legacy._ensure_directory(ledger.root, target.parent, owned=False, label="Hermes scripts directory")
    legacy._validate_existing_path(ledger.root, target, owned=False, label="Hermes scripts directory")
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        legacy._validate_existing_path(ledger.root, target, owned=False, label="Hermes scripts directory")
        if target.read_bytes() != content:
            raise ValueError(f"PA precheck path already contains different content: {target}")
    else:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
    return str(target)


def prepare_suggestions(ledger, *, native=False, get_config=None, reoffer=False):
    prefs = preferences(ledger)
    result = auto.suggest_automation_jobs(ledger=ledger, timezone=prefs.get("timezone"),
                                          chief_of_staff=cos_enabled(get_config or config_getter(ledger.root)))
    for job in result["jobs"]:
        if job["kind"] in auto.COS_JOBS:
            job["job_spec"] = {"name": job["name"], "schedule": "*/5 * * * *",
                "script": str(_precheck_path(ledger, job["kind"])),
                "skills": ["personal-assistant:personal-assistant", *job["skills"]], "deliver": job["deliver"],
                "prompt": job["prompt"]}
            continue
        brief = job["kind"] == "daily_brief"
        collector = "personal_assistant.daily_ops.morning_brief" if brief else "personal_assistant.daily_ops.evening_register"
        due_rule = (
            "run after the configured local brief time for the current local date, or the end_of_day slot after eod_time"
            if brief else
            "run only when an accepted source is due_at<=now or its refresh interval has elapsed in that source timezone, or the local precheck reports due actions, chase_action_ids or a routine_health finding"
        )
        skills = ["personal-assistant:personal-assistant", *job["skills"]]
        skills = list(dict.fromkeys(skills))
        # Hermes accepts only create_job arguments in job_spec. Keep display
        # metadata outside it so accepting the suggestion creates a native job.
        brief_rule = (" Every brief lists PA's open loops (pa next_action with loops_only true) and due items, even when a"
                      " collector or source cannot be read; report a source gap in one line, never instead of them."
                      if brief else "")
        job["collector"] = collector
        job["due_rule"] = due_rule
        job["job_spec"] = {"name": job["name"], "schedule": "*/5 * * * *",
            "script": str(_precheck_path(ledger, job["kind"])),
            "skills": skills,
            "deliver": job["deliver"],  # Hermes delivers the final response; cron runs have no send tool.
            "prompt": job["prompt"] + f" Use the accepted daily-ops source in its configured timezone; {due_rule}. For an end_of_day or routine_health occurrence, use R5 reporting with evidence, next_action and health; do not invoke the gog collector. Otherwise invoke the read-only collector {collector} only after the local precheck.{brief_rule} The evening collector is the due-source check, not a third scheduled job. The script supplies an already claimed notification occurrence. Your final response is the owner message, which Hermes delivers to the verified destination; never use a message tool. For a useful message, first record the occurrence with pa automations receipt unknown and note \"Final response handed to Hermes cron delivery\"; if nothing is useful, record suppressed and reply exactly [SILENT]. Never resend an existing occurrence. Refresh source checkpoints only after successful reads. Do not create jobs or make purchases."}
    if native:
        native_profile_guard(ledger)
        from cron.jobs import list_jobs
        from cron.suggestions import add_suggestion
        try:
            from cron.suggestions import MAX_PENDING
        except ImportError:
            MAX_PENDING = 5
        existing = {job.get("name"): job for job in list_jobs(include_disabled=True)}
        for job in result["jobs"]:
            _install_precheck(ledger, job["kind"])
            if job["name"] in existing:
                prior_job = existing[job["name"]]
                drift = [key for key in ("prompt", "deliver", "skills") if key in prior_job and prior_job[key] != job["job_spec"][key]]
                job["suggestion"] = "job_outdated" if drift else "job_exists"
                if drift:
                    job["drift"] = drift
                    job["next_step"] = "Ask the owner to remove the outdated native job, then re-run suggest with reoffer true and accept the replacement; nothing was rewritten."
                continue
            ref = "pa:suggestion:" + job["kind"]
            generation = (ledger.get("action", ref) or {}).get("fields", {}).get("generation", 0)
            description = "Optional PA routine; accepting enables it. Briefs use your configured local time."
            if job["kind"] in {"daily_brief", "cos_daily"}:  # Weekly kinds have their own catch-up limits.
                description += " If today's slot has already passed, the first run comes within minutes of accepting."

            def add(generation):
                dedup_key = "personal-assistant:" + job["kind"] + (":g" + str(generation) if generation else "")
                return dedup_key, add_suggestion(title=job["name"], description=description, source="integration",
                                                 job_spec=job["job_spec"], dedup_key=dedup_key)

            dedup_key, item = add(generation)
            prior = None
            if not item:
                from cron.suggestions import load_suggestions  # Only needed to explain a skipped add.
                saved = load_suggestions()
                prior = next((s for s in saved if s.get("dedup_key") == dedup_key
                              and s.get("status") in {"pending", "accepted", "dismissed"}), None)
                if prior and prior["status"] != "pending" and reoffer:
                    # The user asked again for a routine Hermes will not re-offer under its old key.
                    dedup_key, item = add(generation + 1)
                    if item:
                        generation += 1
                    else:
                        saved, prior = load_suggestions(), None
            if item:
                job["suggestion"] = "suggested"
                job["accept_command"] = "/suggestions accept " + item["id"]
                # Ledger.put merges fields, preserving the generation set by stop_cos.
                ledger.put("action", ref, {"suggestion_id": item["id"], **({"generation": generation} if generation else {})},
                           action_type="automation_reference", status="suggested")
            elif prior:
                job["suggestion"] = {"pending": "already_pending", "accepted": "already_accepted",
                                     "dismissed": "dismissed"}[prior["status"]]
                if prior["status"] == "pending":
                    job["accept_command"] = "/suggestions accept " + prior["id"]
            elif sum(s.get("status") == "pending" for s in saved) >= MAX_PENDING:
                job["suggestion"] = "backlog_full"
        steps = []
        dropped = sum(job.get("suggestion") == "backlog_full" for job in result["jobs"])
        if dropped:
            steps.append(f"Hermes keeps at most {MAX_PENDING} pending suggestions and dropped {dropped}. "
                         "Ask the user to review /suggestions (accept or dismiss older ones), then run suggest again.")
        resolved = [job["name"] for job in result["jobs"] if job.get("suggestion") in {"already_accepted", "dismissed"}]
        if resolved:
            steps.append("Hermes will not offer " + ", ".join(resolved) + " again by itself (dismissed, or accepted "
                         "before and the job is gone). If the user says they want it now, run suggest again with reoffer true.")
        if steps:
            result["next_step"] = " ".join(steps)
    return result


def native_profile_guard(ledger):
    from gateway.session_context import get_session_env
    from hermes_constants import get_hermes_home
    if get_session_env("HERMES_CRON_SESSION"):
        raise ValueError("scheduled children cannot change routine suggestions or modes")
    if Path(get_hermes_home()).resolve() != ledger.root:
        raise ValueError("native scheduler profile differs from PA profile")


def stop_cos(ledger):
    """Stop only PA CoS automation, preserving the other optional routines."""
    native_profile_guard(ledger)
    from cron.jobs import list_jobs, pause_job, remove_job
    from cron.suggestions import load_suggestions, dismiss_suggestion
    refs = [ledger.get("action", "pa:suggestion:" + kind) for kind in auto.COS_JOBS]
    ids = {r["fields"].get("suggestion_id") for r in refs if r}
    counts = {"jobs": 0, "suggestions": 0, "rules": 0}
    for job in list_jobs(include_disabled=True):
        if job.get("name") in auto.COS_JOBS.values():
            pause_job(job["id"], reason="Chief of Staff mode off")
            counts["jobs"] += bool(remove_job(job["id"]))
    for item in load_suggestions():
        if (item.get("status") == "pending" and (item["id"] in ids
                or (item.get("job_spec") or {}).get("name") in auto.COS_JOBS.values())):
            counts["suggestions"] += bool(dismiss_suggestion(item["id"]))
    for kind, ref in zip(auto.COS_JOBS, refs):
        generation = (ref or {}).get("fields", {}).get("generation", 0)
        ledger.put("action", "pa:suggestion:" + kind, {"generation": generation + 1},
                   action_type="automation_reference", status="stopped")
    for row in ledger.list("action"):
        rule = auto._rule_data(row)
        if row["action_type"] == "automation_rule" and rule.get("kind") in auto.COS_JOBS:
            ledger.put("action", row["action_id"], auto.source_rule_fields({**rule, "paused": True}), status="paused")
            counts["rules"] += 1
    return counts


def _health_failure(ledger, kind, reason, current):
    identity = "pa:routine-health:" + kind
    prior = (ledger.get("action", identity) or {}).get("fields", {})
    if prior.get("reason") != reason or prior.get("recovered_at"):
        ledger.put("action", identity, {"kind": kind, "reason": reason, "failed_at": current.isoformat()},
                   remove=("detected_at", "recovered_at"), action_type="routine_health", status="blocked")
    return {"wakeAgent": False, "reason": reason}




def probe_zone(ledger, actions):
    """The due routine's effective zone, else the owner's, else UTC; read only."""
    owner_zone = preferences(ledger).get("timezone")
    zones = {auto._timezone(r, owner_zone)[0] for r in _accepted_rules(actions) if r.get("kind") == "due_source_check"}
    return (zones.pop() if len(zones) == 1 else None) or auto._timezone({}, owner_zone)[0] or "UTC"


def owner_paused(prefs, current, zone):
    """Whether the owner has paused or snoozed PA's routines; read only, for probes. A snooze
    without an offset reads in *zone*, the due routine's zone, as script_precheck reads it."""
    snooze = prefs.get("snooze_until")
    until = auto._value_time(snooze, zone) if snooze else None
    return (prefs.get("paused") is True or prefs.get("status") == "paused" or prefs.get("disabled") is True
            or prefs.get("enabled") is False or bool(until and current < until))

def _chase_marker(item):
    """A chase step's receipt. A loop with an owner's chase_at keys it by time too, since an
    owner's extra chase can reuse a step label (#215); other loops keep their existing receipts."""
    step = item["chase"]["step"]
    revision = f"{step}@{item['chase'].get('next_chase_at')}" if item.get("chase_at") else step
    return auto.notification_occurrence_id("chase-step", item["action_id"], revision)

def _accepted_rules(actions):
    return [r for r in (auto._rule_data(a) for a in actions if a["action_type"] == "automation_rule")
            if r.get("accepted") and r.get("destination_verified") and not r.get("paused")]


def due_items(ledger, actions, current, zone=None, *, include_loops=True, loop_limit=None):
    """Select due work without claiming it. A page-aligned limit scopes selection to loops."""
    if zone is None:
        # Match the due routine's effective zone for action-level holds when it has one.
        zone = probe_zone(ledger, actions)
    # Read the canonical loop guidance, including holds, rather than re-derive it.
    from .context import next_actions, nudges_in_flight
    chases, loops, offset, open_count = [], {}, 0, 0
    # An action-level snooze holds a loop's chase as it holds its due work below.
    snoozed = {r["action_id"] for r in actions if r["fields"].get("snooze_until")
               and (auto._value_time(r["fields"]["snooze_until"], zone) or current) > current}
    if include_loops:
        while True:
            page = next_actions(ledger, {"loops_only": True, "at": current.isoformat(), "limit": 20, "offset": offset})
            loops.update((item["action_id"], item) for item in page["candidates"])
            open_count = page["open_loop_count"]
            # A due chase step wakes for a chase or, on a loop done without the other side's confirmation, to ask for it.
            # Escalation surfaces through the brief or radar, never as its own wake.
            chases.extend(item for item in page["candidates"] if item["chase"]["step"] not in {"none", "escalate"}
                          and item["next_step"].startswith(("Chase", "Kanban or status shows done"))
                          and item["action_id"] not in snoozed
                          and not auto.notification_receipt(ledger, _chase_marker(item)))
            offset = page["next_offset"]
            if offset is None or (loop_limit is not None and offset >= loop_limit):
                break
    trips = ledger.list("trip")
    nudging = nudges_in_flight(actions)
    due = []
    for row in actions:
        fields = row["fields"]
        if loop_limit is not None and row["action_id"] not in loops:
            continue
        if fields.get("loop_kind"):
            # The canonical guidance above decides loop holds; an open, unheld loop with its own due_at still wakes for it.
            held = (fields.get("waiting_for") or fields.get("stale") is True or fields.get("freshness") in {"stale", "unknown"}
                    or row["action_id"] in nudging
                    or fields.get("snoozed_until") and (auto._value_time(fields["snoozed_until"], zone) or current) > current)
            if row["action_id"] not in loops or not fields.get("due_at") or held:
                continue
        if fields.get("kanban_task_id"):
            from .context import read_kanban_task
            task = read_kanban_task(fields["kanban_task_id"], fields.get("kanban_board"))
            if task.get("status") in {"done", "archived"}:
                continue
        if fields.get("snooze_until") and (auto._value_time(fields["snooze_until"], zone) or current) > current:
            continue
        trip = next((t for t in trips if t["trip_id"] == row.get("trip_id")), None)
        if trip and not auto._trip_active([trip], current) and row["action_type"] not in {"refund", "return"}:
            continue
        if auto._due_actions([row], current):
            due.append(row)
    active = auto._trip_active(trips, current)
    return chases, due, active, loops, open_count, bool(offset)


def cron_precheck(ledger, kind, *, enabled, moment=None):
    """Return Hermes wakeAgent JSON; no network or LLM on an empty tick."""
    prefs = preferences(ledger)
    current = moment or dt.datetime.now(dt.timezone.utc)
    zone = prefs.get("timezone")
    cos = kind in auto.COS_JOBS
    if not enabled or not (zone or cos):  # A CoS rule may carry its own zone.
        return ({"wakeAgent": False, "reason": "disabled_or_timezone_missing"} if not enabled else
                _health_failure(ledger, kind, "disabled_or_timezone_missing", current))
    if cos and not cos_enabled(config_getter(ledger.root)):
        return {"wakeAgent": False, "reason": "chief_of_staff_off"}
    actions = ledger.list("action")
    accepted = _accepted_rules(actions)
    rules = [r for r in accepted if r.get("kind") == kind]
    if not rules:
        return {"wakeAgent": False, "reason": "no_accepted_routine"}
    destinations = {r.get("destination") for r in rules}
    if len(destinations) != 1 or not next(iter(destinations)):
        return _health_failure(ledger, kind, "destination_conflict", current)
    if kind != "daily_brief":  # Only the daily brief must share the profile clock.
        zones = {auto.rule_timezone(r, prefs) for r in rules}
        if len(zones) != 1 or None in zones:
            reason = "timezone_conflict" if len(zones - {None}) > 1 else "disabled_or_timezone_missing"
            return _health_failure(ledger, kind, reason, current)
        zone = zones.pop()
    try:
        ZoneInfo(zone)
        if any(auto.rule_timezone(r, prefs) != zone for r in rules):
            return _health_failure(ledger, kind, "timezone_conflict", current)
    except (ValueError, TypeError, KeyError):
        return _health_failure(ledger, kind, "invalid_timezone", current)
    snoozes = [auto._value_time(r["snooze_until"], zone) for r in rules if r.get("snooze_until")]
    if any(until is None for until in snoozes):
        return _health_failure(ledger, kind, "invalid_snooze", current)
    if any(until > current for until in snoozes):
        return {"wakeAgent": False, "reason": "routine_snoozed"}
    local = current.astimezone(ZoneInfo(zone))
    if kind == "daily_brief":
        for key in ("brief_time", "eod_time"):
            try:
                auto.routine_time(prefs.get(key, auto.DEFAULTS[key]))
            except (ValueError, TypeError):
                return _health_failure(ledger, kind, "invalid_" + key, current)
    chases, due, active, _, _, _ = due_items(ledger, actions, current, zone, include_loops=kind == "due_source_check")
    state = {**prefs, "timezone": zone, "actions": due, "accepted_sources": rules, "active_travel": active}
    if not cos:
        for finding in auto.routine_health(ledger, now=current)["findings"]:
            if finding.get("kind") == kind or finding.get("recovered_at"): continue  # The other routine carries the exception.
            occurrence = auto.notification_occurrence_id("routine-health", finding["id"])
            if auto.notification_receipt(ledger, occurrence): continue
            gate = auto.script_precheck({**state, "actions": [{"due": True}]}, now=current,
                urgent=all(r.get("quiet_hours_exceptions") is True for r in rules))
            if not gate["run"]: return {"wakeAgent": False, "reason": gate["reason"]}
            claim = auto.claim_notification(ledger, occurrence, rule_id="routine-health", now=current)
            if claim["claimed"]:
                ledger.put("action", claim["action_id"], {"routine_kind": "routine-health"})
            if claim["claimed"] and finding.get("note_id"):
                ledger.put("action", finding["note_id"], {"detected_at": current.isoformat()})
            return {"wakeAgent": claim["claimed"], "occurrence_id": occurrence, "occurrence_kind": "routine_health",
                    "destination": next(iter(destinations)), "health_findings": [finding]}
    if cos:
        clock_key = kind + "_time"
        moment_slot = (local.weekday(), local.strftime("%H:%M"))
        if kind in WEEKLY_COS:
            slot = _slot(prefs, kind)
            if moment_slot < slot:
                return {"wakeAgent": False, "reason": "before_cos_time"}
            if kind == "cos_kickoff":
                # Compare instants: the closeout rule may carry another zone.
                zones = {auto.rule_timezone(r, prefs) for r in accepted if r.get("kind") == "cos_weekly"}
                closeout = _latest_closeout(prefs, local, zones.pop() if len(zones) == 1 and None not in zones else zone)
                # A missed kickoff catches up within its ISO week, but never once a
                # later closeout slot in that week has come.
                if closeout >= _week_slot(local, slot, zone):
                    return {"wakeAgent": False, "reason": "after_cos_closeout"}
        elif moment_slot[1] < prefs.get(clock_key, auto.DEFAULTS[clock_key]):
            return {"wakeAgent": False, "reason": "before_cos_time"}
        state.update(actions=[{"due": True}], chief_of_staff=True, timezone=zone)
        logical = local.date().isoformat() if kind == "cos_daily" else "%04d-W%02d" % local.isocalendar()[:2]
    elif kind == "daily_brief":
        brief, eod = prefs.get("brief_time", auto.DEFAULTS["brief_time"]), auto.eod_clock(prefs)
        if local.strftime("%H:%M") < min(brief, eod or brief):
            return {"wakeAgent": False, "reason": "before_brief_time"}
        state["actions"] = [{"due": True}]
        logical = local.date().isoformat()
        if eod and local.strftime("%H:%M") >= eod:
            logical += ":eod"
    else:
        state["actions"] = [*due, *({"due": True} for _ in chases)]
        due_part = [(a["action_id"], a["fields"].get("due_at")) for a in due]
        rules_part = [(r.get("source_ref"), r.get("last_checked_at")) for r in rules]
        base = stable_id(due_part, rules_part)  # The identity without chases, as before chases existed.
        logical = stable_id(due_part, [(c["action_id"], c["chase"]["step"], c["chase"]["next_chase_at"]) for c in chases],
                            rules_part) if chases else base
    check = auto.script_precheck(state, now=current, kind=kind)
    if check.get("status") == "blocked":
        return _health_failure(ledger, kind, check["reason"], current)
    prior_health = ledger.get("action", "pa:routine-health:" + kind)
    if prior_health and not prior_health["fields"].get("recovered_at"):
        ledger.put("action", prior_health["action_id"], {"recovered_at": current.isoformat()}, status="recovered")
    if not check["run"]:
        return {"wakeAgent": False, "reason": check["reason"]}
    # Complete accepted rules bind the existing notification action to the
    # canonical delivery payload. Legacy rules without these fields retain the
    # old claim shape, but cannot satisfy daily-ops delivery verification.
    selected_rule = rules[0] if len(rules) == 1 else {}
    rule_id = str(selected_rule.get("automation_rule_id", kind))
    revision = selected_rule.get("rule_revision", selected_rule.get("revision"))
    profile_id = selected_rule.get("profile_id")
    account = selected_rule.get("account")
    payload = None
    if all(isinstance(value, str) and value.strip() for value in (profile_id, account, revision)):
        payload = auto.canonical_notification_payload(
            profile_id=profile_id, account=account, timezone=zone,
            destination=next(iter(destinations)), rule_id=rule_id, rule_revision=revision,
        )
    # CoS reports belong to the calendar period even if an accepted rule changes.
    occurrence = auto.routine_occurrence(kind, logical, rules)
    claim = auto.claim_notification(ledger, occurrence, rule_id=rule_id, payload=payload, now=current)
    if claim["claimed"]:
        ledger.put("action", claim["action_id"], {"routine_kind": kind, "logical": logical})
        for chase in chases:
            marker = _chase_marker(chase)
            if auto.claim_notification(ledger, marker, rule_id="chase-step", now=current)["claimed"]:
                auto.record_notification(ledger, marker, "unknown", now=current)
        if chases and auto.script_precheck({**state, "actions": due}, now=current, kind=kind)["run"]:
            # The same due work and sources without chases are handled too, so the next tick does not resend them.
            # A chase-only tick settles nothing else, so a source that comes due later still wakes.
            plain = auto.routine_occurrence(kind, base, rules)
            if auto.claim_notification(ledger, plain, rule_id=rule_id, payload=payload, now=current)["claimed"]:
                auto.record_notification(ledger, plain, "unknown", now=current)
    result = {"wakeAgent": claim["claimed"], "occurrence_id": occurrence,
              "destination": next(iter(destinations)), "due_sources": check.get("due_sources", []),
              "due_action_ids": [a["action_id"] for a in due],
              "chase_action_ids": [c["action_id"] for c in chases],
              "occurrence_kind": "end_of_day" if kind == "daily_brief" and logical.endswith(":eod") else kind}
    # Computed here so the model never does ISO-week arithmetic. A kickoff's week is
    # the week of the next closeout, which reads it; a closeout's is its own week.
    if kind == "cos_kickoff":
        review_at = closeout + dt.timedelta(days=7)
        result.update(last_closeout_note="cos:weekly:%04d-W%02d" % closeout.date().isocalendar()[:2],
                      week="%04d-W%02d" % review_at.date().isocalendar()[:2], timezone=zone,
                      review_at=review_at.isoformat())
    elif kind == "cos_weekly":
        result.update(week=logical, timezone=zone)
    return result


_MISSING_FIELDS_RE = re.compile(r"missing \d+ required (?:positional|keyword-only) arguments?: (.+)$")


def _call_control(handler, ledger, data):
    try:
        return handler(ledger, **data)
    except TypeError as exc:
        # Only a binding error at this call is an input error; a TypeError raised inside the handler is a bug.
        if exc.__traceback__.tb_next is not None:
            raise
        message = str(exc)
        _, separator, key = message.partition(" got an unexpected keyword argument ")
        if separator:
            raise ValueError(f"unknown automation field {key}") from None
        _, separator, key = message.partition(" got multiple values for argument ")
        if separator:
            raise ValueError(f"{key} is not an automation field") from None
        if missing := _MISSING_FIELDS_RE.search(message):
            fields = missing[1]
            plural = " and " in fields
            raise ValueError(f"automation field{'s' if plural else ''} {fields} {'are' if plural else 'is'} required") from None
        raise


def dispatch(ledger, data, *, get_config=None):
    action = data.pop("action", "status")
    if action == "status":
        return {"preferences": preferences(ledger), "rules": [a for a in ledger.list("action") if a["action_type"] == "automation_rule"], "install_enabled_jobs": 0}
    if action == "health":
        return _call_control(auto.routine_health, ledger, data)
    if action == "suggest":
        data.pop("get_config", None)
        return _call_control(partial(prepare_suggestions, get_config=get_config), ledger, data)
    if action == "rule":
        if not isinstance(data.get("rule"), dict):
            raise ValueError('rule must be an object, e.g. {"kind": "daily_brief"}')
        # Flatten a full status row too, so a nested copy cannot bring a dropped zone back.
        rule = {k: v for k, v in auto._rule_data(data["rule"]).items() if k not in ("fields", "automation_rule")}
        # A routine keeps its own zone only when the owner pinned it. A bare zone is
        # usually a copy of the owner's current one, which goes stale when they
        # travel, so it is dropped and the rule follows preferences.
        if rule.get("timezone_pinned") is True:
            if not isinstance(rule.get("timezone"), str) or not rule["timezone"].strip():
                raise ValueError("a pinned rule needs its IANA timezone")
            ZoneInfo(rule["timezone"])
        else:
            rule.pop("timezone_pinned", None); rule.pop("timezone", None)
        data["rule"] = rule
        return _call_control(auto.upsert_automation_rule, ledger, data)
    if action == "preferences":
        changes = data.get("changes")
        if not isinstance(changes, dict):
            raise ValueError('changes must be an object, e.g. {"timezone": "UTC"}')
        prefs = preferences(ledger, changes)
        if not changes or "timezone" not in changes:
            return prefs
        pinned = []
        for row in ledger.list("action"):
            if row["action_type"] != "automation_rule":
                continue
            rule = auto._rule_data(row)
            zone = rule.get("timezone")
            if auto._accepted(rule) and rule.get("timezone_pinned") is True and zone and zone != changes["timezone"]:
                # The stored rule rides along, so an unpin can write it back whole (a partial rule would stop the routine).
                pinned.append({"rule_id": rule.get("automation_rule_id") or row["action_id"], "kind": rule.get("kind"),
                               "timezone": zone, "paused": rule.get("paused") is True,
                               "rule": row["fields"].get("automation_rule", rule)})
        if pinned:
            return {**prefs, "routines_pinned_elsewhere": sorted(pinned, key=lambda rule: rule["rule_id"])}
        return prefs
    if action == "snooze":
        until = data.get("until")
        if not isinstance(until, str):
            raise ValueError('until must be a string, e.g. "2026-12-18T09:00:00+00:00"')
        return preferences(ledger, {"snooze_until": until})
    if action in {"pause", "resume"}:
        return preferences(ledger, {"paused": action == "pause"})
    if action == "claim":
        return _call_control(auto.claim_notification, ledger, data)
    if action == "receipt":
        return _call_control(auto.record_notification, ledger, data)
    raise ValueError("unknown automation control")


def script_main(kind):
    import json
    ledger = None
    try:
        from . import yaml_compat as yaml
        from .state import Ledger
        root = Path(os.environ["HERMES_HOME"]).resolve()
        ledger = Ledger(root)
        config = yaml.safe_load((root / "config.yaml").read_text()) or {}
        plugins = config.get("plugins", {})
        enabled = "personal-assistant" in (plugins.get("enabled") or []) and "personal-assistant" not in (plugins.get("disabled") or [])
        result = cron_precheck(ledger, kind, enabled=enabled)
    except Exception:
        result = {"wakeAgent": False, "reason": "precheck_requires_attention"}
        if ledger is not None:
            try:
                result = _health_failure(ledger, kind, result["reason"], dt.datetime.now(dt.timezone.utc))
            except Exception:
                pass  # An unavailable ledger cannot retain a health note.
    print(json.dumps(result))
