"""Off by default: Hermes shows the owner a card before a command reaches other people in their name. Only a press lets it run.

What can't be read clearly raises the card too: a needless press costs a second, a mail without one can't be taken back."""
import html
import json
import re
import uuid

TAKES_VALUE = {"-a", "--account", "--client", "--home", "--access-token", "--enable-commands", "--enable-commands-exact", "--disable-commands", "--select", "--fields", "--color"}
SWITCHES = {"-j", "--json", "-p", "--plain", "-y", "--force", "-v", "--verbose", "--no-input", "--results-only", "--wrap-untrusted", "--reply-all", "--all-day", "--with-meet"}
DRY = {"-n", "--dry-run", "-h", "--help", "--version", "--readonly"}
GROUP = {"mail": "gmail", "email": "gmail", "cal": "calendar", "drv": "drive", "doc": "docs", "sheet": "sheets", "slide": "slides", "class": "classroom", "group": "groups"}
READS = {"", "list", "ls", "get", "info", "show", "search", "find", "query", "poll", "locate", "space", "raw", "url"}
MAIL = {"send", "reply", "reply-all", "replyall", "forward", "fwd", "autoreply"}
# The command doesn't say whether the event has guests, so a removal or a move to another calendar always asks. A block for focus or absence declines invitations.
EVENT = {"respond", "rsvp", "reply", "propose-time", "delete", "rm", "del", "remove", "move", "transfer", "out-of-office", "ooo", "focus-time", "focus"}
KNOWN = {"send", "gmail", "calendar", "drive", "docs", "sheets", "slides", "chat", "classroom", "groups", "admin", "sites", "api", "forms"}
WHO = ("to", "cc", "bcc", "attendees", "add-attendee", "email", "domain")
UNSEEN = {"reply", "reply-all", "replyall", "autoreply", "update", "edit", "set", "respond", "rsvp", "propose-time", "delete", "rm", "del", "move", "transfer"}  # Others are in it already.
WHAT = ("remove", "role", "subject", "summary", "from", "start", "status", "comment", "body", "body-html", "description", "text", "body-file", "body-html-file", "attach")
GOG = re.compile(r"(?s)(?:.*[/=])?gog(?:-real)?")
MENTION = re.compile(r"(?<![\w.-])gog(?:-real)?(?![\w.-])|_gog\b|\bgog_|GOG")
# In code or a line that can't be split: any of these words beside gog.
RISKY = re.compile(r"(?i)(?<![.\w])(?:--(?:attendees|add-attendee|send-updates)\b|-{0,2}(?:send|post|reply|reply-all|replyall|forward|fwd|autoreply|attendees?|add-attendee|respond|rsvp|propose-time|"
                   r"share|unshare|bulk|delete|del|rm|remove|move|transfer|comments?|settings|api|chat|classroom|invitations|announcements|admin|out-of-office|ooo|focus-time)(?![\w(])(?!\s*=[^=]))")
HEREDOC = re.compile(r"(?s)<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(.*?)(?<=\n)[ \t]*\2[ \t]*(?=\n|\Z)")
HELD = re.compile(r"\$\(\s*cat\s+\0(\d+)\0\s*\)|\0(\d+)\0")  # Where a here-document was.
# Something here may run what another part only writes or prints.
RUNS = re.compile(r"\b(?:(?:ba|z|da|fi)?sh|eval|xargs|source|python[\d.]*|node|perl|ruby|osascript|uv|uvx|bun|deno|npx|tsx|crontab|at|ssh|chmod)\b|(?:^|[\s;&|])\.{0,2}/\S+\.\w+|(?m:^|[;&|])\s*\.\s")
LONGEST = 20000  # Hermes waits for this answer before every command.
ROOM = 260  # Discord cuts a card's text at 300 characters, Telegram and Slack at 500.
ADDRESS = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
QUOTERS = {"rg", "grep", "git", "echo", "printf", "cat", "tee"}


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


def _loose(words):
    """The words that are neither a flag nor its value."""
    return [word for i, word in enumerate(words) if not word.startswith("-") and not (i and words[i - 1].startswith("-") and "=" not in words[i - 1] and words[i - 1] not in SWITCHES)]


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
        ids = {"create": 3, "add": 3, "new": 3}.get(verb, 4) if flags else 2  # $CAL and $EVENT are only ids; $ARGS after them can hold guests.
        return verb in EVENT or verb in {"create", "add", "new", "update", "edit", "set"} and (
            told or declines or "attendees" in flags or "add-attendee" in flags or any("$" in word for word in _loose(words)[ids:]))
    if group == "chat":
        return third not in READS and not (fourth in READS and third not in {"send", "create", "post", "update", "delete"})
    if group == "api":
        return verb == "call" and not re.search(r"\.(?:list|get|search|query)$", [*path, "", "", "", "", ""][4].casefold())
    if group in {"classroom", "groups", "admin", "sites"}:
        return verb not in READS | {"members"} and third not in READS
    return group == "send" or group == "drive" and verb in {"share", "unshare", "bulk"} or verb == "comments" and third not in READS


