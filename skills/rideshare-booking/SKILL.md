---
name: rideshare-booking
description: Use to prepare and request Uber, Lyft, Grab, taxi, or rideshare trips after final confirmation, including Grab rides on the owner's iPhone, including pickup/dropoff, fare estimate, pickup zone, luggage, surge, and payment descriptor.
metadata:
  openclaw:
    skillKey: rideshare-booking
  hermes:
    category: travel
    tags: ["travel", "rideshare", "uber", "grab", "ground-transport", "confirmation"]
---

# Rideshare Booking

Read `reporting.md` in `../personal-assistant/references/` (relative to this skill directory) for reporting, bridge recovery, progress and pre-send checks.

Every `references/...` path in this skill is relative to this skill directory.

Prepare ground transportation and ask before the final ride request.

## Read

- `references/ground-food-playbook.md` for rideshare steps.
- `references/standing-orders.md` for final confirmation rules.
- `references/browser-auth.md` for account and browser handling.
- `references/japan-korea.md` for trips in Japan or Korea (local providers and which need the user's app, login or phone).
- `grab-iphone.md` in `../personal-assistant/references/` for Grab rides on the owner's iPhone through Sightless: the screen map and the rules for every Grab ride or order.
- `travel-ledger` for ride action records, fare/payment readiness, pickup/dropoff proof, and request status.

## Workflow

1. Determine pickup, dropoff, local time, passenger count, luggage, accessibility needs, and timing target.
2. Use flight/hotel/calendar facts to choose pickup zones, terminals, hotel entrances, or meeting addresses.
3. Open or log into the connected rideshare account using saved credentials, Browserbase, persistent browser profile, app lane, or Live Browser fallback.
4. Compare reasonable ride classes when available.
5. Verify fare estimate, surge, pickup pin, dropoff, ETA, payment descriptor, cancellation/no-show terms, and final button.
6. Build a final confirmation summary with kind `rideshare`, risk flags `final-ride-request` and `pickup-location`, plus a configured-payment flag when relevant. Update the `travel-ledger` action to `awaiting-final-confirmation`.
7. After confirmation, re-check fare and pickup zone. If fare materially changes, ask again; otherwise request the ride immediately.
8. Verify ride requested, driver status, pickup point, and ETA. Record the provider-visible ride status/proof in `travel-ledger` before reporting.

On a web route, for a future pickup, set the date and time with the site's pickup-time or schedule control, then continue to the price or login step. If you still see no fare, name what stopped you in the site's own words (a login, the date not offered, an error). Label a ride-now price as not for the requested time. A fare that was neither shown on a page you opened nor given by the owner is unknown. A search result's snippet is not a page you opened: open the page before you give its fare.
If a pickup or dropoff field resets or switches city after two tries, stop retrying it; that counts as no fare shown. Once the booking page shows no fare for that time, open the provider's own public route or fare-estimate page, if it has one, before you reply (Uber has city route pages, such as an airport to a district; find the right one with a web search, then open it). If one search finds no such page on the provider's site, say so in the reply and give the next step below. If that page gives a typical fare, give it with that page's route and link, in the page's currency and with any date or period it states, labelled a typical fare, not a quote for the requested pickup; if its route ends nearby rather than at the destination, say so.

If you stop without a fare for the requested pickup, or earlier at a login, the user's app, no availability or a blocked site, record that stop in `travel-ledger` before replying: the stopping URL, what is prepared, what is missing and the next step. Put the next step in the reply too. It must be something other than retrying the page or field that stopped you, or an app that already showed no availability or an error: the user opening the provider's app and entering the pickup, dropoff, time and class (`references/japan-korea.md` says which providers need the user's app, login or phone, and what to stage), another provider, or what you need from the user.

## Grab on the owner's iPhone

When the owner asks for a Grab ride and their iPhone is mirrored in Sightless, follow `grab-iphone.md`. Check for an active ride first, stop and ask on an ambiguous destination, apply an offer before the request, and stop on Face ID, an OTP or a payment screen. Ask before the binding tap unless a standing limit the owner recorded covers this ride, then tap it once. Workflow steps 6–8 still apply: the final confirmation summary, the re-check, and the `travel-ledger` record.

## Must Not

- Do not request a ride before the final-state confirmation. The one exception is a Grab ride inside a standing limit the owner recorded (see `grab-iphone.md`).
- Do not change account, phone, payment, safety, or profile settings without a final-state confirmation.
- Do not share sensitive location history beyond the active trip need.
