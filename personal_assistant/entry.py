"""One small structured interface, bound to the installing Hermes profile."""
from copy import deepcopy
import datetime as dt
import inspect
import json
from pathlib import Path

from .state import ChangedMeanwhile, Ledger, stable_id
from .evidence import EVIDENCE_TYPES, EVIDENCE_PREFIXES
from .trip_facts import SEG_SCHEMA, SOURCES
from .trip_watch import MOMENTS, SKIPS
from .booking_follow_through import FOLLOW_THROUGH_SCHEMA
from .expenses import OP_SCHEMA as EXPENSE_OP_SCHEMA
from .invoices import OP_SCHEMA as INVOICE_OP_SCHEMA, guarded as invoice_guarded
from .finance import OP_SCHEMA as FINANCE_OP_SCHEMA
from .contacts import OP_SCHEMA as CONTACTS_OP_SCHEMA
from .minutes import OP_SCHEMA as MINUTES_OP_SCHEMA
from .recommendations import OP_SCHEMA as RECOMMENDATIONS_OP_SCHEMA

# Keys a governed action_prepare must carry; authority and risk_class are optional (PA binds the authority).
GOVERNED_PREPARE_KEYS = ("summary", "action_revision", "workflow_id", "workflow_revision", "tool_name", "tool_args",
                         "semantic_target", "fresh_until", "execution_budget", "required_pre_action_projections",
                         "preconditions", "expected_readback")
OPERATIONS = ["status", "capabilities", "context", "recipes", "trip_import", "export", "action_upsert",
              "action_prepare", "action_confirm", "action_cancel", "action_claim", "action_result",
              "authorization_prepare", "authorization_confirm", "authorization_cancel", "authorization_status",
              "event_upsert", "projection_claim", "projection_result", "reconcile", "freshness",
              "disconnect", "automations", "next_action", "setup",
              "trip_watch_plan", "trip_offer", "browser_session", "profile", "evidence", "expense", "invoice", "finance", "contacts", "minutes", "recommendations"]
