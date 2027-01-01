"""P5: the desk with its hooks in watching mode, in a real gateway with the real HeartBeat; the model is scripted."""
import datetime as dt
import json

import pytest


@pytest.mark.parametrize("rig", [{"pa_settings": {"desk": {"enabled": True}, "desk_hooks": "shadow"}}], indirect=True)
def test_a_promise_is_kept_and_a_missed_one_only_logged(rig):
    from harness import Text, ToolCall

    home = rig.gateway.hermes_home
    due = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) + dt.timedelta(seconds=75)
    row, listed = {}, []

    def desk(op, **data):
        return ToolCall("pa_desk", {"operation": op, "data": data})

    def result(record):
        return json.JSONDecoder().raw_decode(record["body"]["messages"][-1]["content"])[0]

    def promise(deliverable):
        return desk("owe", recipient="Dana", deliverable=deliverable, done_when="Dana has it", trigger="at",
                    next_at=due.isoformat(), proof_kind="message_delivered")

    def arm(record):
        row.update(result(record))
        assert row["ok"] is True, row
        # As desk.md says: the revision is for the receipt, the rest is for pulse.
        return ToolCall("pulse", {key: value for key, value in row["wake"]["create"].items() if key != "revision"})

    def receipt(record):
        created = result(record)
        assert created["armed"] is True, created
        return desk("wake_receipt", action_id=row["action_id"], wake_id=created["wake"]["id"], revision=row["wake"]["create"]["revision"])

    def confirmed(record):
        assert result(record)["ok"] is True, result(record)
        return Text("It is on my desk.")

    def no_alarm(record):
        assert result(record)["ok"] is True, result(record)
        return desk("list")

    def look(record):
        listed.append({item["fields"]["deliverable"]: item["clock"] for item in result(record)["rows"]})
        return Text("Two things are open.")

    def ring(record):
        user = next(m for m in reversed(record["body"]["messages"]) if m["role"] == "user")
        text = rig.director._text(user)
        assert "⟦pulse" in text and row["action_id"] in text, text
        return desk("deliver", action_id=row["action_id"], proof={"receipt_ref": "synthetic-1", "at": dt.datetime.now(dt.timezone.utc).isoformat()})

    def closed(record):
        assert result(record)["ok"] is True, result(record)
        return ToolCall("pulse", {"action": "respond", "outcome": "done", "notify": True, "summary": "The report went to Dana."})

    # A promise in words only: the hook logs it, and the owner's chat stays as it was.
    rig.director.actions = [Text("I'll send Dana the contract tonight.")]
    rig.owner("hi, Dana needs the contract", "I'll send Dana the contract tonight.")
    rig.director.actions = [promise("The report"), arm, receipt, confirmed]
    rig.owner("hi, and the report", "It is on my desk.")
    rig.director.actions = [promise("The photos"), no_alarm, look]
    rig.owner("hi, and the photos", "Two things are open.")
    assert dt.datetime.now(dt.timezone.utc) < due, "the setup took too long for this machine"

    log = [json.loads(line) for line in (home / "plugin-data/personal-assistant/desk-shadow.jsonl").read_text().splitlines()]
    (rig.root / "desk-shadow.json").write_text(json.dumps(log, indent=2))
    assert [entry["excerpt"] for entry in log if entry["event"] == "promise_unrecorded"] == ["I'll send Dana the contract tonight."], log
    assert {entry["mode"] for entry in log} == {"shadow"}
    assert not any("Desk check:" in json.dumps(request) for request in rig.llm.main_requests()), "watching mode must not speak to the model"
    page = next(home.rglob("DESK.md"))
    (rig.root / "DESK-before.md").write_text(page.read_text())
    (rig.root / "clocks.json").write_text(json.dumps(listed, indent=2))
    # HeartBeat answers about a wake from the version with wake_status on; before it, the row says that it wasn't checked.
    assert listed[0]["The report"]["state"] in ("rings", "unchecked") and listed[0]["The photos"]["state"] == "none", listed
    assert page.read_text().count("NO LIVE CLOCK") == 1, page.read_text()

    final = "The report went to Dana."
    rig.director.actions = [ring, closed, Text(final)]
    rig.wait(lambda: rig.director.errors or final in rig.texts(), "the desk's wake rings", 180)
    rig.settle()
    assert not rig.director.errors, rig.director.errors
    assert not rig.director.actions and rig.texts().count(final) == 1
    assert "The photos" in page.read_text() and "The report" not in page.read_text()
