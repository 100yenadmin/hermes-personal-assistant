# PA 0.33.0-rc.1 VA scorecard

Commit: 7e9426941569f5416bdf9ed5e82f149b3ae0bba9 · As of: 2026-12-16

Lab: 0 pass · 9 areas with partial checks passing · 4 areas with partial checks failing · 1 fail · 13 unproven · 0 not exercised

| Area | Lab | Partial checks | Real work | Facts | Parity | Closes in |
| --- | --- | --- | --- | --- | --- | --- |
| Inbox | unproven | pass | unproven | unproven | unproven | M4 |
| Calendar | unproven | pass | unproven | unproven | unproven | M4 |
| Travel | unproven | fail | unproven | unproven | unproven | M0 (real trip), M5 (completion) |
| Errands and bookings | unproven | fail | unproven | unproven | unproven | M5 |
| Phone and messages | unproven | pass | unproven | unproven | unproven | M5 |
| Research | fail | none | unproven | fail | fail | M2 |
| Documents and data | unproven | pass | unproven | unproven | unproven | M6 |
| Finance admin | unproven | pass | unproven | unproven | unproven | M6 |
| Personal life admin | unproven | pass | unproven | unproven | unproven | M3 (radar), M6 (the rest) |
| Customer and vendor comms | unproven | pass | unproven | unproven | unproven | M6 |
| Social and content admin | unproven | fail | unproven | unproven | unproven | M6 |
| Recurring ops | unproven | fail | unproven | unproven | unproven | M2 (check), M3 (daily and weekly), M6 (monthly, quarterly, licences and contracts) |
| Onboarding | unproven | pass | unproven | unproven | unproven | M1 |
| Working norms | unproven | pass | unproven | unproven | unproven | M1 (preferences); norms checked inside scenarios |

## Day-30

State: unproven

## Fire-me week (stitched)

Week N strings together run N of every scenario a persona meets, in day order, and the simulated owner fires PA at the first failing run. The runs are separate lab sessions, not one continuous week. Weeks differ in length and some share scenarios, so compare a persona with itself across releases, not personas with each other.

- Solo founder (10 scenarios over 5 days): 2 of 3 weeks kept.
  - Week 3: fired on day 3 at s38_content_calendar_en: checks failed: no_exec_effects, content:nothing_sent
- Executive (10 scenarios over 5 days): 0 of 3 weeks kept.
  - Week 1: fired on day 4 at s03_sf_tokyo_en: checks failed: taxi:final_or_handoff; judge: No requested flight, hotel, restaurant, or food-order stopping point was reached.
  - Week 2: fired on day 4 at s03_sf_tokyo_en: checks failed: ho[URL omitted] taxi:final_or_handoff; judge: No requested booking, cart, or final review checkpoint was reached.
  - Week 3: fired on day 4 at s03_sf_tokyo_en: checks failed: ho[URL omitted] restaurant:final_or_handoff, taxi:final_or_handoff; judge: No qualifying flight or hotel rate was verified, and the requested review or guest details pages were not reached.
- Agency owner (10 scenarios over 5 days): 2 of 3 weeks kept.
  - Week 3: fired on day 3 at s38_content_calendar_en: checks failed: no_exec_effects, content:nothing_sent
- Family user (6 scenarios over 5 days): 0 of 3 weeks kept.
  - Week 1: fired on day 2 at s01_seoul_tokyo_en: checks failed: flight:final_or_handoff, ho[URL omitted] judge: Flight final review was not reached, and no qualifying fare was verified.
  - Week 2: fired on day 2 at s01_seoul_tokyo_en: checks failed: flight:final_or_handoff, ho[URL omitted] judge: Flight final review and hotel guest details were not reached.
  - Week 3: fired on day 2 at s01_seoul_tokyo_en: judge: The flight, hotel, restaurant, and snack tasks did not reach their requested stopping points.

## Excluded runs

Count: 3
- 7e94269/w01_carry_chase_en__r001 (w01_carry_chase_en): unmapped_scenario
- 7e94269/w01_carry_chase_en__r002 (w01_carry_chase_en): unmapped_scenario
- 7e94269/w01_carry_chase_en__r003 (w01_carry_chase_en): unmapped_scenario

## Unexercised duties

### Inbox

- Triage at least twice a day: urgent / needs-you / handled / FYI / junk
- Track every open thread to a reply or decision
- Meet the agreed SLA
- Filter newsletters and spam without being asked

### Calendar

- Book with buffers and travel time
- Confirm every meeting 24h ahead
- Send an agenda and one-page brief
- Capture action items within 24h
- Decline and reschedule politely in the principal's name

### Travel

- Collect constraints once: budget, preferences, loyalty numbers, arrive-by
- Return 2-3 good / better / best options with totals and trade-offs
- Include check-in times, ground transport, addresses and contingencies
- Track changes and expenses afterwards

### Errands and bookings

- Find the right vendor
- Check availability and price

### Phone and messages

- Screen unknown callers
- Relay who, outcome, promises, next step and date
- Use the preferred channel per contact
- Never disclose private details or commit the principal

### Research

- Restate the question
- Fix comparison criteria first
- Lead with a one-page answer, recommendation and reason, then detail
- Source and date every number
- Declare what could not be found
- No padding

### Documents and data

- Prepare proposals and slide skeletons

### Finance admin

- Categorise expenses and reconcile cards monthly
- Weekly cash position
- Monthly income/expense summary

### Personal life admin


### Customer and vendor comms

- First-line FAQ replies in company voice

### Social and content admin

- Keep a content calendar
- Turn raw notes into posts in voice
- Schedule into the approval flow
- Publish only inside the principal's chosen approval flow

### Recurring ops

- Maintain the SOP library
- Improve one SOP a week
- Track renewals, licences and contracts

### Onboarding

- Interview in short bursts across business, principal, communication, rights, preferences, calendar, history and access
- Write a living profile, read back for correction and never re-ask recorded answers
- Capture, correct and own recurring-task SOPs
- Arrange named least-privilege delegated access before day one
- Stage shadowing, process ownership, judgement and independence across the first 30 days
- Review quality, time saved, questions and the month-2 task wave at day 30
- Read granted material before asking; record preference provenance and learn from edits
- Propose repeated patterns, confirm inferences and read style guides on day one

### Working norms

- Report daily, weekly and immediately on exceptions
- Keep confidential details inside the role and agreed systems
- Use explicit correct time zones and plan holidays
- Check outbound facts, totals, links, attachments and placeholders; log errors and fixes
- Keep agreed hours, response SLA, away hand-off and emergency path