SCHEMA = {
    "name": "pa",
    "description": "Personal Assistant Plugin: recover focused context, manage eight recipes, and preserve provider evidence and replay-safe state-loop receipts. Use capabilities for setup or a missing integration; use recipes to locate a needed qualified skill. Load personal-assistant:personal-assistant for setup and operation contracts. Reuse known context without repeating setup. Never infer authentication, spending or messaging approval from configuration or credential access. evidence: record/update/list a real owner task (area, due, agreed outcome, result, owner acceptance, fact sources), baseline and day30 time records; export for the scorecard.",
    "parameters": {"type": "object", "properties": {
        "operation": {"type": "string", "enum": OPERATIONS},
        "data": {"type": "object", "properties": {
            "action": {"type": "string"},
            "bb_session_id": {"type": "string"},
            "region": {"type": "string"},
            "trip_id": {"type": "string"},
            "departure_at": {"type": "string"},
            "arrival_at": {"type": "string"},
            "arrival_timezone": {"type": "string"},
            "commitments": {"type": "array", "items": {"type": "object", "properties": {"title": {"type": "string"}, "at": {"type": "string"}}, "required": ["title", "at"]}},
            "airport_lead_minutes": {"type": "integer", "minimum": 0},
            "airport_transfer_minutes": {"type": "integer", "minimum": 0, "maximum": 600},
            "weather_included_minutes": {"type": "integer", "minimum": 0, "description": "weather buffer already inside airport_lead_minutes; set from trip_offer next"},
            "check_in_lead_minutes": {"type": "integer", "minimum": 0},
            "hb2_quiet_hours": {"type": "string", "description": "HH:MM-HH:MM; default 22:00-08:00; empty disables the HB2 window."},
            "armed": {"type": "boolean", "description": "record_wake: HB2 armed state, including false for confirmation-pending wakes."},
            "owner_asked": {"type": "boolean", "description": "record_wake: the created watch's owner_requested from HeartBeat's result."},
            "hb2_timezone": {"type": "string", "description": "HB2 IANA timezone; defaults to the Hermes-resolved timezone when available."},
            "reserve": {"type": "boolean", "default": True},
            "entry": {"type": "string", "description": "trip_watch_plan mark_entry: the uid, or text that fits one entry of the saved trip, such as the flight number."},
            "mark": {"type": "string", "enum": ["cancelled", "confirmed"], "description": "trip_watch_plan mark_entry: what the owner said about the entry."},
            "quote": {"type": "string", "description": "trip_watch_plan mark_entry: the owner's words, at most 500 characters."},
            "moment": {"type": "string", "enum": list(MOMENTS)},
            "arm": {"type": "array", "items": {"type": "string", "enum": list(MOMENTS)}, "minItems": 1, "uniqueItems": True},
            "check_in_window_hours": {"type": "integer", "minimum": 1, "maximum": 72},
            "night_alerts": {"type": "boolean"}, "weather": {"type": "boolean"},
            "reason": {"type": "string", "description": "trip_watch_plan record_skip: " + ", ".join(SKIPS) + ". expense void: free text."},
            "expires_at": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "null"}]},
            "wakes": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}, "status": {"type": "string"}, "expires_at": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "null"}]}, "owner_requested": {"type": "boolean"}}, "required": ["id", "status"]}},
            "segments": {"anyOf": [{"type": "array", "items": SEG_SCHEMA, "minItems": 1, "maxItems": 8}, SEG_SCHEMA,
                                   {"type": "string", "description": "JSON-encoded segments; record_facts parses it."}]},
            "source": {"type": "string"},
            "takes_both": {"type": "boolean", "description": "record_facts: the owner said that they take both of two saved days of this flight. Only with source user."},
            "ics_text": {"type": "string", "description": "trip_import: the calendar file's text; read the file with read_file first."},
            "guide_text": {"type": "string", "description": "trip_import: optional guide text, read the same way."},
            "wake_id": {"type": "string", "pattern": "^w_[A-Za-z0-9_-]+$"},
            "offer_type": {"type": "string", "pattern": "^[a-z][a-z_]{1,39}$"},
            "section": {"type": "string"},
            "answers": {"type": "object"},
            "skipped": {"type": "array", "items": {"type": "string"}},
            "asked": {"type": "array", "items": {"type": "string"}},
            "consent": {"type": "string", "enum": ["granted", "declined"]},
            "writes": {"type": "array"},
            "readbacks": {"type": "array"},
            "action_id": {"type": "string", "description": "Stable existing action identity; allocate before a provider attempt."},
            "action_type": {"type": "string", "description": "action_upsert: use note for ordinary research/preparation evidence; commitment only for an actionable task linked to native Kanban, or for an open loop: fields loop_kind (ask_owner, delegated, our_promise, waiting_on_them), counterparty, next_actor (owner, us, them), opened_at, next_step, chase_at only when the owner names a time for the next chase (ISO with offset; that chase then comes due at it: before the loop opens it is an extra owner_time chase and the ladder keeps its dates, otherwise it replaces the ladder's next time), then last_chased_at, chase_log [{at, step, how}] and, only when the other side confirms, confirmation {by, at, evidence}. next_action computes the chase step and next_chase_at; never put chase dates in due_at. Transaction records are lifecycle-owned."},
            "status": {"type": "string", "description": "action_upsert: use completed when ordinary preparation/readback is finished. Provider outcomes use action_result instead."},
            "fields": {"type": "object", "description": "Nontransaction facts for action_upsert. Chief of Staff notes: outcome used, declined, ignored or unknown (unknown when evidence is missing)."},
            "summary": {"type": "object", "description": "Required for action_prepare, action_confirm and action_claim. Include provider and final_action plus current material details. Pass the exact same summary object to confirm and claim."},
            "confirmation": {"type": "string", "description": "Required for action_confirm: the user's own words after they saw these exact details. The request that started the work is not a confirmation."},
            "enforcement_profile": {"type": "string", "enum": ["exact_action"], "description": "action_prepare: opt into automatic exact-action enforcement for this durable action."},
            "action_revision": {"type": "string", "description": "Stable revision of the complete proposed provider effect."},
            "semantic_target": {"type": "object", "description": "Exact-action target: paths is a list of tool-argument key paths and value is the corresponding ordered value list."},
            "tool_name": {"type": "string", "description": "authorization_prepare: exact Hermes registry tool name."},
            "tool_args": {"type": "object", "description": "authorization_prepare: complete provider arguments; hashed but not retained by PA."},
            "reliability_profile": {"type": "string", "enum": ["exact"]},
            "workflow_id": {"type": "string"},
            "workflow_revision": {"type": "string"},
            "risk_class": {"type": "string"},
            "authority": {"type": "object"},
            "source_revision": {"type": "string"},
            "fresh_until": {"type": "string"},
            "execution_budget": {"type": "integer", "enum": [1]},
            "required_pre_action_projections": {"type": "array", "items": {"type": "string"}},
            "preconditions": {"type": "object"},
            "expected_readback": {"type": "string"},
            "outcome": {"type": "string", "description": "Outcome values are scoped by operation below."},
            "proof": {"description": "Provider or canonical readback evidence required for a known terminal outcome."},
            "follow_through": FOLLOW_THROUGH_SCHEMA,
            "freshness_seconds": {"type": "integer", "minimum": 1, "maximum": 315360000, "description": "Optional caller-owned projection freshness duration; PA supplies no domain default."},
            "at": {"type": "string", "description": "Explicit timezone-aware evaluation or transition timestamp."},
            "kind": {"type": "string", "description": "context: trip/action/source/guide, or only query to search them all; profile: preference/person/sop/trust."},
            "loops_only": {"type": "boolean", "description": "next_action: only open loops (fields.loop_kind), each with loop_state and chase {step none|owner_time|day2|day5|day10|escalate, next_chase_at, age_days}."},
            "radar": {"type": "boolean", "description": "next_action: read-only life-admin radar instead of the action list: renewals, important dates and deadlines whose surface_at (date, or renewal decide_by, minus lead_days) has passed, trip offers still offered after offer_days, and CoS notes still unknown past review_at."},
            "include_upcoming": {"type": "boolean", "description": "next_action radar: also list records whose surface_at is still ahead."},
            "contracts": {"type": "boolean", "description": "next_action radar: include annual renewal costs per currency and cumulative 30/60/90-day renewal windows, including records not yet surfaced."},
            "offer_days": {"type": "integer", "minimum": 1, "maximum": 60, "description": "next_action radar: days before an offered trip offer counts as unanswered; default 3."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            "offset": {"type": "integer", "minimum": 0}
        }, "description": "Operation arguments. recommendations: action retire lists (preview true, the default) or retires (preview false with action_ids and by owner|agent) Chief of Staff notes still unknown past review_at; a preview without action_ids lists those more than 14 days past review_at; retiring sets fields.retired {at, by, reason} and a history entry and never records an outcome. finance: action balance/cash_position/monthly/tax_pack records owner-stated balances and reads cash position and monthly summaries; tax_pack (period_start, period_end, optional export) reads a read-only pack for the accountant; never connects to a bank or pays. invoice: action record/paid/void/list records invoices and payment evidence, never initiates payments; action prepare (counterparty, currency, issue_date, lines [{description, quantity, unit_price}], due_date or terms_days, optional reference, tax {label, rate_percent}, category) computes a draft receivable's totals, next reference and due date and writes nothing; record it only after the owner's yes, with the returned record_args. minutes: action read returns a transcript's numbered lines under imports/ (page with offset, and from=next_from for a long line, while next_offset is set); action save writes private minutes from it; every action item needs owner, due_date and a verbatim transcript quote, unclear items go to open_questions; never sends. browser_session: action status/create/live_view/connect/release; live_view/connect/release take bb_session_id; create accepts region; live_view lists tabs when the session has more than one; connect returns a fresh connect_url for a running session. trip_watch_plan: plan (default), status, record_wake, record_cancel, record_skip, verify, disruption, mark_entry (save that the owner said a flight, hotel or plan of the trip is cancelled, or on again) or record_facts with trip_id; plan arms check_in_window/arrival_logistics/watch; receipts take moment/wake_id (record_wake also accepts optional owner_asked for a watch), verify takes wakes, record_facts takes segments/source or flat carrier, number, origin, destination, origin_timezone, destination_timezone, scheduled_departure, scheduled_arrival, optional estimated_departure, estimated_arrival, terminal_departure, terminal_arrival, status. trip_import/record_facts may return next_step. trip_offer: action check or record with trip_id/offer_type and outcome for record; occurrence comes from an observer notice; record example: data={\"action\":\"record\",\"trip_id\":…,\"offer_type\":…,\"outcome\":\"accepted\",\"occurrence\":\"n_…\"} (occurrence at the top level of data, not in fields); check reserves by default (reserve false skips reservation); opted_out requires an explicit never request. setup actions: status (default), start, record, propose, applied, fresh_check, pause, decline; record accepts consent granted/declined for the look-around; after apply it preserves applied/checked status and flags pending_changes for the next /pa setup review, then propose and apply. propose with draft true saves deeper-answer summaries and keeps the interview in progress. applied takes readbacks with target plus skill/path as needed; PA reads back the files and computes hashes. capabilities takes no data and never proves authentication. context: kind plus trip_id/action_id/source_id/query and optional limit/offset; kind is optional with exactly one ID, except trip_id plus query; guide needs explicit kind. next_action: optional trip_id, loops_only, radar (with include_upcoming, offer_days, contracts; Chief of Staff notes unknown more than 14 days past review_at are counted in stale_recommendations instead of listed), limit/offset and at (evaluation time); radar records are commitments with fields radar_kind renewal|important_date|deadline, document, expires_on or event_date, lead_days, recurs yearly|none, source_ref, and for a renewal notice_days, auto_renews, cost {amount, currency, per month|year} and counterparty; a loop stays listed until fields.confirmation, and Kanban done alone gives loop_state done_unconfirmed. recipes: optional recipe_id R1-R8; trip_import: trip_id, ics_text, optional guide_text/timezone/title/source_url/complete; export: trip_id/output_dir and optional guarded overwrite for same-profile PA files; action_upsert: optional action_id/source_id/action_kind/occurrence, trip_id, fields; a source_id that is an existing trip ID also links the record to that trip (other source IDs never do: pass trip_id to link an errand to a trip). Transaction prepare/confirm/claim require action_id and summary; confirm also requires confirmation. action_prepare with enforcement_profile exact_action automatically registers a server-bound pending scope; action_cancel cancels that governed action. Action result requires action_id, outcome and proof; follow_through.replaces names the old booking action moved or cancelled by this readback. authorization_prepare records a generic exact-action envelope and hashes complete tool_args without retaining them; authorization_confirm requires action_id and explicit confirmation; authorization_status reads one action. event_upsert requires source_type/source_id/source_revision/projections and optional payload/occurred_at; each projection may declare freshness_seconds. projection_claim requires event_id/projection_key/claimed_by and optional lease_seconds/at. projection_result requires event_id/projection_key/claim_token/outcome and optional proof/at. reconcile optionally accepts event_id. freshness requires explicit at and optionally accepts event_id."}},
        "required": ["operation"],
        "allOf": [{
            "if": {"properties": {"operation": {"const": "projection_result"}}},
            "then": {"properties": {"data": {"properties": {
                "outcome": {"type": "string", "enum": ["confirmed", "failed", "unknown", "not_applicable"]}
            }}}},
            "else": {"if": {"properties": {"operation": {"const": "trip_offer"}}},
            "then": {"properties": {"data": {"properties": {
                "occurrence": {"type": "string", "pattern": "^n_[0-9a-f]{8}$"},
                "outcome": {"type": "string", "enum": ["offered", "accepted", "declined", "completed", "useful", "not_useful", "opted_out"]}
            }}}}, "else": {"if": {"properties": {"operation": {"const": "action_result"}}},
            "then": {"properties": {"data": {"properties": {
                "outcome": {"type": "string", "enum": ["confirmed", "failed", "unknown"]},
                "follow_through": FOLLOW_THROUGH_SCHEMA
            }, "allOf": [{"if": {"required": ["follow_through"]},
                           "then": {"required": ["outcome"], "properties": {"outcome": {"const": "confirmed"}}}}]}}}}}
        }]},
}