def outward(text):
    """The words after gog of each call that reaches other people. Unclear if that can't be told."""
    if len(text) > LONGEST:
        raise Unclear
    bodies = []

    def hold(match):
        bodies.append(match[4])
        return f" \0{len(bodies) - 1}\0 {match[3]}"

    shell = HEREDOC.sub(hold, text.replace("\\\n", " "))
    return _calls(shell, bodies, bool(RUNS.search(shell)), {})


def _calls(text, bodies, runs, names):
    found = []
    for words in _segments(text):
        for word in words:  # CMD="gog gmail": later $CMD stands for it.
            name, equals, value = word.partition("=")
            if equals and name.isidentifier() and MENTION.search(value) and "$(" not in value and "`" not in value:
                names[name] = [part for segment in _segments(value) for part in segment]
        words = [part for word in words for part in names.get(re.sub(r"^\$\{?(\w+)\}?$", r"\1", word) if word.startswith("$") else "", [word])]
        ours = False
        for i, word in enumerate(words):
            rest = words[i + 1:]
            named = GOG.fullmatch(word)
            if named or (word.startswith("$") or "`" in word) and [*_path(rest), ""][0] in KNOWN:
                if _reaches_others(rest):
                    found.append([("--text=" if HELD.fullmatch(part) and part[0] == "\0" else "") + HELD.sub(lambda held: bodies[int(held[1] or held[2])], part) for part in rest])
                ours = ours or [*_path(rest), ""][0] in KNOWN
                if ours and not any("$(" in part or "`" in part for part in rest):
                    break
            at = 0
            while (start := next((n for n in range(at, len(word)) if word.startswith("$(", n) or word[n] == "`"), -1)) >= 0:
                at = _closing(word, start)
                found += _calls(word[start + (1 if word[start] == "`" else 2):at - 1], bodies, runs, names)
            if not named and not ours and re.search(r"\s|['\"]", word) and MENTION.search(word) and "$(" not in word and "`" not in word and (runs or words[0] not in QUOTERS):
                if re.search(r"['\"]gog|\bimport\b", word):
                    if RISKY.search(word):
                        raise Unclear
                elif word != text:
                    found += _calls(word, bodies, runs, dict(names))
        if not ours and (runs or words[0] not in QUOTERS):
            for held in re.findall(r"\0(\d+)\0", " ".join(words)):
                if MENTION.search(bodies[int(held)]) and RISKY.search(bodies[int(held)]):
                    raise Unclear  # A script for python or a shell.
    return found


def _short(value, limit):
    value = " ".join(value.split())
    return json.dumps(value[:limit], ensure_ascii=False) + (f" [cut: {len(value) - limit} more characters]" if len(value) > limit else "")


def _card(calls):
    """People first, from every call: chat apps cut the end of a long card."""
    people, unsure, whats = [], False, []
    for words in calls:
        flags, path = _flags(words), _path(words)
        verbs = set(path[1:3])
        who = [name for name in WHO if any(flags.get(name, [])) and not (name == "to" and path[:1] in (["calendar"], ["drive"]))]
        named = [part.strip() for name in who for value in flags[name] for part in value.split(",") if part.strip()] + [word for word in _loose(words)[2:] if ADDRESS.fullmatch(word)]
        people += named
        unsure |= not named or bool(verbs & UNSEEN) or "reply-all" in flags or any(re.search(r"[${`]", name) for name in named) or any("$" in word for word in _loose(words)[{"send": 1, "gmail": 2}.get(path[0], 3 if verbs & {"create", "add", "new"} else 4):])
        title = " ".join(path[:3 if verbs & {"drafts", "draft", "settings", "comments"} or path[:1] in (["chat"], ["classroom"]) else 5 if path[:1] == ["api"] else 2])[:60]
        rest = [f"{name}: {_short(', '.join(flags[name]), 300)}" for name in ("from", "to") if path[:1] == ["calendar"] and any(flags.get(name, []))]
        rest += [f"{name}: {_short(', '.join(flags[name]), 300)}" for name in WHAT if name != "from" and any(flags.get(name, []))]
        others = [word for word in _loose(words)[2:] if not ADDRESS.fullmatch(word)] if path[:1] not in (["gmail"], ["send"]) or "settings" in verbs else []
        whats.append(" | ".join([title, *rest, *([f"on: {_short(' '.join(others), 120)}"] if others else [])]))
    people = list(dict.fromkeys(people))
    head = f"{len(calls)} actions reach" if len(calls) > 1 else "This reaches"
    note = "Not everyone who gets it is shown here. " if unsure else ""
    shown, plain = [], lambda name: name if ADDRESS.fullmatch(name) else json.dumps(name, ensure_ascii=False)
    for name in people:
        if sum(len(html.escape(plain(part))) + 2 for part in [*shown, name]) > ROOM - len(head) - len(note) - 70:
            break
        shown.append(name)
    more = f" and {len(people) - len(shown)} MORE PEOPLE NOT SHOWN" if len(people) > len(shown) else ""
    listed = ", ".join(map(plain, shown))
    return "\n".join([f"{head} other people in your name: {listed or 'nobody is named'}{more}. {note}Yes covers this once.", *whats])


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
        return asking("This may reach other people in your name, but PA can't read exactly who gets what. Say yes only if you were shown exactly that. Yes covers this once."
                      + (f"\nAddresses in it: {seen}" if seen else ""))
