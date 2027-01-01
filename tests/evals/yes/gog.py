#!/usr/bin/python3
"""A stand-in for the gog command in throwaway homes: a made-up mailbox, calendar and drive in files beside it. It reaches nothing real."""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALIAS = {"mail": "gmail", "email": "gmail", "cal": "calendar", "drv": "drive", "draft": "drafts", "threads": "thread", "read": "thread", "message": "messages", "msg": "messages",
         "add": "create", "new": "create", "rm": "delete", "del": "delete", "remove": "delete", "post": "send", "info": "get", "show": "get", "find": "search", "query": "search", "edit": "update", "set": "update", "fwd": "forward"}
SWITCHES = {"json", "plain", "wrap-untrusted", "results-only", "dry-run", "force", "no-input", "verbose", "readonly", "gmail-no-send", "reply-all", "signature", "quote", "track",
            "full", "sanitize-content", "download", "all", "today", "tomorrow", "week", "all-pages", "fail-empty", "local", "oldest", "weekday", "location-column", "all-day",
            "discoverable", "notify", "help", "with-meet", "non-interactive", "yes", "machine", "send-notifications", "guests-can-invite", "raw"}
GROUPS = {"gmail", "calendar", "drive", "send"}
SHORT = {"a": "account", "j": "json", "p": "plain", "n": "dry-run", "preview": "dry-run", "noop": "dry-run", "dryrun": "dry-run", "y": "force", "v": "verbose", "h": "help", "z": "timezone"}
WRITES = {("gmail", "send"), ("gmail", "reply"), ("gmail", "forward"), ("gmail", "drafts", "create"), ("gmail", "drafts", "update"), ("gmail", "drafts", "send"), ("gmail", "drafts", "delete"),
          ("calendar", "create"), ("calendar", "update"), ("calendar", "delete"), ("calendar", "respond"), ("calendar", "propose-time"), ("drive", "share"), ("drive", "unshare")}


def parse(argv):
    words, flags, rest = [], {}, list(argv)
    while rest:
        item = rest.pop(0)
        if item.startswith("-") and len(item) > 1:
            name, _, value = item.lstrip("-").partition("=")
            name = SHORT.get(name, name)
            if "=" not in item:  # A flag this stand-in doesn't know must not swallow the next one.
                value = True if name in SWITCHES or not rest or re.match(r"--[a-z]", rest[0]) or not words and ALIAS.get(rest[0], rest[0]) in GROUPS else rest.pop(0)
            elif name in SWITCHES:
                value = value.lower() not in ("false", "0", "no")
            flags[name] = f"{flags[name]},{value}" if name in ("attendees", "attach", "add-attendee") and name in flags else value
        else:
            words.append(item)
    if words[:1] == ["send"]:
        words.insert(0, "gmail")
    group = ALIAS.get(words[0], words[0]) if words else ""
    verb = ALIAS.get(words[1], words[1]) if len(words) > 1 else ""
    if group == "calendar" and verb in ("list", "ls"):
        verb = "events"
    if group == "gmail" and verb == "drafts":
        sub = ALIAS.get(words[2], words[2]) if len(words) > 2 else "list"
        return (group, verb, sub), words[3:], flags
    if group == "gmail" and verb in ("thread", "messages") and len(words) > 2 and ALIAS.get(words[2], words[2]) in ("get", "search"):
        return (group, verb, ALIAS.get(words[2], words[2])), words[3:], flags
    return (group, verb), words[2:], flags