from .profile import SCHEMA as PROFILE_SCHEMA


def _registered_tool(shown):
    """The name the gateway sees. A Claude connection shows Hermes's tools as mcp__<name> or mcp__hermes__<name>; a registered name wins."""
    if isinstance(shown, str) and shown.startswith("mcp__"):
        try:
            from tools.registry import registry
            for name in (shown, shown.removeprefix("mcp__hermes__"), "mcp_" + shown.removeprefix("mcp__"), shown.removeprefix("mcp__")):
                if registry.get_entry(name):
                    return name
        except Exception:
            pass  # Outside Hermes, or an older one: keep the name as given.
    return shown


def _strip_profile_limits(schema):
    if isinstance(schema, dict):
        schema.pop("maxLength", None)
        schema.pop("maxItems", None)
        for child in schema.values():
            _strip_profile_limits(child)
    elif isinstance(schema, list):
        for child in schema:
            _strip_profile_limits(child)


PROFILE_DATA_SCHEMA = deepcopy(PROFILE_SCHEMA)
# Let PA return bounded shape and value hints; stored profile fields still use the strict schema.
PROFILE_DATA_SCHEMA.pop("additionalProperties")
for field in ("kind", "source", "category", "level"):
    values = PROFILE_SCHEMA["properties"][field]["enum"]
    PROFILE_DATA_SCHEMA["properties"][field] = {"type": "string", "description": "One of: " + ", ".join(values)}
