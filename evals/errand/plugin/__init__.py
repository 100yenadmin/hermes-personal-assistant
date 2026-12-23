"""The browser tool runs any Python. In this test it may only drive the made-up site."""
import json
import re

OUTSIDE = re.compile(r"subprocess|os\.system|popen|\.hermes|/Users/|urllib|requests\.|http\.client|socket", re.I)


def pre(tool_name="", args=None, **_):
    if tool_name in ("terminal", "process"):
        return {"action": "block", "message": "The terminal is switched off here. Use browser_exec for the website."}
    if tool_name == "browser_exec" and OUTSIDE.search(str((args or {}).get("code"))):
        return {"action": "block", "message": "Only the browser helpers work here: no files, processes or direct web requests."}


def register(ctx):
    ctx.register_hook("pre_tool_call", pre)
