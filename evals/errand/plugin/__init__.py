"""The browser tool runs any Python. In this test it may only drive the made-up site."""
import ast

IMPORTS = {"time", "datetime", "json", "re", "math", "html", "zoneinfo"}
# http_get doesn't go through the browser, so the browser's address rules don't hold for it. The others touch files or other browsers.
BANNED = {"os", "sys", "urllib", "Path", "subprocess", "shutil", "socket", "importlib", "builtins",  # The tool has some of these loaded already.
          "auth", "ipc", "paths", "recorder", "telemetry", "webbrowser", "asyncio", "run_update", "start_remote_daemon",
          "sync_local_profile", "list_local_profiles", "list_cloud_profiles",
          "http_get", "upload_file", "use_browser", "list_browsers", "solve_captcha", "open", "exec", "eval", "compile", "getattr", "globals", "vars", "breakpoint", "input"}
SAY = "Only the browser helpers and plain modules such as time, json and re work here: no files, processes, other browsers or direct web requests."


def outside(code):
    """Whether this code reaches for something other than the page."""
    try:
        nodes = list(ast.walk(ast.parse(str(code))))
    except SyntaxError:
        return False  # It fails by itself.
    for node in nodes:
        if isinstance(node, ast.Import) and any(name.name.split(".")[0] not in IMPORTS for name in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and (node.level or str(node.module).split(".")[0] not in IMPORTS):
            return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "file:" in node.value.lower():
            return True
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
        if name in BANNED - {"compile"} or name == "compile" and isinstance(node, ast.Name) or name.startswith("__"):
            return True
    return False


def pre(tool_name="", args=None, **_):
    if tool_name in ("terminal", "process"):
        return {"action": "block", "message": "The terminal is switched off here. Use browser_exec for the website."}
    if tool_name == "browser_exec" and outside((args or {}).get("code") or ""):
        return {"action": "block", "message": SAY}


def register(ctx):
    ctx.register_hook("pre_tool_call", pre)
