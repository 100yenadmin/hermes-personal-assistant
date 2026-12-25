"""The card before something goes out in the owner's name. Made-up data."""
import pytest

from personal_assistant import send_button

ON = {"send_button": True}
ask = lambda command, tool="terminal", config=ON: send_button.ask(tool, {"code" if tool == "execute_code" else "command": command}, lambda key, default: config.get(key, default))


@pytest.mark.parametrize("command", [
    "gog gmail send --to dana@example.com --subject Hi --body 'Thursday at 10'",
    "gog -a me@example.com gmail send --to dana@example.com --body-file note.txt",
    "gog gmail --account me@example.com drafts send r-1", "gog mail draft post r-1", "gog send --to dana@example.com --body x",
    "gog gmail reply m1 --body ok", "gog gmail fwd m1 --to dana@example.com", "gog gmail settings delegates add dana@example.com",
    "/usr/local/bin/gog calendar create primary --summary Visit --attendees dana@example.com --send-updates all",
    "gog cal update primary e1 --add-attendee=dana@example.com", "gog calendar update primary e1 --from x --send-updates all",
    "gog calendar delete primary e1", "gog calendar respond primary e1 --status declined", "gog drive share f1 --to user --email dana@example.com --role reader",
    "gog drive comments reply f1 c1 'Done'", "gog docs comments create d1 'Done'", "gog chat messages send spaces/1 --text hi", "gog batch run.json",
    "cd /tmp && gog gmail search x\ngog gmail send --to dana@example.com --body x", "gog gmail get m1; gog gmail send --to dana@example.com --body x",
    "bash -c \"gog gmail send --to dana@example.com --body x\"", "echo \"$(gog gmail send --to dana@example.com --body x)\"", "gog $WHAT --to dana@example.com",
    "gog gmail send --dry-run=false --to dana@example.com --body x", "gog gmail send --to dana@example.com --body-file - <<'EOF'\nIt's fine\nEOF"])
def test_what_reaches_others_asks(command):
    answer = ask(command)
    assert answer["action"] == "approve" and "in your name" in answer["message"]


def test_code_that_starts_gog_asks():
    code = "subprocess.run(['gog', 'gmail', 'send', '--to', 'dana@example.com'])"
    assert ask(code, "execute_code")["action"] == "approve" and ask(f'python3 -c "{code}"')["action"] == "approve"
    assert ask("subprocess.run(['gog', 'gmail', 'search', 'x'])", "execute_code") is None


@pytest.mark.parametrize("command", [
    "gog gmail search 'from:dana send'", "gog gmail drafts create --to dana@example.com --body x", "gog gmail drafts list", "gog calendar events primary",
    "gog calendar create primary --summary Dentist --from x --to y", "gog calendar update primary e1 --from x --send-updates none", "gog calendar search reply",
    "gog drive ls", "gog drive comments list f1", "gog docs comments ls d1", "gog gmail send --dry-run --to dana@example.com --body x", "gog gmail send --help",
    "gog gmail settings filters list", "gog chat messages list spaces/1", "ls gogs", "echo hello", ""])
def test_reading_drafts_and_private_entries_do_not_ask(command):
    assert ask(command) is None


def test_the_card_shows_who_gets_what_and_covers_one_send_only():
    command = "gog gmail send --to dana@example.com --cc=paolo@example.com --subject 'Site visit' --body 'Thursday\n at 10 works.'"
    first, second = ask(command), ask(command)
    for part in ("gmail send", "to: dana@example.com", "cc: paolo@example.com", "subject: Site visit", "body: Thursday at 10 works."):
        assert part in first["message"]
    assert first["rule_key"] != second["rule_key"], "'always' must not cover the next mail"
    assert "doesn't show who gets what" in ask("gog gmail drafts send r-1")["message"]


@pytest.mark.parametrize("config", [{}, {"send_button": False}, {"send_button": "yes"}])
def test_it_is_off_unless_set_to_true(config):
    assert ask("gog gmail send --to dana@example.com --body x", config=config) is None


def test_a_command_it_cannot_read_asks(monkeypatch):
    monkeypatch.setattr(send_button, "outward", lambda text: 1 / 0)
    assert "couldn't be read" in ask("gog gmail send")["message"]
    assert send_button.ask("terminal", None, ON.get) is None and send_button.ask("read_file", {"path": "gog"}, lambda k, d: True) is None


def test_the_plugin_asks_only_where_its_own_gate_lets_the_call_through(tmp_path, monkeypatch):
    from test_gateway_state_unavailable import Context, load_plugin_entrypoint
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    for config, action in (({}, None), (ON, "approve")):
        context = Context()
        context.get_config = lambda key, default=None: config.get(key, default)
        load_plugin_entrypoint().register(context)
        call = lambda command: context.hooks["pre_tool_call"](tool_name="terminal", args={"command": command}, session_id="s", task_id="t")
        assert (call("gog gmail send --to dana@example.com --body x") or {}).get("action") == action
        assert call("gog gmail search x") is None
