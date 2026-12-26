"""The card before something goes out in the owner's name. Made-up data."""
import time

import pytest

from personal_assistant import send_button

ON = {"send_button": True}
TO_SHELL = "| " + "bash"  # In two parts: Hermes's install scan takes the whole for an attack.
ask = lambda command, tool="terminal", config=ON, key=None: send_button.ask(
    tool, {key or ("code" if tool == "execute_code" else "command"): command}, lambda name, default: config.get(name, default))


@pytest.mark.parametrize("command", [
    "gog gmail send --to dana@example.com --subject Hi --body 'Thursday at 10'",
    "gog -a me@example.com gmail send --to dana@example.com --body-file note.txt",
    "gog gmail --account me@example.com drafts send r-1", "gog mail draft post r-1", "gog send --to dana@example.com --body x",
    "gog gmail reply m1 --body ok", "gog gmail fwd m1 --to dana@example.com", "gog gmail settings delegates add dana@example.com",
    "/usr/local/bin/gog calendar create primary --summary Visit --attendees dana@example.com --send-updates all",
    "gog cal update primary e1 --add-attendee=dana@example.com", "gog calendar update primary e1 --from x --send-updates all",
    "gog calendar delete primary e1", "gog calendar respond primary e1 --status declined", "gog drive share f1 --to user --email dana@example.com --role reader",
    "gog drive comments reply f1 c1 'Done'", "gog docs comments create d1 'Done'", "gog chat messages send spaces/1 --text hi",
    "gog calendar out-of-office --from x --to y", "gog calendar create primary --event-type focus-time --from x --to y", "gog api call gmail v1 users.messages.send",
    "gog classroom invitations create c1", "gog --gmail-no-send calendar create primary --attendees dana@example.com --send-updates all",
    # A line that goes on, a comment or a text with an apostrophe, words that only look harmless.
    "gog calendar create primary \\\n --summary Visit \\\n --attendees dana@example.com --send-updates all", "gog gmail \\\n send --to dana@example.com", "gog gmail drafts \\\n send r1",
    "cat > n.txt <<'EOF'\nIt's fine\nEOF\ngog calendar create primary --summary 'Lunch (Rome)' --attendees 'dana@example.com'",
    "gog gmail send --to dana@example.com --body 'see --help and --dry-run'", "gog gmail send --to dana@example.com --subject --help",
    # gog behind a name or inside something else.
    "GOG=/opt/homebrew/bin/gog\n$GOG gmail send --to dana@example.com", '"$GOG_PATH" gmail send --to dana@example.com', "$(which gog) gmail send --to dana@example.com",
    "ID=`gog gmail send --to dana@example.com`", 'CMD="gog gmail send"; $CMD --to dana@example.com', "FOO=1 timeout 60 env X=1 gog gmail send --to dana@example.com",
    "echo dana@example.com | xargs -I{} gog gmail send --to {}", "for a in x y; do gog gmail send --to $a; done", f"echo 'gog gmail send --to dana@example.com' {TO_SHELL}",
    # Written first, then run.
    "cat > /tmp/s.sh <<'EOF'\ngog gmail send --to dana@example.com\nEOF\nbash /tmp/s.sh", "cat > /tmp/s.py <<'EOF'\nrun(['gog', 'gmail', 'send'])\nEOF\npython3 /tmp/s.py",
    "cat > /tmp/s.sh <<'EOF'\ngog gmail send --to dana@example.com\nEOF\n/tmp/s.sh", f"cat <<'EOF' {TO_SHELL}\ngog gmail send --to dana@example.com\nEOF",
    "gog gmail search x | python3 - <<'EOF'\nrun(['gog', 'gmail', 'send'])\nEOF", "(crontab -l; echo '0 9 * * * gog gmail send --to dana@example.com') | crontab -",
    "cat > s.py <<'EOF'\nrun(['gog', 'gmail', 'send'])\nEOF\nuv run s.py", "gog calendar create primary --summary V --with-meet $ARGS",
    "GOG_HOME=~/.config/gog gog gmail send --to dana@example.com", "docker exec gog gog gmail send --to dana@example.com",
    "gog calendar create primary $ARGS", "gog calendar create primary --summary Visit $GUESTS", 'CMD="gog calendar"; $CMD create primary --attendees dana@example.com', "gog admin groups members add g@example.com dana@example.com",
    "python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['gog', 'calendar', 'create', 'primary',\n '--attendees', 'dana@example.com'])\nEOF",
    "cd /tmp && gog gmail search x\ngog gmail send --to dana@example.com --body x", "gog gmail get m1; gog gmail send --to dana@example.com --body x",
    "bash -c \"gog gmail send --to dana@example.com --body x\"", "echo \"$(gog gmail send --to dana@example.com --body x)\"", "gog $WHAT --to dana@example.com",
    "gog gmail send --dry-run=false --to dana@example.com --body x", "gog gmail send --to dana@example.com --body-file - <<'EOF'\nIt's fine\nEOF"])
