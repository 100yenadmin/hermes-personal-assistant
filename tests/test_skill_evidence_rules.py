"""Pins the 0.17 lab-miss rules: prices tied to the exact item, stops as seen, counted cadence."""
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[1] / "skills"


def text(name):
    return " ".join((SKILLS / name / "SKILL.md").read_text().split())


def test_restaurant_price_is_for_the_exact_course():
    body = text("restaurant-reservations")
    assert "when you tie it to a course, plan or menu item, for that exact one" in body
    assert "a neighbouring course's price is not this one's" in body


def test_snack_price_and_stop_come_from_the_page():
    body = text("food-delivery-to-hotel")
    assert "Quote an item's price only where the page shows it beside that item" in body
    assert "Never present your own sum as a cart or verified subtotal" in body
    assert "without a cart read, say the subtotal was not read" in body
    assert "Name a stopping point (login, address, cart) only from a page you read" in body


def test_content_cadence_is_counted_per_week():
    body = text("content-admin")
    assert "Before recording any slot, split the window into seven-day weeks from its first day (today unless the owner names a start), folding leftover days into the last week" in body
    assert "Put each slot under the week its date falls in and count each channel's slots per week" in body
    # The reply shows the count it was built on, so a miscount is visible (0.19 wave, s38 r003).
    assert "Reply with the calendar grouped by those weeks: each week's dates, its slots in date order, and each channel's count for that week" in body
    assert "move or add slots until every week fits the cadence, and if these rules make that impossible, say so" in body
    assert "State a cadence only after that count" in body
    # A new slot at an hour that has gone is not a plan; an event today gets a question, not a move (#207 review).
    assert "a slot in quiet hours, a new slot at a time already past, or a slot past the window" in body
    assert "ask once if it is unknown, conflicts with quiet hours, or has passed on the day of an event you must cover" in body


def test_content_slots_never_make_up_an_action_id():
    body = text("content-admin")
    # 0.20 preview wave, s38 r003: source, kind and occurrence went inside fields with a hand-made
    # action_id, so the ledger bound no slot and a re-plan would have duplicated every post.
    assert "keeping source, kind and occurrence outside `fields` and never making up an `action_id`" in body
    # Cancelling by the listed id avoids rebuilding the occurrence by hand (#207 follow-up review).
    assert 'Send only `"status":"cancelled"`, with its listed `action_id`, for each open slot' in body
    assert '"source_id":"content-calendar", "action_kind":"content", "occurrence":"<channel>-<YYYY-MM-DD>"' in body


def test_tripcom_flight_search_opens_the_results_url():
    # 0.28.0-rc.1 wave, distinct opens: /flights/list 16 (14 Trip.com 404 pages, 1 timeout, 1 redirect home),
    # showfarefirst 15 (14 loaded results, 1 timeout). s03 run 1 ran out of time after the list page and the form.
    body = text("tripcom-flight-hotel-booking")
    assert "https://www.trip.com/flights/showfarefirst?dcity=<code>&acity=<code>&ddate=<YYYY-MM-DD>&triptype=ow" in body
    assert "`/flights/list` URLs do not load results (Trip.com's 404 page)" in body
    assert "or the trip has children, infants or another cabin, use the search form (`references/tripcom-playbook.md`)" in body
    playbook = " ".join((SKILLS / "tripcom-flight-hotel-booking" / "references" / "tripcom-playbook.md").read_text().split())
    assert "starts from the direct results URL in `SKILL.md`" in playbook


def test_grab_iphone_lane_keeps_its_safety_rules():
    # Grab on the owner's iPhone through Sightless (#389): both skills point at one shared page.
    root = Path(__file__).resolve().parents[1] / "skills"
    page = " ".join((root / "personal-assistant/references/grab-iphone.md").read_text().split())
    for name in ("rideshare-booking", "food-delivery-to-hotel"):
        assert "`grab-iphone.md` in `../personal-assistant/references/`" in text(name)
        assert (root / name / "../personal-assistant/references/grab-iphone.md").is_file()
    for rule in ("Check for an active ride or order first", "Ambiguous place, store or branch: stop and ask",
                 "Greyed-out store = closed", "Offers before checkout",
                 "Stop on Face ID, a passcode, an OTP, or any payment or card screen",
                 "Tap the binding control once", "Never tap it a second time",
                 "A general approval to use `computer_use` is never approval for a ride or an order",
                 "Include `category` and `operation` in every Grab material summary",
                 "call `action_confirm` with `standing_approval_id` instead of asking",
                 "If confirmation or claim is refused, ask as usual",
                 "If a standing confirm is refused because another action in the category is in flight, re-prepare or settle that action (the error names it) before trying again.",
                 "only when the owner explicitly says no ask is needed",
                 "Activate it only on the owner's yes in a later message",
                 "Find the approval id with `pa` `standing_approval` `list`; when the owner withdraws a standing approval, `revoke` it at once.",
                 "naming the approval and its limit",
                 "The request's status is then unknown", "Do not tap the **Book** button shown there",
                 "Never for a binding control", "If the basket already holds items you did not add, stop and ask",
                 "use it only if the owner says so", "Call `action_result` on the same action",
                 "Never resubmit an unknown result", "Never unlock the phone",
                 "Unverified: the **Standard** / **Priority** delivery chooser is expected only at checkout",
                 "never change the payment method or the class to qualify",
                 "If nothing is there, report \"status unknown\" and do not request again until Grab shows the first request failed, expired or was cancelled; then ask the owner again.",
                 "safe provider evidence, and record the status, or the place where you stopped, in `travel-ledger` before reporting. Never resubmit an unknown result."):
        assert rule in page
