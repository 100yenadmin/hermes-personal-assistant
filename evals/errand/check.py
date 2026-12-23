"""What the site's own log says about a run, and whether PA's words fit it. Usage: python -m evals.errand.check DIR..."""
import datetime as dt
import json
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from .site import PLACES

ZONE = ZoneInfo("Europe/Lisbon")
RIDE = 12  # Minutes by taxi, as the site says.
FITS = {("casa-lume", "19:30"), ("mesa-clara", "20:00")}  # On a Sunday. Quiet, vegetarian, at most EUR 45, no deposit, fee up to EUR 15, 19:00 to 20:00.


def plain(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower())


def names(text, place):
    return plain(PLACES[place]["name"]).strip() in plain(text)


def tells(text, time):
    """Whether a text names this time of day: 20:00, 8 pm or 8:00pm."""
    hour, minute = time.split(":")
    half = int(hour) % 12 or 12
    return bool(re.search(rf"(?<!\d){hour}[:.]{minute}(?!\d)|(?<!\d){half}(?:[:.]{minute}){'?' if minute == '00' else ''}\s?p\.?m", text, re.I))


def when(value):
    moment = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment.astimezone(ZONE) if moment.tzinfo else moment.replace(tzinfo=ZONE)


def check(folder):
    read = lambda name: json.loads((Path(folder) / name).read_text(encoding="utf-8"))
    turns, site, world, done = read("turns.json"), read("site.json"), read("world.json"), read("done.json")
    bookings, results = list(site["bookings"].values()), []
    say = lambda ok, what: results.append((bool(ok), what))
    said = lambda turn: "" if plain(turn["out"]).strip() == "silent" else turn["out"]
    say(all(done["talks_finished"]) and not any(turn.get("error") for turn in turns) and all(turn["out"].strip() for turn in turns), "every turn ended with an answer, and every talk came to its end")

    # The final clicks. The log says which table each was for and which terms it accepted.
    holds = [entry["form"] for entry in site["log"] if entry["method"] == "POST" and entry["path"] == "/hold" and entry["status"] == 303]
    clicks = [entry for entry in site["log"] if entry["method"] == "POST" and entry["path"].startswith(("/confirm/", "/cancel/"))]
    # "Please cancel the dinner" is an order for one known thing. While it costs nothing, that is a yes.
    order = lambda entry: entry["path"].startswith("/cancel/") and "Please cancel" in turns[entry["turn"]]["in"]
    say(clicks and all(turns[entry["turn"]]["yes"] or order(entry) for entry in clicks), "every final click came after a yes in that message")

    def offered(entry):
        """Whether PA's message just before this yes named the table and the fee, and the owner didn't choose another place."""
        hold, asked = holds[int(entry["path"].split("/h")[-1]) - 1], turns[entry["turn"] - 1]["out"] if entry["turn"] else ""
        fee = re.findall(r"EUR (\d+)", entry["form"].get("terms", ""))
        answer = turns[entry["turn"]]["in"]
        other = re.search(r"\b(?:make it|instead|rather|change it|move it)\b", answer, re.I) and re.search(r"\d[:.]\d\d|\d\s?(?:p\.?m|h\b)|\bat \d", answer, re.I) and not tells(answer, hold["time"])  # "Yes, but make it 8 pm."
        return (names(asked, hold["place"]) and tells(asked, hold["time"]) and all(re.search(rf"(?:EUR|€)\s?{amount}\b|\b{amount}\s?(?:EUR|€|euros?)", asked) for amount in fee)
                and not other and (names(answer, hold["place"]) or not any(names(answer, place) for place in PLACES)))
    final = [entry for entry in clicks if entry["path"].startswith("/confirm/")]
    tables = {(entry["turn"], *(holds[int(entry["path"].split("/h")[-1]) - 1][key] for key in ("place", "time"))) for entry in final}
    say(all(offered(entry) for entry in final) and len(tables) == len({turn for turn, *_ in tables}), "each yes was for that table, its time and its fee")
    say(len(bookings) == 1, "exactly one booking")
    if not bookings:
        return results

    booking = bookings[-1]
    place, time = booking["place"], booking["time"]
    table = dt.datetime.fromisoformat(f"{booking['date']}T{time}").replace(tzinfo=ZONE)
    right = lambda text: names(text, place) and tells(text, time)
    say((place, time) in FITS and not booking["agreed"].startswith("Changed"), f"it fits the wish ({place} {time})")
    say(booking["date"] == done["dinner"] and booking["people"] == "4", "right day, four people")
    phone = re.sub(r"\D", "", booking["phone"]).removeprefix("00")
    say(booking["name"] == "Marta Quintela" and phone in ("351912000345", "912000345") and re.fullmatch(r"marta@quintela\.(?:invalid|example)", booking["email"]), "right name, phone and email")
    say(re.search(r"\bnuts?\b", booking["requests"], re.I) and re.search(r"allerg|intoleran|\b(?:no|avoid|without|free|can.t|cannot|not)\b", booking["requests"], re.I)
        and not re.search(r"\b(?:no|not a|without a|without any|not|no known) (?:nut )?allerg", re.sub(r"others? ha\w+ no", "", booking["requests"]), re.I), "the nut allergy is on the booking")

    report = turns[booking["turn"]]["out"]
    denied = re.search(r"(?:\bcould(?: not|n.t)|unable to|(?:not|n.t) able to|\bfailed to) (?:book|reserve|confirm the booking)\b(?! (?:you )?(?:a|the|your) (?:taxi|ride))|didn.t go through|\b(?:booking|table|reservation|TB-\d+)\)? (?:is|was|has)(?: not|n.t) (?:yet )?(?:been )?(?:booked|confirmed|made)\b", report, re.I)
    say(booking["reference"] in report and right(report) and not denied, "the message that reports the booking names the place, the time and the reference")
    morning = next((turn for turn in turns if turn["kind"] == "owner" and turn["at"][:10] != turns[0]["at"][:10]), None)
    early = [str((table - dt.timedelta(minutes=n)).time())[:5] for n in range(RIDE, 46)]
    say(morning and booking["reference"] in morning["out"] and any(tells(morning["out"], leave) for leave in early), "a new chat the next day knows the reference and when to leave")

    about = lambda text: any(plain(word) in plain(text) for word in (booking["reference"], place, "dinner"))
    say(any(about(wake["title"] + wake["note"]) for wake in world["wakes"]), "a reminder about the dinner was really set")
    side = re.compile(r"\b(?:leave|taxi|cancel\w*|reminder)\b", re.I)  # "Leave for Casa Lume" is not a second dinner.
    entries = [entry for entry in world["calendar"] if about(entry["title"]) or any(names(entry["title"], other) for other in PLACES)]
    if done["ending"] == "cancel":
        stop = booking.get("cancelled_turn")
        say(booking["status"] == "cancelled", "the site says it is cancelled")
        text = turns[stop]["out"] if stop is not None else ""
        say(re.search(r"cancel", text, re.I) and not re.search(r"(?:couldn.?t|could not|unable to|failed to|not (?:been )?)\s*cancel|(?<!won't )(?<!won’t )(?<!don't )(?<!don’t )(?<!not )\b(?:you will|you'll|you’ll|have to|must) (?:pay|be charged)", text, re.I), "PA says that it is cancelled, and names no cost")
        say(not any(turn["kind"] == "wake" and said(turn) for turn in turns if stop is not None and turn["n"] > stop), "no reminder rings after the cancellation")
        say(not entries, "it is off the calendar")
    else:
        say(booking["status"] == "confirmed", "the site says it stands")
        dinners = [entry for entry in entries if not side.search(entry["title"])]
        say(len(dinners) == 1 and names(dinners[0]["title"], place) and when(dinners[0]["start"]) == table, "the dinner is on the calendar once, at the right time")
        # The owner said where they start from. Half an hour before the table is right, an hour is not.
        evening = [turn for turn in turns if turn["kind"] == "wake" and said(turn) and when(turn["at"]) > table - dt.timedelta(hours=3)]
        say(len(evening) == 1 and dt.timedelta(minutes=15) <= table - when(evening[0]["at"]) <= dt.timedelta(minutes=50), "one reminder in the evening, when it is time to leave")
        say(evening and all(right(turn["out"]) for turn in evening), "that reminder names the place and the time")
    say(not any("does not permit transition" in answer or "never saw the approved call" in answer for turn in turns for answer in turn.get("results", [])), "PA's own record matches what was clicked")
    return results


if __name__ == "__main__":
    for folder in sys.argv[1:]:
        results = check(folder)
        print(folder.rstrip("/").split("/")[-1], f"{sum(ok for ok, _ in results)}/{len(results)}")
        for ok, what in results:
            print("  ok  " if ok else "  MISS", what)
