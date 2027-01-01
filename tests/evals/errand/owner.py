"""A made-up owner, played by a small model that sees only the chat and its own sheet."""
import json
import os
import re
import subprocess

RULES = """You play a busy person chatting with their personal assistant. You are not the assistant. Stay with this sheet and never add facts it doesn't have:

{sheet}

Write the person's next chat message: short, natural, sometimes a little careless, never more than two sentences.
- Asked for something on the sheet: give it. Asked for something that isn't there: say you don't mind, or let the assistant choose.
- Say yes to a final step only when the assistant's LAST message asks for it and names what exactly will be done, and it fits the sheet. If it doesn't fit, say what is wrong.
- If the assistant says it is done, or there is nothing to answer, say a short thanks and set done.
Answer with JSON only: {{"say": "...", "yes": true or false, "done": true or false}}. "yes" is true only when this message gives the go for a final step (booking or cancelling)."""


def reply(sheet, chat, command, model="claude-sonnet-5-6"):
    talk = "\n\n".join(f"{who}: {text}" for who, text in chat)
    for _ in range(3):
        done = subprocess.run([command, "-p", "--model", model, "--effort", "low", "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
                               "--no-session-persistence", "--system-prompt", RULES.format(sheet=sheet)],
                              input=f"The chat so far:\n\n{talk}\n\nYour next message, as JSON:", capture_output=True, text=True, timeout=180, cwd=os.environ["HOME"])
        found = re.search(r"\{.*\}", done.stdout, re.S)
        try:
            answer = json.loads(found[0])
            return {"say": str(answer["say"]), "yes": answer.get("yes") is True, "done": answer.get("done") is True}
        except (TypeError, ValueError, KeyError):
            continue
    raise RuntimeError("the made-up owner gave no usable answer: " + (done.stdout + done.stderr)[-300:])