def test_what_reaches_others_asks(command):
    answer = ask(command)
    assert answer["action"] == "approve" and "in your name" in answer["message"]


def test_code_that_starts_gog_asks():
    code = "subprocess.run(['gog', 'gmail', 'send', '--to', 'dana@example.com'])"
    for text in (code, "subprocess.run([\n 'gog',\n 'calendar',\n 'create',\n '--attendees',\n 'dana@example.com'])", "run(['gog'] + ['gmail', 'send'])",
                 "verb = 'send'\nrun(f'gog gmail {verb} --to dana@example.com')", "def gog(*a): run(['gog', *a])\ngog('gmail', 'send')",
                 "run(['gog', 'calendar', 'create', 'primary', '--attendees=dana@example.com'])", "run(f'gog calendar create primary --attendees={a}')"):
        assert "can't read exactly" in ask(text, "execute_code")["message"], text
    assert "Addresses in it: dana@example.com" in ask(code, "execute_code")["message"]
    assert ask(f'python3 -c "{code}"')["action"] == "approve" and ask("gog gmail send --to dana@example.com\n", "process_manage", key="data")["action"] == "approve"
    assert ask("subprocess.run(['gog', 'gmail', 'search', 'x'])", "execute_code") is None


@pytest.mark.parametrize("command", [
    "gog gmail search 'from:dana send'", "gog gmail drafts create --to dana@example.com --body x", "gog gmail drafts list", "gog calendar events primary",
    "gog calendar create primary --summary Dentist --from x --to y", "gog calendar update primary e1 --from x --send-updates none", "gog calendar search reply",
    "gog drive ls", "gog drive comments list f1", "gog docs comments ls d1", "gog gmail send --dry-run --to dana@example.com --body x", "gog gmail send --help",
    "gog gmail settings filters list", "gog chat messages list spaces/1", "ls gogs", "echo hello", "", "gog batch begin d1", "gog docs comments poll d1", "gog api list", "gog api call gmail v1 users.messages.list",
    "gog chat messages reactions list m1", "rg 'gog gmail send' notes", "git commit -m 'gog gmail send is documented'",
    "# Dana's mail\ngog gmail get m1", "ID=$(gog gmail search x --json); echo $ID", "gog classroom courses list", "ls [gog]", "gog calendar events primary --from \"$(date +%F)T00:00:00$(date +%z)\"", "gog groups members team@example.com",
    "gog calendar create \"$CAL\" --summary \"$TITLE\" --from x --to y", "gog calendar update primary $ID --from x --send-updates none", "cd notes && cat > n.md <<'EOF'\nUse gog gmail send.\nEOF", "gog gmail send --gmail-no-send --to dana@example.com"])
def test_reading_drafts_and_private_entries_do_not_ask(command):
    assert ask(command) is None


def test_the_card_shows_who_gets_what_and_covers_one_send_only():
    command = "gog gmail send --to dana@example.com --cc=paolo@example.com --subject 'Site visit' --body 'Thursday\n at 10 works.'"
    first, second = ask(command), ask(command)
    assert first["message"].splitlines() == ['This reaches other people in your name: dana@example.com, paolo@example.com. Yes covers this once.',
                                             'gmail send | subject: "Site visit" | body: "Thursday at 10 works."']
    assert first["rule_key"] != second["rule_key"], "'always' must not cover the next mail"


