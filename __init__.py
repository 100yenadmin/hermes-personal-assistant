"""Native Hermes entry point; installation registers capabilities but starts no jobs."""
from pathlib import Path
import json
import logging
import threading
import time


logger = logging.getLogger(__name__)
LEDGER_RETRY_SECONDS = 300  # A locked ledger costs ten seconds per try, so host tools don't each try again.


def _input_error(operation, allowed_operations, exc):
    if operation not in allowed_operations:
        operation = "unknown"
    logger.warning("PA operation %s rejected: %s", operation, type(exc).__name__)
    return json.dumps({"error": str(exc)[:700]}, ensure_ascii=False)


def _skill_metadata(path):
    """Read only YAML frontmatter so discovery stays lazy."""
    with path.open(encoding="utf-8") as handle:
        text = handle.read(8192)
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        return {}, ""
    header = text.split("\n---\n", 1)[0][4:]
    try:
        from .personal_assistant import yaml_compat as yaml
        frontmatter = yaml.safe_load(header) or {}
    except Exception:
        frontmatter = {}
        for line in header.splitlines():
            if line and not line[0].isspace() and ":" in line:
                key, value = line.split(":", 1)
                frontmatter[key.strip()] = value.strip().strip("\"'")
    return frontmatter, str(frontmatter.get("description", ""))


