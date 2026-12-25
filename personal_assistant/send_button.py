"""Off by default: Hermes shows the owner a card before a command reaches other people in their name. Only a press lets it run.

What can't be read clearly raises the card too: a needless press costs a second, a mail without one can't be taken back."""
import json
import re
import uuid

TAKES_VALUE = {"-a", "--account", "--client", "--home", "--access-token", "--enable-commands", "--enable-commands-exact", "--disable-commands", "--select", "--fields", "--color"}
SWITCHES = {"-j", "--json", "-p", "--plain", "-y", "--force", "-v", "--verbose", "--no-input", "--results-only", "--wrap-untrusted", "--reply-all", "--all-day"}
DRY = {"-n", "--dry-run", "-h", "--help", "--version", "--readonly"}
GROUP = {"mail": "gmail", "email": "gmail", "cal": "calendar", "drv": "drive", "doc": "docs", "sheet": "sheets", "slide": "slides", "class": "classroom", "group": "groups"}
READS = {"", "list", "ls", "get", "info", "show", "search", "find", "query", "poll", "locate", "space", "raw", "url", "members"}
MAIL = {"send", "reply", "reply-all", "replyall", "forward", "fwd", "autoreply"}
# The command doesn't say whether the event has guests, so a removal or a move to another calendar always asks. A block for focus or absence declines invitations.
EVENT = {"respond", "rsvp", "reply", "propose-time", "delete", "rm", "del", "remove", "move", "transfer", "out-of-office", "ooo", "focus-time", "focus"}
KNOWN = {"send", "gmail", "calendar", "drive", "docs", "sheets", "slides", "chat", "classroom", "groups", "admin", "sites", "api", "forms"}
WHO = ("to", "cc", "bcc", "attendees", "add-attendee", "email", "domain", "remove")
WHAT = ("role", "subject", "summary", "from", "start", "status", "comment", "body", "body-html", "description", "text", "body-file", "body-html-file", "attach")
GOG = re.compile(r"(?s)(?:.*[/=])?gog(?:-real)?")
MENTION = re.compile(r"(?<![\w.-])gog(?:-real)?(?![\w.-])|_gog\b|\bgog_|GOG")
# In code or a line that can't be split: any of these words beside gog.
RISKY = re.compile(r"(?i)(?<![.\w])-{0,2}(?:send|post|reply|reply-all|forward|fwd|autoreply|attendees?|add-attendee|respond|rsvp|propose-time|share|unshare|delete|rm|remove|move|comments?|settings|api|"
                   r"chat|classroom|invitations|announcements|out-of-office|ooo|focus-time)(?![\w(])(?!\s*=[^=])")
HEREDOC = re.compile(r"(?m)^([^\n]*?)<<-?[ \t]*(['\"]?)(\w+)\2([^\n]*)\n(?:(.*?)\n)??[ \t]*\3[ \t]*$", re.S)
ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
QUOTERS = {"rg", "grep", "git", "echo", "printf", "cat"}


class Unclear(Exception):
    """A line whose words can't be told apart."""


def _segments(line):
    """The simple commands of a shell text, each as its words. Quotes, comments and escapes are read as a shell does."""
    segments, words, word, i, quoted = [], [], None, 0, False
    def close():
        nonlocal word
        if word is not None:
            words.append(word)
            word = None
    while i < len(line):
        char = line[i]
        if char == "\\":
            word, i = (word or "") + line[i + 1:i + 2], i + 2
        elif char == "'":
            end = line.find("'", i + 1)
            if end < 0:
                raise Unclear
            word, i = (word or "") + line[i + 1:end], end + 1
        elif char == '"':
            i, word = i + 1, word or ""
            while line[i:i + 1] != '"':
                if i >= len(line):
                    raise Unclear
                if line.startswith("$(", i) or line[i] == "`":
                    end = _closing(line, i)
                    word, i = word + line[i:end], end
                    continue
                i += line[i] == "\\"
                word, i = word + line[i:i + 1], i + 1
            i += 1
        elif line.startswith("$(", i) or char == "`":
            end = _closing(line, i)
            word, i = (word or "") + line[i:end], end
        elif char == "#" and word is None:
            end = line.find("\n", i)
            i = len(line) if end < 0 else end
        elif char in ";&|()\n":
            close()
            segments.append(words)
            words, i = [], i + 1
        elif char in " \t\r":
            close()
            i += 1
        else:
            word, i = (word or "") + char, i + 1
    close()
    return [part for part in [*segments, words] if part]


def _closing(line, start):
    """The end of `...` or $(...) that opens here."""
    if line[start] == "`":
        end = line.find("`", start + 1)
        if end < 0:
            raise Unclear
        return end + 1
    depth, i = 0, start + 1
    while i < len(line):
        if line[i] in "'\"":
            i = line.find(line[i], i + 1)
            if i < 0:
                raise Unclear
        depth += {"(": 1, ")": -1}.get(line[i], 0)
        i += 1
        if not depth:
            return i
    raise Unclear


def _flags(words):
    flags = {}
    for i, word in enumerate(words):
        if word.startswith("--") and len(word) > 2:
            name, equals, value = word[2:].partition("=")
            following = words[i + 1] if i + 1 < len(words) and word not in SWITCHES and not re.match(r"--?[A-Za-z]", words[i + 1]) else ""
            flags.setdefault(name, []).append(value if equals else following)
    return flags


def _path(words):
    path, skip = [], False
    for word in words:
        if skip:
            skip = False
        elif word.startswith("-"):
            skip = word in TAKES_VALUE
        else:
            path.append(word)
    path = [word.casefold() if n < 4 else word for n, word in enumerate(path)]
    return [GROUP.get(path[0], path[0]), *path[1:]] if path else []