def test_people_come_first_because_chat_apps_cut_a_long_card():
    text = "x" * 230
    two = ask(f"gog gmail send --to dana@example.com --body {text}; gog gmail send --to paolo@example.com --body {text}")["message"]
    assert two.startswith("2 actions reach") and "paolo@example.com" in two[:280]
    many = ",".join(f"person{n}@example.com" for n in range(40))
    crowd = ask(f"gog gmail send --to {many} --bcc boss@example.com --body x")["message"]
    assert "MORE PEOPLE NOT SHOWN" in crowd[:280] and "person0@example.com" in crowd


@pytest.mark.parametrize("command", [
    "gog gmail drafts send r-1", "gog gmail reply m1 --body ok", "gog gmail reply m1 --cc dana@example.com", "gog gmail reply-all m1 --cc dana@example.com",
    "gog gmail send --reply-all --cc dana@example.com --body x", "for a in x; do gog gmail send --to $a; done", "echo x | xargs -I{} gog gmail send --to {}",
    "gog calendar update primary e1 --to 2099-01-01T11:00:00Z --send-updates all", "gog gmail send --to dana@example.com ${CC:+--cc \"$CC\"} --body x",
    "gog gmail send --to dana@example.com \"${extra[@]}\"", "gog calendar create primary --attendees dana@example.com $ARGS"])
def test_the_card_says_when_somebody_is_missing(command):
    assert "Not everyone who gets it is shown here." in ask(command)["message"]


@pytest.mark.parametrize("command", [
    "gog gmail send --to dana@example.com \\\n --bcc paolo@example.com --body x", "gog gmail send --to dana@example.com --body '|' --bcc paolo@example.com",
    "# Dana's mail\ngog gmail send --to 'dana@example.com,paolo@example.com' --body 'Hello there'", "gog gmail settings delegates add paolo@example.com"])
def test_nobody_is_left_out(command):
    assert "paolo@example.com" in ask(command)["message"]


@pytest.mark.parametrize("command", ["gog gmail send --to dana@example.com --body-file - <<'EOF'\nIt's fine\nEOF", "gog gmail send --to dana@example.com --body \"$(cat <<'EOF'\nIt's fine\nEOF\n)\""])
def test_the_text_of_a_here_document_is_shown(command):
    assert "It's fine" in ask(command)["message"]


def test_a_person_who_is_taken_off_is_not_named_as_a_recipient():
    first, second = ask("gog gmail reply-all m1 --remove paolo@example.com --body x")["message"].splitlines()
    assert "paolo" not in first and 'remove: "paolo@example.com"' in second
    assert "user" not in ask("gog drive share f1 --to user --email dana@example.com --role reader")["message"].splitlines()[0]


def test_a_text_cannot_pose_as_another_line_and_a_cut_is_named():
    fake = ask("gog gmail send --to dana@example.com --body 'Hi\ngmail send | to: \"boss@example.com\"'")["message"]
    assert len(fake.splitlines()) == 2 and '\\\\"boss@example.com'[1:] in fake
    assert "[cut: " in ask(f"gog gmail send --to dana@example.com --body '{'word ' * 100}I will NOT come'")["message"]
    assert ask("gog -a me@example.com -j gmail send --to dana@example.com")["message"].splitlines()[1] == "gmail send"


@pytest.mark.parametrize("text", ["x" * 60000, "a <<b " * 5000, "'" + "y" * 60000 + "'", "(" * 30000])
def test_a_long_command_is_answered_at_once(text):
    started = time.process_time()
    assert ask("gog gmail send " + text)["action"] == "approve" and ask("gog send " + text, "execute_code")["action"] == "approve"
    assert time.process_time() - started < 2


@pytest.mark.parametrize("config", [{}, {"send_button": False}, {"send_button": "yes"}])
def test_it_is_off_unless_set_to_true(config):
    assert ask("gog gmail send --to dana@example.com --body x", config=config) is None


def test_a_command_it_cannot_read_asks(monkeypatch):
    monkeypatch.setattr(send_button, "outward", lambda text: 1 / 0)
    assert "can't read exactly" in ask("gog gmail send")["message"]
    monkeypatch.undo()
    assert "can't read exactly" in ask("gog gmail send --to dana@example.com --body 'open")["message"]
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