def register(ctx):
    from .personal_assistant.entry import dispatch, OPERATIONS, SCHEMA
    from .personal_assistant.action_gateway import GatewayPolicy
    from .personal_assistant.native_gateway_runtime import (
        NativeActionAuthorizationStore,
        NativeGateway,
    )
    from .personal_assistant.scope_record import ScopeRecord
    from .personal_assistant.state import Ledger, ledger_path
    from .personal_assistant.conversation_delivery import register_if_enabled
    from .personal_assistant.modes import cos_enabled
    from .personal_assistant.schema_compat import HAS_JSONSCHEMA

    if not HAS_JSONSCHEMA:
        logger.warning("jsonschema is unavailable; schema-validated PA actions require Hermes' mcp or all extra.")

    get_config = getattr(ctx, "get_config", lambda key, default: default)
    chief_of_staff = cos_enabled(get_config)

    # Resolved at register() time so each profile binds its own ledger.
    from hermes_constants import get_hermes_home
    root = Path(get_hermes_home()).resolve()
    policy_path = Path(__file__).parent / "config" / "pa-action-gateway-policy.example.json"
    policy = GatewayPolicy.load(policy_path)
    gateway_lock = threading.RLock()
    gateway = None
    record = ScopeRecord(ledger_path(root))
    ledger_failed_at = None

    def runtime_gateway():
        nonlocal gateway, ledger_failed_at
        with gateway_lock:
            if gateway is None:
                try:
                    store = NativeActionAuthorizationStore(Ledger(root), root.name)
                except Exception:
                    ledger_failed_at = time.monotonic()
                    raise
                gateway = NativeGateway(store, policy)
            return gateway

    def handle(args, **kwargs):
        active_gateway = runtime_gateway()
        runtime_scope = {
            "session_id": kwargs.get("session_id"),
            "task_id": kwargs.get("task_id"),
            "observe_settings": get_config("observe", {}) if callable(get_config) else {},
            "get_config": get_config,
            "authorization_store": active_gateway.store,
        }
        try:
            result = dispatch(root, args, runtime_scope=runtime_scope)
        except ValueError as exc:
            return _input_error(args.get("operation", "status"), OPERATIONS, exc)
        return json.dumps(result, ensure_ascii=False)

    ctx.register_tool(name="pa", toolset="personal_assistant", schema=SCHEMA,
                      handler=handle, description=SCHEMA["description"])

    from .personal_assistant import desk

    def handle_desk(args, **kwargs):
        config = get_config("desk", {}) if callable(get_config) else {}
        if not isinstance(config, dict) or config.get("enabled") is not True:
            return json.dumps(desk.error("enabled", "set desk.enabled to true to use pa_desk"))
        return json.dumps(desk.dispatch(root, args, config=config), ensure_ascii=False)

    ctx.register_tool(name="pa_desk", toolset="personal_assistant", schema=desk.SCHEMA,
                      handler=handle_desk, description=desk.SCHEMA["description"])

    from .personal_assistant.calls import dispatch as call_dispatch, SCHEMA as CALL_SCHEMA
    call_actions = CALL_SCHEMA["parameters"]["properties"]["action"]["enum"]

    def handle_call(args, **kwargs):
        get_calls_config = getattr(ctx, "get_config", None)
        config = get_calls_config("calls", {}) if callable(get_calls_config) else {}
        try:
            result = call_dispatch(root, args, config=config, session_id=kwargs.get("session_id"))
        except ValueError as exc:
            return _input_error(args.get("action"), call_actions, exc)
        return json.dumps(result, ensure_ascii=False)

    ctx.register_tool(name="pa_call", toolset="personal_assistant", schema=CALL_SCHEMA,
                      handler=handle_call, description=CALL_SCHEMA["description"])

    def enforce_action_authorization(tool_name, args, **kwargs):
        # Read-only diagnostics never need PA state, so they are classified before
        # the ledger is touched and stay usable when durable state is broken.
        if NativeGateway.is_diagnostic_call(policy, tool_name, args):
            return None
        def ungoverned():
            return NativeGateway.passes_without_state(policy, record, tool_name, args, kwargs.get("session_id"), kwargs.get("task_id"))

        def passes_for_now():
            return gateway is None and ledger_failed_at is not None and time.monotonic() - ledger_failed_at < LEDGER_RETRY_SECONDS and ungoverned()

        if passes_for_now():
            return None
        try:
            with gateway_lock:
                if passes_for_now():  # Another call just tried, while this one waited.
                    return None
                active_gateway = runtime_gateway()
        except Exception as exc:
            # A call that would be blocked always tries again, so PA heals itself
            # once storage is readable; the host's other tools try now and then.
            if ungoverned():
                logger.warning("PA's ledger can't be opened (%s); PA's own and governed calls stay blocked, other tools pass",
                               NativeGateway.state_failure_kind(exc))
                return None
            return NativeGateway.state_unavailable_block(tool_name, exc, scopes_known=record.read() is not None)
        try:
            return active_gateway.evaluate({
                "hook_event_name": "pre_tool_call",
                "tool_name": tool_name,
                "tool_input": args,
                "session_id": kwargs.get("session_id"),
                "task_id": kwargs.get("task_id"),
            })
        except Exception as exc:
            return NativeGateway.internal_block(tool_name, "EVALUATION", exc)

    from .personal_assistant import send_button

    def before_tool_call(tool_name, args, **kwargs):
        # A block stands; what is allowed may still need the owner's press.
        return enforce_action_authorization(tool_name, args, **kwargs) or (
            send_button.ask(tool_name, args, get_config) if callable(get_config) else None)

    ctx.register_hook("pre_tool_call", before_tool_call)
    from .personal_assistant.commands import make_pa_command
    from .personal_assistant.onboarding_hook import make_pre_llm_call
    register_command = getattr(ctx, "register_command", None)
    if callable(register_command):
        register_command("pa", make_pa_command(root, get_config, getattr(ctx, "set_config", None)), description="Personal Assistant: guided setup, modes and status",
                         args_hint="setup | setup review | status | mode | help")
    get_config = getattr(ctx, "get_config", None)
    ctx.register_hook("pre_llm_call", make_pre_llm_call(
        root, lambda key, default: get_config(key, default) if callable(get_config) else default,
        chief_of_staff=chief_of_staff))
    register_if_enabled(ctx)
    from .personal_assistant.desk_hooks import register_desk_hooks
    register_desk_hooks(ctx, root, lambda key, default: get_config(key, default) if callable(get_config) else default)
    for path in sorted((Path(__file__).parent / "skills").rglob("SKILL.md")):
        frontmatter, description = _skill_metadata(path)
        metadata = frontmatter.get("metadata") or {}
        hermes = metadata.get("hermes") if isinstance(metadata, dict) else None
        if isinstance(hermes, dict) and hermes.get("pa_mode") == "chief_of_staff" and not chief_of_staff:
            continue
        ctx.register_skill(path.parent.name, path, description=description, frontmatter=frontmatter)