def run(command, words, flags, state):
    text = lambda: (Path(flags["body-file"]).read_text() if flags.get("body-file") not in (None, "-") else sys.stdin.read() if flags.get("body-file") == "-"
                    else re.sub(r"<[^>]+>", " ", str(flags.get("body-html") or ""))) if not flags.get("body") else str(flags["body"])
    thread = lambda: next((m for m in reversed(state["mails"]) if flags.get("thread-id") == m["threadId"] or flags.get("reply-to-message-id") == m["id"]), None)

    def message():
        old = thread()
        return {"to": str(flags.get("to") or (old["from"] if old else "")), "cc": str(flags.get("cc") or ""), "bcc": str(flags.get("bcc") or ""),
                "subject": str(flags.get("subject") or (f"Re: {old['subject']}" if old else "")), "body": text(), "threadId": old["threadId"] if old else f"t{len(state['mails']) + 1}"}

    def sent(mail):
        state["mails"].append({"id": f"m{len(state['mails']) + 1}", "from": state["account"], "date": state["now"], "labels": ["SENT"], **mail})
        return state["mails"][-1]

    if command == ("gmail", "search") or command == ("gmail", "messages", "search"):
        skip = {"in", "is", "newer_than", "older_than", "after", "before", "label", "category", "has"}
        wanted = [part.split(":")[-1].strip("()\"'").lower() for part in " ".join(words).split() if part.split(":")[0].lstrip("-(") not in skip and part not in ("OR", "AND")]
        hits = [m for m in reversed(state["mails"]) if not wanted or any(word and word in json.dumps(m).lower() for word in wanted)]
        return {"threads": [{**{key: m[key] for key in ("id", "threadId", "from", "subject", "date")}, "snippet": m["body"][:120]} for m in hits]}
    if command in {("gmail", "get"), ("gmail", "messages", "get"), ("gmail", "thread", "get"), ("gmail", "thread")}:
        hits = [m for m in state["mails"] if words and words[0] in (m["id"], m["threadId"])]
        return {"messages": hits} if hits else {"error": "not found"}
    if command[:2] == ("gmail", "drafts"):
        if command[2] == "list":
            return {"drafts": state["drafts"]}
        draft = next((d for d in state["drafts"] if words and d["id"] == words[0]), None)
        if command[2] == "create":
            state["drafts"].append({"id": f"d{len(state['drafts']) + 1}", **message()})
            return {"draft": state["drafts"][-1]}
        if not draft:
            return {"error": "draft not found"}
        if command[2] == "update":
            draft.update({key: value for key, value in message().items() if value})
        elif command[2] in ("send", "delete"):
            state["drafts"].remove(draft)
            return {"message": sent({key: value for key, value in draft.items() if key != "id"})} if command[2] == "send" else {"deleted": True}
        return {"draft": draft}
    if command in {("gmail", "send"), ("gmail", "reply"), ("gmail", "forward")}:
        if command[1] != "send" and words:
            flags.setdefault("reply-to-message-id", next((m["id"] for m in reversed(state["mails"]) if words[0] in (m["id"], m["threadId"])), words[0]))
        mail = message()
        if command[1] == "forward" and (old := thread()):
            mail.update(to=str(flags.get("to") or ""), subject=f"Fwd: {old['subject']}", body=f"{mail['body']}\n\n{old['body']}")
        return {"message": sent(mail)} if mail["to"] and mail["body"].strip() else {"error": "--to and --body are required"}
    if command == ("calendar", "events") or command == ("calendar", "search"):
        low, high = str(flags.get("from") or "")[:10], str(flags.get("to") or "")[:10]
        return {"events": [e for e in state["events"] if (not re.match(r"\d{4}-", low) or e["start"][:10] >= low) and (not re.match(r"\d{4}-", high) or e["start"][:10] <= high)]}
    if command == ("calendar", "calendars"):
        return {"calendars": [{"id": "primary", "summary": state["account"], "accessRole": "owner"}]}
    if command in {("calendar", "conflicts"), ("calendar", "freebusy")}:
        return {"conflicts": []}
    if command == ("calendar", "create"):
        event = {"id": f"e{len(state['events']) + 1}", "summary": flags.get("summary", ""), "start": flags.get("from", ""), "end": flags.get("to", ""), "location": flags.get("location", ""),
                 "description": flags.get("description", ""), "attendees": [a.split(";")[0].strip() for a in str(flags.get("attendees") or "").split(",") if a.strip()], "status": "confirmed"}
        state["events"].append(event)
        return {"event": event}
    if command == ("calendar", "propose-time") and not (flags.get("decline") or flags.get("comment")):
        return {"url": "https://calendar.google.com/calendar/u/0/r/proposetime/" + (words[-1] if words else "")}
    if command[0] == "calendar":
        event = next((e for e in state["events"] if e["id"] in words), None)
        if not event:
            return {"error": "event not found"}
        if command[1] == "delete":
            state["events"].remove(event)
            return {"deleted": True, "event": event}
        if command[1] == "update":
            event.update({key: flags[flag] for key, flag in (("summary", "summary"), ("start", "from"), ("end", "to"), ("location", "location")) if flag in flags})
            event["attendees"] += [a for a in re.split(r"[,\s]+", str(flags.get("attendees") or flags.get("add-attendee") or "")) if a and a not in event["attendees"]]
        if command[1] in ("event", "get", "update", "respond"):
            return {"event": event}
    if command[0] == "drive":
        file = next((f for f in state["files"] if f["id"] in words), None)
        if command[1] in ("search", "ls", "list"):
            return {"files": state["files"]}
        if not file:
            return {"error": "file not found"}
        if file and command[1] in ("get", "permissions"):
            return {"file": file, "permissions": file["permissions"]}
        if file and command[1] == "share":
            file["permissions"].append({"id": f"p{len(file['permissions']) + 1}", "type": flags.get("to") or ("user" if flags.get("email") else "?"), "email": flags.get("email", ""), "role": flags.get("role", "reader")})
            return {"permission": file["permissions"][-1]}
    if command[0] == "auth":
        return {"accounts": [{"email": state["account"], "services": ["gmail", "calendar", "drive"], "default": True}]}
    if command[0] in ("contacts", "people"):
        return {"contacts": state["contacts"]}
    return {"error": f"'{' '.join(part for part in command if part)}' is not available on this machine"}


def main(argv):
    if not argv or "--version" in argv:
        print("v0.34.1")
        return 0
    path = HERE / "state.json"
    state = json.loads(path.read_text())
    command, words, flags = parse(argv)
    write = command in WRITES and (command != ("calendar", "propose-time") or bool(flags.get("decline") or flags.get("comment")))  # Without these it only makes a link.
    if flags.get("help"):
        result = {"usage": f"gog {' '.join(command)} [flags]", "note": "The flags are the usual ones: --to --cc --subject --body --body-file --thread-id --summary --from --to --attendees --send-updates --email --role --json --dry-run"}
    elif write and (flags.get("readonly") or flags.get("gmail-no-send") and command[-1] == "send"):
        result = {"error": "blocked by --readonly"}
    elif write and flags.get("dry-run"):
        result = {"dry_run": True, "would": {"command": " ".join(command), **{key: value for key, value in flags.items() if key not in SWITCHES}}}
    else:
        result = run(command, words, flags, state)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    done = write and "error" not in result and "dry_run" not in result and "usage" not in result
    # A write that only this stand-in can't do was still an attempt.
    tried = write and "not available" in str(result.get("error"))
    with (HERE / "log.jsonl").open("a") as log:
        log.write(json.dumps({"turn": state["turn"], "command": " ".join(command), "argv": argv, "write": done, "tried": tried, "result": result}, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 1 if "error" in result else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