def _reaches_others(words):
    """Whether these words after `gog` send mail, touch an event with guests, or let somebody in."""
    path = _path(words)
    group, verb, third, fourth = [*path, "", "", "", ""][:4]
    before = lambda i: words[i - 1] if i else ""
    if any(word in DRY and (not before(i).startswith("-") or before(i) in SWITCHES or "=" in before(i)) for i, word in enumerate(words)):
        return False
    if any(part.startswith("$") or "`" in part for part in (group, verb)):
        return True  # Which command it is shows only when it runs.
    if group in {"send", "gmail"} and "--gmail-no-send" in words:
        return False
    if group == "gmail":
        return verb in MAIL or verb in {"drafts", "draft"} and (third in {"send", "post"} or third.startswith("$")) or verb == "settings" and fourth not in READS
    if group == "calendar":
        flags = _flags(words)
        told = any(value.casefold() != "none" for value in flags.get("send-updates", []))
        declines = any(value.casefold() in {"focus-time", "out-of-office"} for value in flags.get("event-type", []))
        return verb in EVENT or verb in {"create", "add", "new", "update", "edit", "set"} and (told or declines or "attendees" in flags or "add-attendee" in flags)
    if group == "chat":
        return third not in READS and not (fourth in READS and third not in {"send", "create", "post", "update", "delete"})
    if group == "api":
        return verb == "call" and not re.search(r"\.(?:list|get|search|query)$", [*path, "", "", "", "", ""][4].casefold())
    if group in {"classroom", "groups", "admin", "sites"}:
        return verb not in READS and third not in READS
    return group == "send" or group == "drive" and verb in {"share", "unshare", "bulk"} or verb == "comments" and third not in READS


def outward(text):
    """(words after gog, mail text from a here-document) of each call that reaches other people. Unclear if that can't be told."""
    text, found, bodies = text.replace("\\\n", " "), [], []

    def lift(match):
        line, body = match[1] + match[4], match[5] or ""
        if MENTION.search(line):
            bodies.append(body)
        elif MENTION.search(body) and RISKY.search(body) and not re.match(r"\s*(?:cat|tee)\b", line):
            raise Unclear  # A script for python or a shell.
        return line

    text = HEREDOC.sub(lift, text)
    runs = bool(re.search(r"\b(?:ba|z|da)?sh\b|\beval\b|\bxargs\b", text))
    for words in _segments(text):
        for i, word in enumerate(words):
            rest = words[i + 1:]
            named = GOG.fullmatch(word)
            if named or (word.startswith("$") or "`" in word) and [*_path(rest), ""][0] in KNOWN:
                if _reaches_others(rest):
                    found.append((rest, bodies[0] if len(bodies) == 1 and "-" in rest else ""))
                if named and not any("$(" in part or "`" in part for part in rest):
                    break
            for inner in re.findall(r"(?s)\$\((.*)\)|`([^`]*)`", word):
                found += outward("".join(inner))
            if not named and re.search(r"\s|[\[('\"]", word) and MENTION.search(word) and "$(" not in word and "`" not in word and (runs or words[0] not in QUOTERS):
                if re.search(r"['\"]gog|\bimport\b", word):
                    if RISKY.search(word):
                        raise Unclear
                else:
                    found += outward(word)
    return found


def _quote(value, limit=None):
    value = " ".join(value.split())
    more = len(value) - limit if limit and len(value) > limit else 0
    return json.dumps(value[:limit] if more else value, ensure_ascii=False) + (f" [cut: {more} more characters]" if more else "")


def _card(calls):
    lines = []
    for words, body in calls:
        flags, path = _flags(words), _path(words)
        who = [f"{name}: {_quote(', '.join(value for value in flags[name] if value))}" for name in WHO if any(flags.get(name, []))]
        what = [f"{name}: {_quote(', '.join(flags[name]), 300)}" for name in WHAT if any(flags.get(name, []))] + ([f"text: {_quote(body, 300)}"] if body else [])
        hidden = not who or "$" in " ".join(who) or "`" in " ".join(who) or "reply-all" in flags
        lines.append(" | ".join([" ".join(path[:3 if {*path[:2]} & {"drafts", "draft", "settings", "comments", "chat", "classroom"} else 5 if path[:1] == ["api"] else 2])[:80], *who, *what]) + (" | Not everyone who gets it is shown here." if hidden else ""))
    return "\n".join(["This reaches other people in your name. A yes covers this one time only.", *lines])


def ask(tool_name, args, get_config):
    """The answer for Hermes's pre_tool_call hook: ask the owner, or None."""
    if get_config("send_button", False) is not True or not isinstance(args, dict):
        return None
    code = tool_name == "execute_code"
    text = args.get({"terminal": "command", "execute_code": "code", "process": "data", "process_manage": "data"}.get(tool_name, ""))
    if not isinstance(text, str) or not MENTION.search(text):
        return None
    # A new key each time: "always" or "for this session" can't cover the next mail.
    asking = lambda message: {"action": "approve", "message": message, "rule_key": f"pa-send:{uuid.uuid4().hex}"}
    try:
        if code:
            if not RISKY.search(text):
                return None
            raise Unclear
        calls = outward(text)
        return asking(_card(calls)) if calls else None
    except Exception:
        seen = ", ".join(dict.fromkeys(ADDRESS.findall(text)))
        return asking("This may reach other people in your name, and PA can't read exactly who gets what. Press only if the assistant showed you exactly what goes out."
                      + (f"\nAddresses in it: {seen}" if seen else "") + "\nA yes covers this one time only.")
