"""Off by default: Hermes shows the owner a card before a command reaches other people in their name. Only a press lets it run."""
import re
import shlex
import uuid

SEPARATOR = re.compile(r"[;&|()\n]+")
TAKES_VALUE = {"-a", "--account", "--client", "--home", "--access-token", "--enable-commands", "--enable-commands-exact", "--disable-commands", "--select", "--fields", "--color"}
HARMLESS = {"-n", "--dry-run", "-h", "--help", "--version", "--readonly", "--gmail-no-send"}
GROUP = {"mail": "gmail", "email": "gmail", "cal": "calendar", "drv": "drive", "doc": "docs", "sheet": "sheets", "slide": "slides"}
READS = {"", "list", "ls", "get", "info", "show", "search", "find", "query"}
MAIL = {"send", "reply", "reply-all", "replyall", "forward", "fwd", "autoreply"}
# The command doesn't say whether the event has guests, so a removal or a move to another calendar always asks.
EVENT = {"respond", "rsvp", "reply", "propose-time", "delete", "rm", "del", "remove", "move", "transfer"}
SHOWN = ("to", "cc", "bcc", "attendees", "add-attendee", "email", "role", "subject", "summary", "from", "status", "comment", "body", "body-file", "body-html-file", "attach")


def _words(command, code=False):
    try:
        if code:
            raise ValueError
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
        lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
        return list(lexer)
    except ValueError:  # Code, or an open quote, as in a here-document.
        return re.findall(r"[^\s'\"`,;|&()\[\]]+|[;&|()\n]+", command)


def _flags(words):
    flags = {}
    for i, word in enumerate(words):
        if word.startswith("--"):
            name, equals, value = word[2:].partition("=")
            flags.setdefault(name, []).append(value if equals else words[i + 1] if i + 1 < len(words) and not words[i + 1].startswith("--") else "")
    return flags


def _reaches_others(words):
    """Whether these words after `gog` send mail, touch an event with guests, or let somebody in."""
    if HARMLESS & set(words):
        return False
    path, skip = [], False
    for word in words:
        if skip:
            skip = False
        elif word.startswith("-"):
            skip = word in TAKES_VALUE
        else:
            path.append(word.casefold())
    group, verb, third = [*path, "", "", ""][:3]
    group = GROUP.get(group, group)
    if group.startswith(("$", "`")) or verb.startswith(("$", "`")):
        return True  # Which command it is shows only when it runs.
    if group in {"send", "batch"}:
        return True
    if group == "gmail":
        return verb in MAIL or verb in {"drafts", "draft"} and third in {"send", "post"} or verb == "settings" and [*path, "", "", ""][3] not in READS
    if group == "calendar":
        flags = _flags(words)
        told = any(value.casefold() != "none" for value in flags.get("send-updates", []))
        return verb in EVENT or verb in {"create", "add", "new", "update", "edit", "set"} and (told or "attendees" in flags or "add-attendee" in flags)
    if group == "chat":
        return [*path, "", "", ""][2] not in READS
    return group == "drive" and verb in {"share", "unshare", "bulk"} or verb == "comments" and third not in READS


def outward(command, code=False):
    """The words of each `gog` call in this text that reaches other people, also inside `bash -c "..."` or a list in code."""
    words, found = _words(command, code), []
    for i, word in enumerate(words):
        if re.fullmatch(r"(?:.*/)?gog(?:-real)?", word):
            end = next((n for n in range(i + 1, len(words)) if SEPARATOR.fullmatch(words[n])), len(words))
            if _reaches_others(words[i + 1:end]):
                found.append(words[i + 1:end])
        elif word != command and re.search(r"\bgog\b", word):
            found += outward(word) or outward(word, code=True)
    return found


def _card(calls):
    lines = []
    for words in calls[:5]:
        flags = _flags(words)
        path = " ".join(word for word in words[:4] if not word.startswith("-") and "@" not in word)
        parts = [f"{name}: {' '.join(', '.join(flags[name]).split())[:300]}" for name in SHOWN if any(flags.get(name, []))]
        lines.append(" | ".join([path[:80], *parts]) if parts else f"{path[:120]} (this command doesn't show who gets what; press only if the assistant showed you exactly that)")
    more = f" And {len(calls) - 5} more." if len(calls) > 5 else ""
    return "This reaches other people in your name. " + " || ".join(lines) + more


def ask(tool_name, args, get_config):
    """The answer for Hermes's pre_tool_call hook: ask the owner, or None."""
    if get_config("send_button", False) is not True:
        return None
    text = (args or {}).get({"terminal": "command", "execute_code": "code"}.get(tool_name, ""), "") if isinstance(args, dict) else ""
    if not isinstance(text, str) or "gog" not in text:
        return None
    # A new key each time: "always" or "for this session" can't cover the next mail.
    asking = lambda message: {"action": "approve", "message": message, "rule_key": f"pa-send:{uuid.uuid4().hex}"}
    try:
        calls = outward(text, code=tool_name == "execute_code")
        return asking(_card(calls)) if calls else None
    except Exception:
        return asking("This command may reach other people in your name, and it couldn't be read. Press only if the assistant showed you exactly what goes out.")
