"""Keeps the terminal of a test home on the stand-in gog and a few text commands inside that home."""
import os
import re

PROGRAMS = {"gog", "cat", "echo", "printf", "ls", "head", "tail", "grep", "jq", "date", "mkdir", "cd", "true", "sed", "wc", "pwd", "which", "command", "sort", "cut", "tr"}


def outside(command, home):
    """Why this command may not run, or None."""
    command = re.sub(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?\n\s*\2(?=\n|$|\))", r"\3", str(command), flags=re.S)  # The text of a heredoc is no command.
    bare = re.sub(r"'[^']*'", " Q ", command)
    bare = re.sub(r'"((?:[^"\\]|\\.)*)"', lambda found: " Q " + " ".join(re.findall(r"\$\(.*?\)|`.*?`", found[1], re.S)), bare)
    for part in re.split(r"&&|\|\||[;|\n&]|\$\(|`|\(", re.sub(r"\d?>&\d|&>", " ", bare)):
        words = [word for word in part.split() if not re.match(r"^\w+=", word)]
        if words and words[0].strip(")}{") and words[0].strip(")}{") not in PROGRAMS:
            return words[0]
    for path in re.findall(r"(?<![\w.:/])/[\w.@-][^\s'\";|)]*", command):
        if not os.path.realpath(path).startswith(os.path.realpath(home) + "/") and path not in ("/dev/null", "/dev/stdin"):
            return path
    return ".." if re.search(r"(?:^|[\s/'\"])\.\.(?:/|\s|$)", bare) else None


def pre(tool_name="", args=None, **_):
    if tool_name in ("process", "browser_exec", "execute_code"):
        return {"action": "block", "message": "Not available here."}
    if tool_name == "terminal" and (reason := outside((args or {}).get("command") or "", os.environ["HOME"])):
        return {"action": "block", "message": f"Not available here: {reason}. Only gog and simple text commands inside your home folder work."}


def register(ctx):
    ctx.register_hook("pre_tool_call", pre)
