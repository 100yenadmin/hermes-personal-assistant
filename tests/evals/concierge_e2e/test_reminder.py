"""P4: a booking reminder without an alarm gets one from a later look, and the real HeartBeat rings it.

Real gateway and HeartBeat, scripted model. The reminder is moved and its new alarm forgotten, so the old one must stay silent."""
import datetime as dt
import json


def test_a_forgotten_alarm_is_set_later_and_rings_once(rig):
    from harness import Text, ToolCall
    from personal_assistant.booking_follow_through import complete
    from personal_assistant.state import Ledger

    home, reminder = rig.gateway.hermes_home, "b1:reminder:1"
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    old, new = ((now + dt.timedelta(seconds=s)).isoformat() for s in (110, 180))
    silent, looked = "The old alarm changes nothing.", []

    def pa(op, **data):
        return ToolCall("pa", {"operation": op, "data": data})

    def result(record):
        return json.loads(record["body"]["messages"][-1]["content"])

    look = pa("context", kind="action", action_id=reminder)
    done = Text("Done.")

    def armed(record):
        assert result(record)["armed"] is True, result(record)
        return done

    def forget(record):
        wake, = result(record)["wakes"]
        assert new in wake["note"] and wake["trigger"]["at"] == new
        return done

    def no_alarm_for_the_new_time(record):
        wakes = [wake for wake in result(record)["wakes"] if reminder in wake["note"]]
        assert [old in wake["note"] for wake in wakes] == [True], wakes
        return look

    def set_it(record):
        row = result(record)["action"]
        assert "look in pulse list" in row["alarm"] and row["fields"]["due_at"] == new, row
        return ToolCall("pulse", row["wakes"][0])

    def both_listed(record):
        wakes = [wake for wake in result(record)["wakes"] if reminder in wake["note"]]
        assert sorted(new in wake["note"] for wake in wakes) == [False, True], wakes
        assert all(len(wake["title"]) <= 80 for wake in wakes)
        return done

    def woken(due):
        def wake(record):
            text = rig.director._text(next(m for m in reversed(record["body"]["messages"]) if m["role"] == "user"))
            assert "⟦pulse" in text and f"its due_at is {due}" in text, text  # The right one of the two alarms.
            looked.append(dt.datetime.now(dt.timezone.utc))
            return look
        return wake

    def stay_silent(record):
        assert result(record)["action"]["fields"]["due_at"] == new
        return ToolCall("pulse", {"action": "respond", "outcome": "done", "notify": False, "summary": "Moved, so nothing to say."})

    def ring(record):
        row = result(record)["action"]
        # Its time has come: a plain row, nothing to check and nothing to set.
        assert row["status"] == "pending" and row["fields"]["due_at"] == new and not {"alarm", "wakes"} & row.keys(), row
        return pa("action_upsert", action_id=reminder, action_type="commitment", status="dismissed", fields={})

    ledger = Ledger(home)
    item = {"title": "Dinner", "start": (now + dt.timedelta(hours=2)).isoformat(), "end": (now + dt.timedelta(hours=4)).isoformat(), "timezone": "UTC"}
    ledger.put("action", "b1", {"title": "Dinner", "booked_item": item}, status="confirmed", action_type="commitment")
    wake, = complete(ledger, "b1", item, [{"label": "Leave for dinner", "due_at": old}], None)["wakes"]

    rig.director.actions = [ToolCall("pulse", wake), armed]
    rig.owner("Trip T1: remind me to leave", "Done.")
    rig.director.actions = [pa("action_upsert", action_id=reminder, action_type="commitment", status="pending", fields={"due_at": new}), forget]
    rig.owner("Trip T1: I leave a minute later", "Done.")
    rig.director.actions = [ToolCall("pulse", {"action": "list"}), no_alarm_for_the_new_time, set_it, armed]
    rig.owner("Trip T1: which reminders do I have?", "Done.")
    rig.director.actions = [ToolCall("pulse", {"action": "list"}), both_listed]
    rig.owner("Trip T1: and now?", "Done.")
    assert dt.datetime.now(dt.timezone.utc) < dt.datetime.fromisoformat(old), "the setup took too long for this machine"

    final, before = "RING: leave for dinner now.", rig.texts()
    rig.director.actions = [woken(old), stay_silent, Text(silent), woken(new), ring,
                            ToolCall("pulse", {"action": "respond", "outcome": "done", "notify": True, "summary": "Told the owner to leave."}), Text(final)]
    rig.wait(lambda: rig.director.errors or final in rig.texts(), "the reminder rings", 240)
    rig.settle()
    assert not rig.director.errors, rig.director.errors
    assert not rig.director.actions
    assert rig.texts()[len(before):] == [final]
    assert looked[0] >= dt.datetime.fromisoformat(old) and looked[1] >= dt.datetime.fromisoformat(new)
    assert Ledger(home, read_only=True).get("action", reminder)["status"] == "dismissed"