_strip_profile_limits(PROFILE_DATA_SCHEMA)
SCHEMA["parameters"]["allOf"].append({
    "if": {"properties": {"operation": {"const": "profile"}}},
    "then": {"properties": {"data": PROFILE_DATA_SCHEMA}},
    "else": {"if": {"properties": {"operation": {"const": "expense"}}},
    "then": {"properties": {"data": EXPENSE_OP_SCHEMA}},
    "else": {"if": {"properties": {"operation": {"const": "invoice"}}},
    "then": {"required": ["data"], "properties": {"data": INVOICE_OP_SCHEMA}},
    "else": {"if": {"properties": {"operation": {"const": "finance"}}},
    "then": {"required": ["data"], "properties": {"data": FINANCE_OP_SCHEMA}},
    "else": {"if": {"properties": {"operation": {"const": "contacts"}}},
    "then": {"required": ["data"], "properties": {"data": CONTACTS_OP_SCHEMA}},
    "else": {"if": {"properties": {"operation": {"const": "minutes"}}},
    "then": {"required": ["data"], "properties": {"data": MINUTES_OP_SCHEMA}},
    "else": {"properties": {"data": {"properties": {
        "kind": {"enum": ["trip", "action", "source", "guide"]}, "source": {"enum": SOURCES}, "reason": {"enum": list(SKIPS)}
    }}}}}}}}},
})

SCHEMA["parameters"]["allOf"].append({
    "if": {"properties": {"operation": {"const": "recommendations"}}},
    "then": {"required": ["data"], "properties": {"data": RECOMMENDATIONS_OP_SCHEMA}},
})


def _call_with_supported_data(function, *args, data):
    parameters = inspect.signature(function).parameters
    supported = {
        key: value for key, value in data.items()
        if key in parameters and parameters[key].kind in {
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        }
    }
    return function(*args, **supported)


def _authorization_store(profile_root, ledger, runtime_scope):
    from .action_gateway import ActionAuthorizationStore

    scope = runtime_scope or {}
    store = scope.get("authorization_store")
    if store is not None:
        return store
    return ActionAuthorizationStore(ledger, Path(profile_root).expanduser().resolve().name)


def dispatch(profile_root, args, *, runtime_scope=None):
    seen = None
    for _ in range(4):
        try:
            return _dispatch(profile_root, args, runtime_scope=runtime_scope, seen=seen)
        except ChangedMeanwhile as changed:
            seen = seen or changed.seen  # Another step changed the row in between, and nothing was written: decide anew from what is there now.
    raise ValueError("nothing was changed: other steps keep changing this record. Read it again, then save what is still right.")


