"""Offers the current World's tools to Hermes. Enabled only in throwaway test homes."""
import json

from evals.days import world


def register(ctx):
    for name, (description, properties, required) in world.TOOLS.items():
        handler = lambda args, _name=name, **_: json.dumps(world.CURRENT.call(_name, args or {}), ensure_ascii=False)
        if name == "pulse":
            handler.wake_status = lambda ids: world.CURRENT.wake_status(ids)  # What HeartBeat offers other plugins.
        ctx.register_tool(name=name, toolset="days_world", schema={
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}},
            handler=handler)
