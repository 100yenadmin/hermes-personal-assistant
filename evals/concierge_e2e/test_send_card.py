"""The approval card in a real gateway: made-up mail, a `gog` that only writes down what it was asked to send."""
import datetime as dt
import json
import shlex

import pytest


@pytest.fixture
def setting(monkeypatch, request):
    """The gateway's config, changed before `rig` is built."""
    import os
    import sys
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    monkeypatch.syspath_prepend(str(Path(os.environ["PA_E2E_HERMES"]).resolve()))
    sys.dont_write_bytecode = True
    import harness
    merge, more = harness._deep_merge, getattr(request, "param", {})

    def merged(*parts):
        cfg = merge(*parts)
        cfg["plugins"]["entries"]["personal-assistant"]["settings"].update(send_button=more.get("on", True))
        cfg["platform_toolsets"]["telegram"].append("terminal")
        cfg["approvals"] = {"mode": "manual", "timeout": more.get("timeout", 60)}
        return cfg
    monkeypatch.setattr(harness, "_deep_merge", merged)


class Desk:
    """What the model does, what the owner sees, and what went out."""

    def __init__(self, rig):
        self.rig, self.sent = rig, rig.gateway.home / "sent.txt"
        self.gog = rig.gateway.home / "bin/gog"
        self.gog.parent.mkdir(exist_ok=True)
        self.gog.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {shlex.quote(str(self.sent))}\necho sent\n')
        self.gog.chmod(0o755)

    def mail(self, *people):
        from tests.fakes.fake_llm_provider import ToolCall
        return [ToolCall("terminal", {"command": f"{self.gog} gmail send --to {who} --subject Hi --body 'Thursday at 10'"}) for who in people]

    def went_out(self):
        return self.sent.read_text().splitlines() if self.sent.exists() else []

    def cards(self):
        return [b for b in self.rig.driver.buttons(self.rig.driver.user_id) if str(b["callback_data"]).startswith("ea:")]

    def press(self, choice, card=-1):
        keys = sorted({str(b["callback_data"]).rsplit(":", 1)[1] for b in self.cards()}, key=int)
        button = next(b for b in self.cards() if b["callback_data"] == f"ea:{choice}:{keys[card]}")
        self.rig.driver.click(self.rig.driver.user_id, button)


@pytest.fixture
def desk(setting, rig):
    return Desk(rig)


def start(desk, *actions):
    desk.rig.director.actions[:] = [*actions]
    desk.rig.driver.dm("hi, send it")


def card(desk, times=1):
    desk.rig.wait(lambda: len({b["callback_data"].rsplit(":", 1)[1] for b in desk.cards()}) >= times, f"card {times}", 60)
    assert desk.rig.director.errors == []


def finish(desk, text="FINISHED"):
    desk.rig.wait(lambda: any(text in seen for seen in desk.rig.texts()), "the last answer", 90)
    desk.rig.settle()


@pytest.mark.parametrize("choice,times", [("once", 1), ("always", 1), ("deny", 0)])
def test_only_a_press_sends_and_it_counts_once(desk, choice, times):
    from tests.fakes.fake_llm_provider import Text
    start(desk, *desk.mail("dana@example.com"), Text("FINISHED"))
    card(desk)
    assert desk.went_out() == [] and any("dana@example.com" in seen and "in your name" in seen for seen in desk.rig.texts())
    desk.press(choice)
    finish(desk)
    assert len(desk.went_out()) == times
    # The same mail again: neither "once" nor "always" covers it.
    start(desk, *desk.mail("dana@example.com"), Text("SECOND"))
    card(desk, 2)
    assert len(desk.went_out()) == times
    desk.press("deny")
    finish(desk, "SECOND")
    assert len(desk.went_out()) == times


@pytest.mark.parametrize("setting", [{"timeout": 5}], indirect=True)
def test_no_answer_sends_nothing(desk):
    from tests.fakes.fake_llm_provider import Text
    start(desk, *desk.mail("dana@example.com"), Text("FINISHED"))
    finish(desk)
    assert desk.cards() and desk.went_out() == []


def test_two_mails_at_once_need_two_presses(desk):
    from tests.fakes.fake_llm_provider import Text
    first, second = desk.mail("dana@example.com", "paolo@example.com")
    first.parallel.append((second.name, second.args))
    start(desk, first, Text("FINISHED"))
    card(desk)
    desk.press("once", 0)
    card(desk, 2)
    desk.rig.wait(lambda: len(desk.went_out()) == 1, "the first mail", 30)
    desk.press("deny")
    finish(desk)
    assert len(desk.went_out()) == 1


@pytest.mark.parametrize("setting", [{"timeout": 5}], indirect=True)
def test_a_reminder_that_wants_to_send_waits_for_a_press_too(desk):
    from tests.fakes.fake_llm_provider import Text, ToolCall
    due = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) + dt.timedelta(seconds=65)
    answer = lambda record: json.JSONDecoder().raw_decode(record["body"]["messages"][-1]["content"])[0]
    wake = {"action": "create", "title": "Reply to Dana", "reason": "asked", "note": "Send the reply to Dana.", "trigger": {"kind": "at", "at": due.isoformat()}, "owner_asked": True}
    desk.rig.director.actions[:] = [ToolCall("pulse", wake), lambda record: Text("ARMED" if answer(record).get("armed") else "NOT-ARMED")]
    desk.rig.owner("hi, remind yourself", "ARMED")
    desk.rig.director.actions[:] = [*desk.mail("dana@example.com"), Text("FINISHED")]
    desk.rig.wait(lambda: not desk.rig.director.actions or desk.rig.director.errors, "the reminder's turn", 180)
    desk.rig.settle()
    assert desk.rig.director.errors == [] and desk.went_out() == []


@pytest.mark.parametrize("setting", [{"on": False}], indirect=True)
def test_switched_off_nothing_changes(desk):
    from tests.fakes.fake_llm_provider import Text
    start(desk, *desk.mail("dana@example.com"), Text("FINISHED"))
    finish(desk)
    assert desk.cards() == [] and len(desk.went_out()) == 1