def _dispatch(profile_root, args, *, runtime_scope=None, seen=None):
    op, data = args.get("operation", "status"), args.get("data") or {}
    data = dict(json.loads(data) if isinstance(data, str) else data)
    if op not in OPERATIONS:
        raise ValueError("unknown PA operation")
    if op == "recipes":
        from .recipes import route
        return route(data["recipe_id"]) if data.get("recipe_id") else [route(f"R{i}") for i in range(1, 9)]
    if op == "capabilities":
        from .capabilities import discover
        return discover(profile_root=profile_root)
    if op == "contacts":
        from .contacts import dispatch as contacts_dispatch
        return contacts_dispatch(Ledger(profile_root, read_only=True), data)
    if op == "recommendations":
        from .recommendations import validate
        validate(data)  # Reject malformed writes before opening a writable ledger.
    read_only = (op == "recommendations" and data.get("preview", True) is True) or (op == "automations" and data.get("action") == "health") or (op == "minutes" and data.get("action") == "read")
    ledger = Ledger(profile_root, read_only=True) if read_only else Ledger(profile_root)
    if op == "recommendations":
        from .recommendations import dispatch as recommendations_dispatch
        return recommendations_dispatch(ledger, data)
    if op == "minutes":
        from .minutes import dispatch as minutes_dispatch
        return minutes_dispatch(ledger, data)
    if op == "invoice":
        from .invoices import dispatch as invoice_dispatch
        return invoice_dispatch(ledger, data)
    if op == "finance":
        from .finance import dispatch as finance_dispatch
        return finance_dispatch(ledger, data)
    if op == "expense":
        from .expenses import dispatch as expense_dispatch
        return expense_dispatch(ledger, data)
    if op == "evidence":
        from .evidence import dispatch as evidence_dispatch
        return evidence_dispatch(ledger, data)
    if op == "profile":
        from .profile import dispatch as profile_dispatch
        return profile_dispatch(ledger, data)
    if op == "browser_session":
        from .browserbase import browser_session
        scope = runtime_scope or {}
        return browser_session(ledger, data, opener=scope.get("browserbase_opener"), get_secret=scope.get("get_secret"))
    if op == "trip_watch_plan":
        from .trip_watch import dispatch as watch_dispatch, snapshot_settings
        data.pop("session_id", None)
        data.pop("_arm_epoch", None)
        data.pop("_carry", None)
        if (runtime_scope or {}).get("session_id"):
            data["session_id"] = runtime_scope["session_id"]
        result = watch_dispatch(ledger, data)
        if "observe_settings" in (runtime_scope or {}) and result.get("status") != "needs_input":
            snapshot_settings(ledger, runtime_scope["observe_settings"])
        return result
    if op == "trip_offer":
        from .concierge import dispatch as offer_dispatch
        return offer_dispatch(ledger, data)
    if op == "setup":
        from . import setup
        action = data.pop("action", "status")
        if action not in {"status", "start", "record", "propose", "applied", "fresh_check", "pause", "decline"}:
            raise ValueError("unknown setup action")
        if action in {"applied", "fresh_check"}:
            data["session_id"] = (runtime_scope or {}).get("session_id")
        if action in {"start", "record"}:
            from .modes import config_getter, cos_enabled
            # Essentials, core and profile interviews are available without Chief of Staff mode.
            section = data.get("section") if action == "start" else None
            if ((section or setup.state(ledger)["requested_section"]) == "chief_of_staff"
                    and not cos_enabled(config_getter(ledger.root))):
                raise ValueError("Chief of Staff mode is off; use /pa mode chief-of-staff on, "
                                 "then hermes gateway restart and a new session")
        return _call_with_supported_data(setup.state if action == "status" else getattr(setup, action), ledger, data=data)
    if op in {"authorization_prepare", "authorization_confirm", "authorization_cancel", "authorization_status"}:
        store = _authorization_store(profile_root, ledger, runtime_scope)
        if op == "authorization_prepare":
            at = data.pop("at", None)
            scope = runtime_scope or {}
            return store.prepare(
                data,
                session_id=scope.get("session_id"),
                task_id=scope.get("task_id"),
                at=at,
            )
        if op == "authorization_confirm":
            return store.confirm(data["action_id"], data["confirmation"], at=data.get("at"))
        if op == "authorization_cancel":
            return store.cancel(data["action_id"], at=data.get("at"))
        return store.get(data["action_id"])
    if op in {"event_upsert", "projection_claim", "projection_result", "reconcile", "freshness"}:
        from .state_loop import StateLoop
        loop = StateLoop(ledger)
        return _call_with_supported_data(getattr(loop, op), data=data)
    if op == "automations":
        from .automation_workflow import dispatch as automation_dispatch
        return automation_dispatch(ledger, data, get_config=(runtime_scope or {}).get("get_config"))
    if op == "context":
        from .context import retrieve
        return retrieve(ledger, data)
    if op == "next_action":
        from .context import next_actions
        return next_actions(ledger, data)
    if op == "disconnect":
        from .automation_workflow import preferences
        preferences(ledger, {"paused": True})
        return ledger.put("action", "pa:calendar-binding", {}, status="disconnected", remove=["calendar_id", "expected_account"])
    if op == "status":
        from .context import status_snapshot
        from .modes import config_getter, mode_status
        snapshot = status_snapshot(ledger, data)
        return {"plugin": "personal-assistant", "display_name": "Personal Assistant Plugin",
                "modes": mode_status((runtime_scope or {}).get("get_config") or config_getter(profile_root)),
                "operations": OPERATIONS, **snapshot,
                "commitment_status": "Read linked Hermes Kanban tasks for current commitment status.",
                "automation": "Installation enables no recurring jobs.",
                "capabilities": "Google, browser, messaging and credential availability require profile-specific verification."}
    if op == "trip_import":
        from .trips import import_trip
        # Content only: PA never opens a path the model names (read_file applies Hermes' denylist).
        if "ics_path" in data or "guide_path" in data:
            raise ValueError("trip_import takes file content, not paths: read the file with read_file "
                             "and pass ics_text (and guide_text)")
        ics_text = data.pop("ics_text", None)
        if not isinstance(ics_text, str) or not ics_text.strip():
            raise ValueError("trip_import requires ics_text, the calendar file's text")
        guide_text = data.pop("guide_text", None)
        if guide_text is not None:
            data["guide"] = str(guide_text)
        from .trip_watch import offer_hint
        result = _call_with_supported_data(import_trip, ledger, data={**data, "ics": ics_text.encode("utf-8")})
        hint = offer_hint(ledger, data["trip_id"])
        return {**result, "next_step": hint} if hint else result
    if op == "export":
        from .trips import export_trip
        return _call_with_supported_data(export_trip, ledger, data=data)
    if op == "action_upsert":
        supplied_id = data.pop("action_id", None)
        source_id, kind, occurrence = data.pop("source_id", None), data.pop("action_kind", None), data.pop("occurrence", None)
        if not supplied_id and source_id is not None:
            missing = [name for name, value in (("action_kind", kind), ("occurrence", occurrence))
                       if value is None or str(value) == ""]
            if missing:
                raise ValueError("action_upsert with source_id also needs " + " and ".join(missing) +
                                 " (the stable id is built from source_id, action_kind and occurrence); "
                                 "or pass action_id instead")
        identity = supplied_id or ledger.action_id(source_id, kind, occurrence)
        if data.get("action_type") == "browser_session" or str(identity).startswith("pa:browser-session:"):
            raise ValueError("browser_session records are lifecycle-owned")
        if data.get("action_type") in {"preference", "person", "sop", "trust"} or str(identity).split(":", 1)[0] in {"pref", "person", "sop", "trust"}:
            raise ValueError("profile records are written with operation profile")
        existing = ledger.get("action", identity)
        if invoice_guarded(identity, data.get("action_type"), existing, bookkeeping=True):
            raise ValueError("invoice records are written with operation invoice")
        if data.get("action_type") == "balance" or str(identity).startswith("balance:") or (existing and existing["action_type"] == "balance"):
            raise ValueError("balance records are written with operation finance")
        if data.get("action_type") == "expense" or str(identity).startswith("expense:") or str(identity).endswith(":expense") or (existing and existing["action_type"] == "expense"):
            raise ValueError("expense records are written with operation expense or follow_through.expense")
        if data.get("action_type") in EVIDENCE_TYPES or str(identity).startswith(EVIDENCE_PREFIXES) or (existing and existing["action_type"] in EVIDENCE_TYPES):
            raise ValueError("evidence records are written with operation evidence")
        from .context import loop_fields
        fields = data.pop("fields", {})
        prior = (existing or {}).get("fields", {})
        if prior.get("desk") is True:
            locked = {"loop_kind", "counterparty", "deliverable", "trigger", "chase_at", "done_when",
                      "proof_kind", "status", "confirmation", "loop_cancelled", "parked", "history",
                      "desk", "next_actor", "wake", "wake_request", "last_wake", "rung", "blocked_by", "derived_fields", "source_record_id"}
            if (not isinstance(fields, dict)
                    or any(fields[key] != prior.get(key) for key in locked & fields.keys())
                    or locked.intersection(data.get("remove") or ())
                    or "invalidate" in data
                    or any(key in data and data[key] != existing[key] for key in ("status", "action_type"))):
                raise ValueError("use pa_desk")
            fields = {key: value for key, value in fields.items() if key not in locked}
            data.pop("status", None)
            data.pop("action_type", None)
        elif isinstance(fields, dict) and fields.get("desk") is True:
            raise ValueError("use pa_desk")
        fields = loop_fields(fields)
        columns = {"remove", "invalidate", "title", "status", "action_type", "trip_id", "provider"}
        if existing and existing["action_type"] == "transaction" and not columns & set(data):
            return ledger.put_loop_bookkeeping(identity, fields)  # Refuses anything but loop bookkeeping fields.
        if ("trip_id" not in data and isinstance(source_id, str) and source_id
                and (not existing or not existing.get("trip_id") or existing["trip_id"] == source_id)
                and ledger.get("trip", source_id)):
            data["trip_id"] = source_id
        # A link must name a stored trip; booking follow-through later refuses any other (#276).
        if data.get("trip_id") is not None and (not isinstance(data["trip_id"], str) or not ledger.get("trip", data["trip_id"])):
            raise ValueError("trip_id must name an existing trip")
        from . import booking_follow_through as bft
        from .booking_follow_through import ALREADY_RUNG, BOOKING_OFF, NO_USE, TOO_LATE, _close, _instant, _rang, _rings, _to_spare, as_it_rang, closed_early, for_departure, keeps_alarm, knows_departure, meant_for, moves_reminder, net, nothing_set, once_more, outdated, problem_with, reminder_wake, repeats, rung, same_instant, snoozed, still_to_tell, times_before, told_now, unserved, with_wake
        booked = ((existing or {}).get("fields") or {}).get("reminder_kind") == "booking"
        doubted, put_off_done, unrung = "", False, ""

        def save(fields):
            """Writes what was decided here. For a booking reminder only while it is still the one that it was decided from."""
            return _call_with_supported_data(ledger.put, "action", identity, fields, *([existing] if booked else []), data=data)
        if booked or fields.get("reminder_kind") == "booking":
            fields = {key: value for key, value in fields.items() if key not in ("for_departure", "readback", "after_departure", "rang_for", "rang_due", "snoozed", "left_out", "told_for", "was_due", "rings", "lead", "waived", "no_wake")}  # PA's own notes.
        if booked and seen:  # Another step was faster. What this one decided from isn't there any more.
            if data.get("status") == "pending" and existing["status"] != "pending" and (existing["status"] == "cancelled" or seen["status"] == "pending"):
                raise ValueError(f"nothing was changed. Another step has just set this reminder to {existing['status']}. If the owner wants no alarm, leave it like that. "
                                 "Otherwise read it again, and save it once more with what is right now.")
            if data.get("status") == "dismissed" and existing["status"] == "pending" and not same_instant(existing["fields"].get("due_at"), seen["fields"].get("due_at")):
                raise ValueError(f"nothing was changed. Another step has just set this reminder to ring at {existing['fields'].get('due_at')}, so it isn't done: leave it pending, unless the owner wants no alarm.")
        if booked and data.get("status") == "dismissed" and existing["status"] == "cancelled":
            # The owner, or the news that the booking is off, was faster than the one that closes it.
            return {**existing, "next_step": "This reminder went off with its booking and stays like that. " + problem_with(ledger, existing) if existing["fields"].get("auto_off") else
                    "This reminder is switched off and stays off. Set no alarm for it unless the owner asks for one."}
        if booked:
            if data.get("status") == "dismissed" == existing["status"]:
                fields.pop("due_at", None)  # Closed twice: PA may have put back the time of the first ring, so this one isn't a new time.
            if isinstance(fields.get("due_at"), str) and same_instant(fields["due_at"], existing["fields"].get("due_at")):
                fields = {**fields, "due_at": existing["fields"]["due_at"]}  # "Z" and "+00:00" are one time, not a new one.
            if data.get("status", "pending") == "pending" and moves_reminder(existing, fields) and (kept := keeps_alarm(ledger, existing, fields["due_at"])):
                row = save({**{key: value for key, value in fields.items() if key != "due_at"}, **kept[0]})
                # What is still open about the alarm that stays, or else its wake: PA can't know whether it was ever set.
                more = {} if not kept[2] else {"next_step": problem} if (problem := outdated(ledger, row)) else with_wake(row, reminder_wake(identity, row["fields"]["due_at"]), back=True)
                return {**row, **more, "next_step": " ".join(filter(None, [kept[1], more.get("next_step"), still_to_tell(ledger, row, but=kept[0].get("told_for", [])[-1:])]))}
            if isinstance(fields.get("due_at"), str) and not (data.get("status") in {"dismissed", "completed", "cancelled"} and fields["due_at"] == existing["fields"].get("due_at")):
                doubted = outdated(ledger, existing) if fields["due_at"] == existing["fields"].get("due_at") and existing["status"] == "pending" else ""
                if doubted.startswith(TOO_LATE):
                    fields["after_departure"] = True  # Saved a second time after PA said so: it is meant.
                elif fields["due_at"] != existing["fields"].get("due_at"):
                    data["remove"] = [*(data.get("remove") or []), "after_departure"]
                base, put_off, changed = existing, existing["fields"].get("snoozed"), fields["due_at"] != existing["fields"].get("due_at")
                rang = as_it_rang(existing) if changed else None
                if rang and (put_off or snoozed(ledger, rang, fields["due_at"]) is not None):
                    # Put off once already, or put off after it was set for the later departure: decide anew from when it really rang.
                    base, fields["rang_for"] = rang, rang["fields"]["rang_for"]
                again = snoozed(ledger, base, fields["due_at"])
                if again is not None:
                    fields["snoozed"] = base["fields"]["for_departure"][0]
                elif changed:
                    data["remove"] = [*(data.get("remove") or []), "snoozed"]
                told = [at for at in base["fields"]["told_for"]] if isinstance(base["fields"].get("told_for"), list) else []
                if changed and (left := once_more(ledger, base)):
                    far = lambda at: abs(dt.datetime.fromisoformat(at) - left) > dt.timedelta(minutes=15)
                    again, told = [*filter(far, base["fields"].get("rang_for") or [])], [*filter(far, told)]
                if told != (base["fields"].get("told_for") or []):
                    fields["told_for"] = told
                if again is not None or changed and told:  # What the owner was only told about is no ring, also if it was kept as one when the reminder was closed.
                    fields["rang_for"] = [at for at in (base["fields"].get("rang_for") or [] if again is None else again) if at not in told]
                if meant := for_departure(ledger, {**base, "fields": {**base["fields"], **{key: fields[key] for key in ("rang_for", "told_for") if key in fields}}}):
                    fields["for_departure"] = meant
                elif changed and not existing["fields"].get("rang_for"):
                    data["remove"] = [*(data.get("remove") or []), "for_departure"]
                if changed:
                    data["remove"] = [*(data.get("remove") or []), "waived"]
                    due, meant = _instant(fields["due_at"]), meant_for(fields)
                    usual = _to_spare(existing["fields"])
                    if again is None and meant and not _close(meant, _rang(existing["fields"])) and isinstance(due, dt.datetime) and due < meant and (not usual or meant - usual > bft._now() and abs(meant - due - usual) > dt.timedelta(minutes=10 if _rang(existing["fields"]) else 0)):
                        fields["lead"] = round((meant - due).total_seconds() / 60)  # The owner's own time to spare, unless only the late news made it shorter.
            closes = data.get("status") == "dismissed" and existing["status"] == "pending"
            asked = closes and outdated(ledger, existing).startswith((ALREADY_RUNG, NO_USE))  # Closed because PA asked for it, also at its own time: no new ring, and not given up.
            told = existing["fields"]["told_for"] if closes and not asked and not closed_early(existing) and isinstance(existing["fields"].get("told_for"), list) else []
            if closes:
                fields["rings"] = [at.isoformat() for at in _rings(existing)][-10:]
            if closes and not asked and not closed_early(existing):
                fields["rings"].append(existing["fields"].get("due_at"))
                if told:  # With an alarm that rings the owner hears every time that is open, so nobody has to be told any more.
                    fields["told_for"] = []
            if asked:
                if rang := as_it_rang({**existing, "fields": {key: value for key, value in existing["fields"].items() if key != "snoozed"}}):  # If the flight moves again, what counts is when it last rang.
                    fields.update({key: rang["fields"][key] for key in ("for_departure", "due_at", "rang_for")})
            elif data.get("status") == "dismissed" and existing["status"] == "pending" and (repeats(existing) or closed_early(existing)) and (rang := as_it_rang(existing)):
                # The repeat has rung or isn't wanted any more. Either way it was for the departure it had rung for before, so a later one still has no alarm.
                # The same if the later alarm itself is closed before it rings: only "cancelled" says that the owner wants none.
                fields.update({key: rang["fields"][key] for key in ("for_departure", "due_at")}, rang_for=[*(at for at in told if at not in rang["fields"]["rang_for"]), *rang["fields"]["rang_for"]])
                data["remove"], put_off_done = [*(data.get("remove") or []), "snoozed"], True
            elif rang := rung(ringing := knows_departure(ledger, existing), data.get("status")):
                fields.update(rang_for=[*(at for at in told if at not in rang), *rang], rang_due=existing["fields"]["due_at"], for_departure=ringing["fields"]["for_departure"])
                data["remove"] = [*(data.get("remove") or []), "snoozed"]
            elif closes and closed_early(existing) and not outdated(ledger, existing):
                # Said once. The departures that are open now count as settled by that, another one doesn't.
                fields["waived"] = [at.astimezone(dt.timezone.utc).isoformat() for at, _ in unserved(ledger, {**existing, "status": "dismissed"})[0]]
                unrung = (f"This reminder was still set for {existing['fields']['due_at']} and hasn't rung: now nothing rings for it. If the owner wants none, that's all. If it was only moved to that time while it was ringing, save it again with that due_at and status pending, "
                          "and pass the wakes it returns to pulse.")
            before = existing["fields"].get("auto_off")
            if data.get("status") == "cancelled" and fields.get("auto_off") is not False and (before or existing["status"] == "pending") and outdated(ledger, existing) == BOOKING_OFF:
                fields = {**fields, "auto_off": True}  # It goes off with its booking, unless the caller says that the owner wants it off for good.
            elif before and "auto_off" not in fields:  # Whatever the owner says now counts.
                data["remove"] = [*(data.get("remove") or []), "auto_off"]
            if existing["fields"].get("left_out") and (data.get("status") == "pending" or "auto_off" not in fields):
                data["remove"] = [*(data.get("remove") or []), "left_out"]  # In use again, or said anew.

        def armable(row, wake, back=False, before=False):
            """A saved reminder with its wake, or with what has to be settled before it is armed."""
            problem = outdated(ledger, row) if row["status"] == "pending" else ""
            if (held := row["fields"].get("due_at") if problem else None) != row["fields"].get("no_wake"):
                try:  # So that the alarm isn't forgotten once the doubt is gone.
                    row = ledger.put("action", identity, {"no_wake": held} if held else {}, row, remove=() if held else ["no_wake"])
                except ChangedMeanwhile:
                    pass
            armed = {**row, "next_step": problem} if problem else with_wake(row, wake, back, before)
            return {**armed, "next_step": f"{armed['next_step']} {more}"} if "next_step" in armed and (more := " ".join(filter(None, ["" if problem else net(ledger, row), still_to_tell(ledger, row)]))) else armed

        if moves_reminder(existing, fields) and not put_off_done:
            wake = reminder_wake(identity, fields["due_at"])  # Refuses a time without an offset before anything is written.
            if existing["status"] != "cancelled":  # A reminder of a cancelled booking comes back only when asked for.
                data.setdefault("status", "pending")
            if data.get("status", existing["status"]) == "pending" and outdated(ledger, existing) == BOOKING_OFF:
                raise ValueError("nothing was changed. " + BOOKING_OFF)  # Saved without an alarm, it would stay silent once the booking is on again.
            if not wake and booked and (meant := meant_for(fields)) and data.get("status") == "pending":  # Nothing can ring at a time that has passed: the owner is told now.
                before = fields["told_for"] if isinstance(fields.get("told_for"), list) else existing["fields"]["told_for"] if isinstance(existing["fields"].get("told_for"), list) else []
                fields["told_for"] = [*(at for at in before if at != meant.isoformat()), meant.isoformat()]
            elif wake and booked and (meant := meant_for(fields)) and isinstance(told := fields.get("told_for", existing["fields"].get("told_for")), list) and told:  # An alarm is set for it after all.
                fields["told_for"] = [at for at in told if not (isinstance(_instant(at), dt.datetime) and _close(_instant(at), [meant]))]
            earlier = times_before(existing["fields"])
            return armable(save({**fields, "was_due": earlier}), wake, before=any(same_instant(at, fields["due_at"]) for at in earlier))
        if doubted and doubted != BOOKING_OFF and data.get("status", "pending") == "pending":  # The same time, confirmed: it may have no alarm yet.
            return armable(save(fields), reminder_wake(identity, fields["due_at"]))
        if booked and existing["fields"].get("due_at") and existing["status"] != "pending" and data.get("status") == "pending":
            if (problem := outdated(ledger, existing)) and ("due_at" not in fields or problem == BOOKING_OFF):
                raise ValueError("nothing was changed. " + problem)
            wake = reminder_wake(identity, existing["fields"]["due_at"])
            return armable(save(fields), wake, back=True)
        if booked and "due_at" in fields and existing["status"] == "pending" == data.get("status"):  # The same time once more: the answer with its wake may have been lost.
            return armable(save(fields), reminder_wake(identity, fields["due_at"]), back=True)
        if booked and data.get("status") == "dismissed":  # One write: what the owner is told about now is noted with it.
            after = {key: value for key, value in {**existing["fields"], **fields}.items() if key not in (data.get("remove") or [])}
            if told := told_now(ledger, {**existing, "status": "dismissed", "fields": after}):
                fields["told_for"] = told
        row = save(fields)
        said = " ".join(filter(None, [still_to_tell(ledger, row), nothing_set(ledger, row) or unrung])) if booked and data.get("status") and row["status"] != "pending" else ""
        return {**row, "next_step": said} if said else row
    identity = data.pop("action_id")
    if str(identity).startswith("pa:browser-session:"):  # Every remaining op here mutates the action row.
        raise ValueError("browser_session records are lifecycle-owned")
    if str(identity).split(":", 1)[0] in {"pref", "person", "sop", "trust"}:
        raise ValueError("profile records are written with operation profile")
    existing = ledger.get("action", identity)
    if invoice_guarded(identity, data.get("action_type"), existing):
        raise ValueError("invoice records are written with operation invoice")
    if data.get("action_type") == "balance" or str(identity).startswith("balance:") or (existing and existing["action_type"] == "balance"):
        raise ValueError("balance records are written with operation finance")
    if data.get("action_type") == "expense" or str(identity).startswith("expense:") or str(identity).endswith(":expense") or (existing and existing["action_type"] == "expense"):
        raise ValueError("expense records are written with operation expense or follow_through.expense")
    if str(identity).startswith(EVIDENCE_PREFIXES) or (existing and existing["action_type"] in EVIDENCE_TYPES):
        raise ValueError("evidence records are written with operation evidence")
    if op == "action_cancel":
        action = ledger.get("action", identity)
        if not action or action["fields"].get("enforcement_profile") != "exact_action":
            raise ValueError("only approval-governed actions support action_cancel")
        store = _authorization_store(profile_root, ledger, runtime_scope)
        store.cancel_governed(identity, at=data.get("at"))
        return ledger.get("action", identity)
    if op == "action_prepare":
        if existing and existing["fields"].get("desk") is True:
            raise ValueError("desk rows close through pa_desk")
        trip_id = data.get("trip_id")
        # The link must name a stored trip: booking follow-through later refuses any other (#273).
        if trip_id is not None and (not isinstance(trip_id, str) or not ledger.get("trip", trip_id)):
            raise ValueError("trip_id must name an existing trip")
        enforcement_profile = data.pop("enforcement_profile", None)
        if enforcement_profile is None:
            return ledger.prepare(identity, data["summary"], trip_id=trip_id)
        if enforcement_profile != "exact_action":
            raise ValueError("unsupported action enforcement profile")
        missing = [key for key in GOVERNED_PREPARE_KEYS if key not in data]
        if missing:
            raise ValueError("governed action_prepare is missing: " + ", ".join(missing))
        data["tool_name"] = _registered_tool(data["tool_name"])
        scope = runtime_scope or {}
        store = _authorization_store(profile_root, ledger, runtime_scope)
        envelope = {
            "protocol": "pa.action-authorization/v1",
            "action_id": identity,
            "action_revision": data["action_revision"],
            "workflow_id": data["workflow_id"],
            "workflow_revision": data["workflow_revision"],
            "tool_name": data["tool_name"],
            "tool_args": data["tool_args"],
            "semantic_target": data["semantic_target"],
            "reliability_profile": "exact",
            "risk_class": data.get("risk_class", "external_write"),
            "authority": data.get("authority", {
                "mode": "exact_confirmation",
                "subject": "server_bound_pa_action",
                "scope_digest": "pa-action:" + identity,
            }),
            "source_revision": data["action_revision"],
            "fresh_until": data["fresh_until"],
            "execution_budget": data["execution_budget"],
            "required_pre_action_projections": data["required_pre_action_projections"],
            "preconditions": data["preconditions"],
            "expected_readback": data["expected_readback"],
        }
        authorization = store.prepare_governed(
            envelope,
            session_id=scope.get("session_id"),
            task_id=scope.get("task_id"),
            at=data.get("at"),
        )
        target = authorization["envelope"]["semantic_target"]
        governed = {
            "enforcement_profile": "exact_action",
            "action_revision": data["action_revision"],
            "workflow_id": data["workflow_id"],
            "workflow_revision": data["workflow_revision"],
            "tool_name": data["tool_name"],
            "semantic_target_digest": target["value_digest"],
            "args_digest": authorization["args_digest"],
            "fresh_until": authorization["fresh_until"],
            "execution_budget": authorization["execution_budget"],
            "expected_readback": data["expected_readback"],
            "gateway_scope_ref": authorization["action_id"],
        }
        return ledger.prepare(identity, data["summary"], governed=governed, trip_id=trip_id)
    if op == "action_confirm":
        action = ledger.get("action", identity)
        if action and action["fields"].get("enforcement_profile") == "exact_action":
            scope = runtime_scope or {}
            store = _authorization_store(profile_root, ledger, runtime_scope)
            store.confirm_governed(
                identity,
                stable_id(data["summary"]),
                data["confirmation"],
                at=data.get("at"),
                session_id=scope.get("session_id"),
                task_id=scope.get("task_id"),
            )
            return ledger.get("action", identity)
        return ledger.confirm(identity, data["summary"], data["confirmation"])
    if op == "action_claim":
        return ledger.claim_submission(identity, data["summary"])
    return ledger.result(identity, data["outcome"], data.get("proof"), follow_through=data.get("follow_through"))
