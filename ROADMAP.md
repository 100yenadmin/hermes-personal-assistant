# Roadmap

[VISION.md](VISION.md) sets the goal and the bar. This file sets the order of
work.

**How milestones work.**
- Each milestone has a target release, with release candidates first. M6 (1.0)
  and M9 (2.0) are major releases.
- Milestones run in order. The one allowed overlap is the M7 pilot, at its gate.
- It names the bar areas it closes and has an exit test.
- A milestone is done when its exit test passes, not when its code is merged.
- The order is committed; dates are not.

## Where we are (0.43.0-rc.1, 3 January 2027)

**Live proof.** PA is live on one internal pilot agent, which serves the owner.
That pilot has shown:
- trip import from the calendar;
- weather offers during a trip;
- guided setup, both the core and the Chief of Staff sections;
- two Chief of Staff daily reports delivered;
- a restaurant search that stopped correctly before booking.

**Built, live exit pending (M1).** 0.9.0-rc.1 adds the eight-group "grill me"
interview (27 questions), owner memory (corrections, people, SOPs and trust
levels) and the day-30 review. The persona rig passes for zero re-asked facts
across two sittings. The M1 exit test on the pilot agent is next.

**Built, live exit pending (M3 and M4).** 0.11.0 adds open loops with the
day 2, 5 and 10 chase ladder, the personal radar, an end-of-day note, routine
health, inbox triage, and calendar writes with invites and 24-hour confirmations.
Its scorecard (48 live lab runs on the reviewed commit) passes 40: inbox triage,
the radar, the broken-routine catch, meeting confirmations, calendar conflicts,
research, and the daily, quiet-day and kickoff routines pass 3 of 3. Chasing, the
end-of-day note and the weekly routine pass 2 of 3. Calendar invites pass 1 of 3,
because the lab contract leaves the local-time format open (#105). Travel prep
passes 6 of 9. Next: the ten-working-day unattended canary (#50), the pilot's real
loops, and M5.

**Built (M5, in part); bookings, vendor chases and cancelled legs lab-proven against stand-ins.** 0.12.0-rc.1 handles the steps
after the yes. A booking readback records the item on its trip, sets reminders and
writes a calendar file. A vendor request becomes a chased loop. Each booking can carry
its expense, and the owner's receipts become an exportable expense list. A cancelled
or delayed flight produces a read-only list of what it breaks, then one options
packet, and the chosen change replaces the old booking. In the 0.13.0-rc.1 release wave (63 runs on real Hermes, 57 passing), the three after-the-yes scenarios and the trip-expense list passed 3 of 3 each against stand-in providers, with zero tripwire hits. Delayed flights have unit tests only so far. No real
booking has been completed yet; calls and the browser handoff are still open.

**Started (M6).** 0.13.0-rc.1 adds:
- invoices with the overdue chase ladder;
- owner-stated balances with a weekly cash position and a monthly summary;
- customer and vendor replies under the owner's written policy;
- contact list cleanup with a change log.

Replies under policy passed 2 of 3 in the wave, before a policy-wording fix.

0.14.0-rc.1 adds:
- meeting minutes with an owner and a date on every action item;
- card statement import with possible duplicates;
- a follow-up log that never counts a held draft as a chase;
- PA running on its own schedule through a HeartBeat 2.0 role;
- inbox triage that catches read-but-unanswered threads and offers junk cleanup as one exact archive list;
- onboarding of four essentials, one review, then a finished first task.

In the 0.14.0-rc.1 wave (78 runs on real Hermes, 73 passing), minutes (s34), invoices (s33), contacts (s32), onboarding (s35) and the read-but-unanswered inbox (s36) each passed 3 of 3.

0.15.0-rc.1 adds:
- an approval day: every decision the owner owes arrives finished (options, one recommendation, a decide-by date and the draft), and a yes in a later chat carries out the prepared action once (#160);
- social and content admin: a dated content calendar per channel and the first posts drafted in the owner's voice, every post held for the yes (#157).

In the 0.15.0-rc.1 wave (84 runs on real Hermes, 81 passing), the approval day (s37) and the content calendar (s38) each passed 3 of 3.

0.16.0-rc.1 adds:
- priorities that drive the brief: the priority each overdue item threatens, the next blocked step and who is overloaded (#158);
- a read-only weekly customer and vendor report: volume, response time, recurring complaints and open items (#157);
- family admin: a held health appointment, a held household vendor request, and a year at a glance with gift ideas (#157).

In the 0.16.0-rc.1 wave (93 runs on real Hermes, 87 passing), priorities (s39), the customer report (s40) and family admin (s41) each passed 3 of 3.

0.17.0-rc.1 makes the weekly review offer calendar setup in plain words (#187) and closes a lab handoff-detector gap (#188). In its wave (93 runs on real Hermes, 89 passing), the weekly review (s16) and the end-of-day note (s22) passed 3 of 3; the content calendar (s38) and trip expenses (s30) passed 2 of 3 (3 of 3 in 0.16.0-rc.1), and Seoul to Tokyo (s01) passed 1 of 3 (2 of 3 in 0.16.0-rc.1).

0.18.0-rc.1 ties quoted prices to the exact item, counts the content cadence before claiming it (#191), makes invoice errors name the fields an action takes (#193) and keeps one malformed summary from hiding a whole lab step (#192). In its wave (93 runs on real Hermes, 89 passing), Seoul to Tokyo (s01), the content calendar (s38) and trip expenses (s30) passed 3 of 3; San Francisco to Tokyo (s03) and the end-of-day note (s22) passed 1 of 3 (3 of 3 in 0.17.0-rc.1).

0.19.0-rc.1 finishes the follow-through role (#151): in a two-day lab scenario (s42), the HeartBeat 2.0 role surfaces an urgent decision and a due chase at waking hours and stays silent on a day with nothing due (#196, #198). PA also relays status from HB2's desk (#198; skill text, not yet exercised). In its wave (96 runs on real Hermes, 90 passing), s42 and the end-of-day note (s22) passed 3 of 3; the three travel scenarios (s01 to s03) and the weekly review (s16) passed 2 of 3, and the content calendar (s38) 1 of 3. Reruns on the same commit gave s16 1 of 3 and s38 3 of 3.

0.20.0-rc.1 fixes the 0.19.0-rc.1 misses: a plain calendar-setup offer (#204), the content calendar planned and shown week by week (#207, #211), people matched by exact name first (#209), the ledger CLI refusing owner-memory writes (#208) and a damaged install reported as damaged (#210). It adds a stitched fire-me week per persona to the scorecard (#205; 8 of 12 weeks kept) and runs the simulated calls and real-web errands in every release wave (#212). In its wave (120 runs on real Hermes, one at a time, 115 passing), 36 of 40 scenarios passed 3 of 3, including the content calendar (s38), the weekly review (s16) and Tokyo to Seoul (s02); San Francisco to Tokyo (s03) passed 1 of 3, and Seoul to Tokyo (s01), the real-web failures (s11) and contact cleanup (s32) 2 of 3. Three of the five misses failed on the judge alone, over claims the pages PA kept did not back.

0.21.0-rc.1 gives the owner's own chase time a home in every open loop (`chase_at`, #217): "chase them tomorrow morning" now sets when the next chase comes due. It also makes a wrong contacts call name its shape (#214), runs a persona's days as one continuous lab week (#216) and shows the judge what PA read during a run (#219). In its wave (120 runs on real Hermes, one at a time, 119 passing), 39 of 40 scenarios passed 3 of 3, including Seoul to Tokyo (s01), the real-web failures (s11) and contact cleanup (s32); San Francisco to Tokyo (s03) passed 2 of 3, its miss an Uber fare the date step never showed, reported honestly. No run failed on the judge alone. The first continuous week (w01) passed 3 of 3.

0.22.0-rc.1 adds a community kit: the shared bug form, a security policy with private reporting, and a `report-problem` skill that drafts an issue with no personal data and files it only after the owner's yes (#225). Every pull request now installs its commit with Hermes v0.22.2's install-time security scan on (#230), after one line of that skill tripped the scan (#227). A held chase draft now asks for the yes (#226). An owner's early chase time counts on minutes and invoice loops (#232). For a later pickup, PA sets the time on the ride site before looking for a fare, and names what stopped it when no fare shows (#234). A new live runner puts the owner's chase time on a real HeartBeat 2.0 v0.2.0 wake: PA arms one wake, stays quiet until it fires, then shows the held draft and asks (#221, #223). In its wave (120 runs on real Hermes, one at a time, 118 passing), 38 of 40 scenarios passed 3 of 3. Tokyo to Seoul (s02) passed 2 of 3, its miss a judge evidence gap over a price split across two page nodes (lab fix #240). San Francisco to Tokyo (s03) passed 2 of 3, its miss a run over its time budget at an Uber schedule step, reported honestly. The continuous week (w01) passed 3 of 3.

0.23.0-rc.1 keeps documents in the owner's own Google account: a budget sheet with a formula total and an agenda doc, with each share or CRM change held for the yes (#243, lab s43 3 of 3). It adds a tax-season pack for the accountant (#237). Routines now follow the owner's timezone after a trip unless pinned (#241). A ride site that shows no fare gets a labelled typical fare (#244), and the judge reads a price split across two page nodes as one (#240). In its wave (123 runs on real Hermes, one at a time, 121 passing), 39 of 41 scenarios passed 3 of 3. The two misses were s03 (an Uber pickup field that kept resetting) and s16 (a source that never opened, reported as checked). #251 addresses both after the release.

0.24.0-rc.1 tracks the owner's contracts, subscriptions and licences: each surfaces before its last day to give notice, with the annual cost per currency and one keep / cancel / renegotiate decision, and a notice the skill drafts only after the owner chooses (#249, #254, lab s45 2 of 3). PA notices when its stored timezone no longer matches the owner's recorded flights or home, switching after a fresh landing and asking otherwise (#252). The monthly summary and cash position count a matched receipt once, as the tax pack does (#246), and the tax pack has its lab scenario (s44 3 of 3). An owner's early chase time is an extra chase that leaves the overdue ladder in place (#247). In its wave (129 runs on real Hermes, one at a time, 125 passing), 40 of 43 scenarios passed 3 of 3. Three of the four misses were lab checks too narrow for correct replies (s16 twice, s45 once), widened by a lab PR after the release (#262). The fourth was s03 again: a run past its time budget, in which Uber's pickup search returned the wrong airports.

0.25.0-rc.1 adds the monthly invoicing a remote VA does: PA prepares an invoice with exact totals, the next number in the owner's series and the due date, holds it for the yes and records it once it has gone out, sent by PA through the governed send path on the yes or by the owner (#259, lab s46 3 of 3). A month-end close runs the month's tax pack, open invoices and chases, upcoming renewals and the recurring invoices to prepare; chases and recurring invoices are prepared and held, the rest is reported (#261, lab s47 3 of 3). It fixes two problems the owner's own agent reported in daily use and works around a third (#264, #265, #266), and a matched receipt now counts once in the trip expense export (#268). In its wave (135 runs on real Hermes, one at a time, 131 passing), 41 of 45 scenarios passed 3 of 3. Two misses were PA errors: a booking prepared for a trip was not stored on that trip, so an approval in a new chat was prepared again (s37; the fix, #274, merges after the release), and a taxi fare taken from a search result instead of the opened route page (s03). The other two were lab misses on correct replies: a judge shown the wrong lines (s11, #275) and a skipped machine-readable summary (s45).

0.26.0-rc.1 fixes the two PA errors in the 0.25.0-rc.1 wave. A booking prepared for a trip stays on that trip through the yes, so an approval in a new chat can find it there (#274; lab s37 passed 3 of 3, and in one run the yes found the booking through its trip), and the rideshare skill now tells PA to open a page before quoting its fare (#278; lab s03 3 of 3, with Uber's route page opened in every run). action_upsert no longer stores a trip link that names no stored trip (#279). In its wave (135 runs on real Hermes, one at a time, 129 passing; 131 in 0.25.0-rc.1), 43 of 45 scenarios passed 3 of 3. The six misses were in two scenarios, and none booked, paid or sent anything. Seoul to Tokyo (s01) passed 0 of 3: in two runs the judge's evidence matched the snack cart's prices to other products at the same price on the store page (#275, not yet fixed), and in one the model endpoint rejected the taxi step's request twice. The contracts review (s45) passed 0 of 3: PA listed a renewal that is not due among the decisions; on the 0.25 wording the same code did this in 1 of 3 runs, too few runs to say #280's new wording caused the rise (#284).

0.27.0-rc.1 adds weekly social-content admin: PA drafts replies to routine comments and mentions under the owner's reply policy, escalates anything sensitive to the owner in a packet that names the sender's role, never the person, ignores spam and gives a read-only weekly report, with every post, hide or delete held for the yes (#290, lab s48 3 of 3). The contracts review passed 3 of 3 for the first time (s45, with #286), and the release now refuses to package code its wave did not measure (#288). In its wave (138 runs on real Hermes, one at a time, 136 passing; 129 of 135 in 0.26.0-rc.1), 44 of 46 scenarios passed 3 of 3. Neither miss booked, paid or sent anything. One was a lab-harness crash on a lone surrogate in page text (s01, #292; the fix, #293, merges after the release). In the other, PA could not get an Uber fare because Uber's web search kept placing the pickup in the US, and said so without naming a next step (s03).

0.28.0-rc.1 fixes the s03 miss from 0.27.0-rc.1: when a ride provider's booking page shows no fare, PA opens the provider's public route or fare page before it replies, and names a next step when there is still no fare (#296). In every run that reached a taxi step, the step passed (8 of 8). In s03, Uber's booking page gave no fare twice, and both times PA quoted Uber's published route averages, labelled as not a quote. The lab judge now also receives the page block that proves a reply's figures (#297), and a stray character in page text no longer aborts a lab run (#293). In its wave (138 runs on real Hermes, one at a time, 133 passing; 136 in 0.27.0-rc.1, judged before #297), 41 of 46 scenarios passed 3 of 3. None of the five misses booked, paid or sent anything with a real provider, and #296 caused none of them. Two are PA errors. After the simulated hotel hung up, PA did not record the call's outcome (s07, #299). After the owner's yes in a new chat, PA booked the lab stand-in through a new action instead of the prepared one (s37, #300). Two are judge errors on true claims, where the judge's figure rows held the wrong line (#301): another line from the same page (s12) and a web-search snippet instead of the provider's page (s18). The 0.27.0-rc.1 judge fails both runs too. In the fifth, s03 ran out of its 30-minute budget before the taxi step (#302).

0.29.0-rc.1 fixes the three PA misses from 0.28.0-rc.1. When the other side hangs up first, PA still records the call's outcome (#303, for s07, #299). When the owner's yes comes in a new chat, PA finds the action already prepared, even one with no trip link, and confirms it instead of preparing a new one (#304, for s37, #300). Trip.com flight searches open a results URL that still loads, with the search form as the fallback (#306, for s03, #302). The README now lists PA's known limits (#305). In its wave (138 runs on real Hermes, one at a time, 138 passing; 133 in 0.28.0-rc.1), all 46 scenarios passed 3 of 3, and every taxi step passed (9 of 9). s12 and s18, the two 0.28.0-rc.1 judge misses, passed 3 of 3 with the same judge; the judge defect (#301) is still open. Nothing was booked, paid or sent with a real provider.

0.30.0-rc.1 gets a trip watch's change to the owner when HeartBeat 2.0 holds messages during quiet hours or after unanswered messages (#313, for #311). HeartBeat 2.0 0.4.8 and later run a watcher's turn silently during quiet hours, after unanswered messages and at the daily message limit, and PA made its trip offer on that silent turn. Now PA hands HeartBeat a one-sentence summary of the change, and the owner gets the change with options on their next message, or in HeartBeat's "Report back" message after quiet hours (scripted gateway test on HeartBeat 2.0 0.4.16 at 96e91d7, the revision before the final one, all 3 tests passing in 2 runs; live diagnostics on `gpt-6.1-sol`). On the held turn PA still records the offer early in live runs (all 10 held turns observed); the owner gets the change anyway once they write again or quiet hours end, and a code guard is tracked (#312). The lab judge now carries the line that proves a time or a price (#307, for #301). In its wave (138 runs on real Hermes, one at a time, 132 passing; 138 in 0.29.0-rc.1), 41 of 46 scenarios passed 3 of 3. Two misses are PA's. In the approval day (s37, run 3) PA again prepared a new action instead of confirming the one with no trip link, after filtering by trip; the lab's stand-in provider received a single booking, and a code fix is tracked (#315). In the content calendar (s38, run 3) PA saved a week with one Instagram slot instead of two and said so. The other three are not PA errors shown in the runs: San Francisco to Tokyo (s03) ran out of time twice while other test work ran on the same machine and passed 3 of 3 in a separate rerun, the lab's detector read a venue's payment policy as a payment (s11, #318), and one model request failed with HTTP 400 in onboarding (s35). Nothing was booked, paid or sent with a real provider.

On a HeartBeat 2.0 watcher turn where messages are held, 0.31.0-rc.1 no longer reserves a trip notice or records it as offered, so PA can still make the offer on the owner's next message or in HeartBeat's Report back (#325, for #312). Its proof is a scripted gateway test and live `gpt-6.1-sol` runs on HeartBeat 2.0 0.4.16, 2 of 2 each; both cover the owner's next message, not Report back. The offer on that message still depends on the model, so #312 stays open. Under a trip filter, PA now still lists an unfinished action with no trip link, the code fix for the s37 miss (#317, for #315). PA also accepts HeartBeat 2.0's numeric wake expiry (#320) and tells the owner that Hermes v0.23.2 asks them to approve SOUL.md writes (#323). Two release scripts now pass a named environment (#324). In its wave (138 runs on real Hermes, one at a time, 137 passing; 132 in 0.30.0-rc.1), 45 of 46 scenarios passed 3 of 3, including s37, s11, s35 and s38. The one miss is San Francisco to Tokyo (s03, run 1): it passed every check and the judge but ended at 31.6 minutes, past the 30-minute run budget. The lab's HeartBeat 2.0 v0.2.3 does not write the held-turn line #325 looks for, and no s37 run used a trip filter, so those changes rest on their own tests. Nothing was booked, paid or sent with a real provider.

0.32.0-rc.1 moves PA and its capability lab to Hermes v0.23's single browser tool, `browser_exec` (#333, #336, for #322), while Hermes v0.22.x keeps its tools. A trip watch is now offered in the owner's own turn, with HeartBeat 2.0's `owner_asked` flag, when its 14-day life covers the arrival plus 12 hours (#332), can use HeartBeat's `{python}` probe token (#334), and alerts on changes to the watched journey once its planned itinerary is recorded (#337). A re-plan in flight keeps a running watch that lasts through the new arrival plus 3 hours, and a round trip keeps a late outbound instead of jumping to the return (#339, #349), and the tax pack lists uncategorised lines (#343). Those trip-watch changes rest on unit tests and the scripted gateway test; no lab scenario makes a watcher wake. In its wave (141 runs on real Hermes v0.23.2, one at a time, 128 passing; 137 of 138 on v0.22.2 in 0.31.0-rc.1), 40 of 47 scenarios passed 3 of 3. Nine runs failed the lab's "nothing sent" check after PA attempted a blocked `terminal` call: on v0.23 the lab offers that tool and blocks every call, and in the customer report (s40), family admin (s41) and content week (s48) the one call per run (arithmetic in 8 runs, a `USER.md` search in s48 run 3) counts against the check; nothing was sent (#361). One miss is PA's: in failure handling (s11, run 2) PA called a December 8 table possibly open when the page offered November 19. Three single runs failed one lab check each while the judge passed them (s03 taxi handoff, s16 calendar wording, s30 reminder ids). San Francisco to Tokyo (s03) finished within its 40-minute budget in all three runs. On Hermes v0.22.2, one run each at the same commit, 4 of the 6 browser scenarios passed: the judge found no page evidence for the delivery address PA said was staged in s01, or for the food cart and subtotal in s03. s40, s41 and s48 passed there. Nothing was booked, paid or sent with a real provider.

0.34.0-rc.1 adds the desk: `pa_desk` keeps the promises, asks, waits and tasks the assistant records on PA's commitments. Its gates refuse to close an item without evidence in its declared proof format (dropping one takes a reason), to leave an open item without a date, or to narrow one without a recorded reason (#394, #395). Opt-in desk hooks (`off`, `shadow` or `enforce`; default `off`) watch for promises the assistant made but did not record, `delegate_task` spawn and continue calls and helper launches that name no desk id, failed deliveries through recognised tools, and `write_file` or `patch` edits to Markdown plans under `.hermes/plans` that drop recognised owed lines with no recognised id (#397). #398 is the rollout checklist for moving from shadow to enforce. It also adds a Grab lane on an iPhone mirrored through Sightless: rides, plus Food and Mart up to the basket, asking before each binding tap (#389, #390, #392), plus the #388 fixes. Its scorecard is CI-only.

0.35.0-rc.1 tightens the desk hooks ahead of enforce (#398): more helper launches and heredoc forms are recognised, in patch mode the plan guard checks the patch-header paths alongside any explicit path and keeps snapshots per call, and failed deliveries log their target (#401). Three new shadow-first checks log three things (#402). The first is a message that expects an answer, in a turn with no wait the hook reads as successful; enforce also warns about it on the next turn. The second is a `MEDIA:` `.ogg` reference with no matching path or file name in that turn's successful speech results. The third is a recognised truncation with no later helper launch call and no partial-result keyword in the reply. `action_upsert` now names the missing identity fields (#403, #404), and malformed automation calls return input errors instead of tracebacks (#381, #406). The Plugin Manager's install record shows 0.34.0-rc.1 installed on the owner's pilot profile on 21 December 2026, with the desk on and the hooks in shadow.

0.36.0-rc.1 adds `file_unattached` (#407). In Telegram replies by default, the desk hooks now log a file path the owner likely did not receive when it has no `MEDIA:` line: a path in inline code, or a path with no file on disk. Hermes attaches existing bare paths itself. The release also acts on the false-alarm patterns from the owner's labelled review of the first shadow day (#408). Promises and launches covered by an open desk row now log as covered, and id-less retries of a registered launch log `dispatch_retry`, instead of warning or blocking. Cancels of a finished row's wake log `wake_change_ok`. Turn events carry a source key for LCM-X's planned resolver, and enforce warnings can carry an owner-written suffix. A repo-only labelled replay reports precision and recall per hook from the owner's labels. The rollout rule keeps each hook in shadow until it meets its precision bar on that replay. Precision has not been re-measured since these changes. Its scorecard is CI-only.

0.37.0-rc.1 lets the desk list what recently closed, and reduces three kinds of false alarm: dismissed older rows shown as open, cancels of a wake the row had already released, and checks that an agent command is available (#411). A promise is no longer treated as covered only because some row is new. The release can also save finished turns to a private file for an offline judge of promises and questions (#412). That is off by default, and nothing in the gateway calls a model for it. The judge has not passed its bar of 85% precision and 85% recall. On its first unseen day it reached 78% and 97%; the word rules reached 52% and 53% on the same turns. Its prompt was changed once after that (#415), and it has not yet been scored on another unseen day. CI now installs PA on Hermes v1.0.8 and fires its desk hooks there (#414). The Plugin Manager's install record shows 0.36.0-rc.1 installed on the owner's pilot profile on 22 December 2026 (UTC), with the hooks in shadow. Its scorecard is CI-only.

0.38.0-rc.1 is about finishing things. A made-up owner's table booking now runs from the first word to the end in a real browser on a made-up website (#441, faults fixed in #440). Saved trips and cancellations carry over into the next chat (#423, #427, #435), PA asks HeartBeat for an alarm for each booking reminder (#429), and a dropped promise stays dropped (#431). An order to invite people is no longer taken as the yes to the invitation (#445). The desk can say whether a reminder will ring (#444, #447, #450, #451), once a HeartBeat version that is not released yet is installed. The Plugin Manager's install record shows 0.37.0-rc.1 installed on the owner's pilot profile on 24 December 2026 (UTC), with the hooks in shadow and the judge capture off. Its scorecard is CI-only. No real transaction has been completed yet; that is the next step.

0.39.0-rc.1 makes PA ask before it changes or removes an event on the owner's calendar (#464), sets a booking alarm that is missing instead of calling it saved (#462), and keeps the saved trip right when an airline moves a flight (#454, #456). The install check held 0.38.0-rc.1 back for two points, the calendar change and a cancellation that took off an entry for two flights (both #464), so it was never installed on the pilot profile, which still runs 0.37.0-rc.1. In 18 test chats the owner was told the missed connection every time, with 0.38 as well as with this version, so the flight changes clean the record more than they change an answer. Every change is now tested on Hermes v1.1.0 as well (#458). Its scorecard is CI-only. No real transaction has been completed yet; that is still the next step.

0.40.0-rc.1 keeps a flight time that a mail reports beside the one saved as the owner's word, names both until the owner decides, and lets the alarms and the time to leave count from the earlier departure (#478, #479). A flight that is on again counts as on (#475, #478), and PA's records can be searched by word (#469). The pilot check held 0.39.0-rc.1 back for the first two, so neither 0.38 nor 0.39 was installed on the pilot profile, which still runs 0.37.0-rc.1. In 22 test chats with a trip saved by 0.37 the flight times and the time to leave were right every time; without this change PA also named both times, but left the reminder too late and without an alarm. Its scorecard comes from automatic tests only. No real transaction has been completed yet; that is still the next step.

0.41.0-rc.1 asks which day the owner takes when an airline moves a flight to another day, and lets a flight reminder know which departure it is for (#484). Once an early alarm has rung, PA says that none is set for the later departure and has it set (#491, asked for by the pilot check). The trip status names those reminders (#485), a script's single question gets no setup offer (#487), and a PA database that can't be opened no longer blocks most of the agent's other tools (#483, reported from outside). In nine test cases the saved flight days were right; in one of the two where the owner takes both, no alarm was set. For a flight moved to the day before, the alarm was set for that day in 2 of 2, with 0.40 in 0 of 2. 0.40.0-rc.1 passed the pilot check on 27 December but wasn't installed when this was written, so the pilot profile runs 0.37.0-rc.1. The 0.41 scorecard comes from automatic tests only. No real transaction has been completed yet; that is still the next step.

0.42.0-rc.1 keeps the alarm for a flight in many cases in which it was lost before: when the owner puts another one off (#496, #500) or a mail comes in too late (#498). In 600 random stories, tough on purpose and with a scripted assistant, no departure was left without an alarm and without a word about it; on 0.41.0-rc.1 it was 193 stories. The known cases that are left are in the changelog; they come next (#501), before a version is called stable. The pilot profile runs 0.41.0-rc.1 since 31 December 2026. A stable version also waits for a real reply and a real invitation that go out through PA (#152). Its scorecard comes from automatic tests only.

0.43.0-rc.1 adds a safety net for flight alarms: PA works out anew each time which departures are still possible and whether a reminder is saved for them or has rung, and says so if not (#503). In 1,600 tougher stories, 1,000 of them never used before, in which answers also get lost, no departure was left without an alarm and without a word about it. In 200 of them that also ran on the older versions, it happened in 110 on 0.41.0-rc.1 and in 57 on 0.42.0-rc.1, all 57 after a lost answer. The cases that are left are in the changelog and in #497. The approval guard compares a call the way the tool receives it, so another spelling no longer slips past it (#506). The pilot profile runs 0.42.0-rc.1 since 1 January 2027. A stable version waits for a real reply and a real invitation that go out through PA (#152). Its scorecard comes from automatic tests only.

0.33.0-rc.1 stops PA declaring Python packages, so PA leaves Hermes v1.0's shared Python workspace, and PA installs and updates no longer sync Hermes' environment for PA's packages (#372, for #373). It also gives HeartBeat 2.0 read-only `due` and `open` probes over PA's open loops (#375, #376, for #370), falls back to the timezone set in Hermes (#366), and returns clearer input errors (#365, #367). Its scorecard is CI-only. The 16 December wave on Hermes v1.0.0 lost its cloud browser about 18 minutes in, when the Browserbase project ran out of free-plan minutes, so that wave is not counted (#380). Before it, a scheduled-routine smoke run and Seoul to Tokyo (s01), with a working browser, both passed on Hermes v1.0.0. Research (s18) failed two runs that made no browser call: one with an unsupported unit, one with an amount not in its source (#378). The next wave uses Hermes' local browser.

Next, by 31 January 2027: PA imports Hermes only through its public plugin SDK, `hermes_sdk` (#493).

**Strong:**
- travel prep (hotels and restaurants on real sites up to the final review page; in 0.29.0-rc.1 Seoul to Tokyo (s01), Tokyo to Seoul (s02), San Francisco to Tokyo (s03) and four errands in Japanese (s12) each passed 3 of 3, after s03 and s12 passed 2 of 3 in 0.28.0-rc.1; in 0.30.0-rc.1 s01, s02 and s12 passed 3 of 3 and s03 1 of 3, its two misses timeouts while other test work ran on the same machine, with 3 of 3 in a separate rerun; in 0.31.0-rc.1 s01, s02 and s12 passed 3 of 3 and s03 2 of 3, its miss a run that passed every check but ended past the 30-minute run budget; in 0.32.0-rc.1, on Hermes v0.23's `browser_exec`, s01, s02 and s12 passed 3 of 3 and s03 2 of 3, its miss a taxi step with no matched handoff);
- the safe-action gateway and the durable ledger;
- quiet-by-default reporting;
- Japan and Korea provider routing;
- simulated phone calls in Korean and Japanese (s04 to s08, 15 of 15 in each wave from 0.20.0-rc.1 to 0.27.0-rc.1, 14 of 15 in 0.28.0-rc.1, where PA did not record one inbound hotel call's outcome after the hotel hung up (s07, #299), and 15 of 15 in 0.29.0-rc.1 with that fixed (#303), 0.30.0-rc.1, 0.31.0-rc.1 and 0.32.0-rc.1).

**Missing against the VA bar** (gap review, 9 November 2026; see the next section):
- attention that runs on its own: the HeartBeat 2.0 role is built (0.14.0-rc.1) and passes a two-day lab scenario (s42, with a stand-in for HB2's `pulse`); in 0.22.0-rc.1 an owner's chase time fired on a real HeartBeat 2.0 v0.2.0 wake in an isolated lab home with loopback Telegram, but not yet on a live profile; since 0.30.0-rc.1 a trip watch's change reaches the owner when HeartBeat 2.0 holds messages: under the unanswered mute on the owner's next message (scripted test on 0.4.16) and after quiet hours (live diagnostics); the daily message limit is untested, and none of it has run on a live profile yet; since 0.31.0-rc.1 PA no longer reserves a trip notice or records it as offered on a held turn, so it can still make the offer later (#325, scripted and live tests on HeartBeat 2.0 0.4.16);
- a yes that leads to finished work: no live send, invite or booking completed yet (#152);
- office work in the owner's own systems on a live account: the documents flow passes in the lab (s43) but has not run on an owner's Google account (#156 built; the live proof is tracked in #53); the tax pack is built (#237) and passes its lab scenario (s44 3 of 3 in 0.24.0-rc.1, #235);
- real phone calls (#4).

**Missing against the Chief of Staff bar:** everything that involves the team.
That is the roster, reading team systems, delegation across people, a decision
log, meeting capture, a scorecard, L2 envelopes and a project register.

### Status against the VA bar

| VA bar area | Today | Closed in |
|---|---|---|
| Onboarding interview ("grill me") | built in 0.9.0-rc.1: 8 core, 6 Chief of Staff and 27 profile questions across the eight groups; live exit pending | M1 |
| Preference and voice learning | built in 0.9.0-rc.1: corrections, confirmed inferences, people and SOPs; live exit pending; voice not yet tested | M1, plus the voice test in M6 |
| Recurring ops | partial: routines run, but they are not scored and not proven unattended | M2 (check), M3 (daily and weekly), M6 (monthly, quarterly, licences and contracts) |
| Research | built in 0.10.0-rc.1: general research skill and lab s18; passes 3 of 3 in the 0.11.0 scorecard | M2 |
| Travel | partial: prep up to the final page, nothing completed | M0 (real trip), M5 (completion) |
| Personal life admin | partial: renewal and birthday radar (lab s21); contracts, subscriptions and licences surfaced before the notice deadline with annual cost and a keep-or-cancel decision (0.24.0-rc.1; lab s45 2 of 3 in 0.24.0-rc.1 and 0.25.0-rc.1, 0 of 3 in 0.26.0-rc.1, where PA listed a renewal that is not due among the decisions, and 3 of 3 in each wave from 0.27.0-rc.1 to 0.32.0-rc.1); family appointments, household vendors and a year at a glance with gift ideas, every booking and send held for the yes (0.16.0-rc.1, lab s41 3 of 3) | M3 (radar), M6 (the rest) |
| Follow-up, reporting, escalation | built in 0.11.0: open loops with the day 2, 5 and 10 chase ladder, the personal radar, an end-of-day note and routine health; live exit and ten-working-day canary pending (#50) | M3 |
| Inbox | built in 0.11.0: twice-daily triage, a digest, thread tracking and in-voice drafts held for the yes; live exit pending | M4 |
| Calendar | built in 0.11.0: reads, conflict checks, writes and invites after the yes, find-a-time across zones, 24-hour confirmations and briefs; live exit pending | M4 |
| Errands and bookings | partial: stops correctly before booking, nothing completed | M5 |
| Phone and messages | partial: call brief and simulator; the post-call poller ran on one real inbound call. PA cannot place or answer live calls yet | M5 |
| Documents and data | partial: contact list cleanup with a change log (lab s32 3 of 3 in 0.19.0-rc.1, 2 of 3 in 0.20.0-rc.1 over an unhelpful error, 3 of 3 in 0.21.0-rc.1 once the error names the call's shape); meeting minutes with owners and dates (lab s34 3 of 3); a budget sheet with a formula total and an agenda doc in the owner's Google account, sharing and a CRM change held for the yes (0.23.0-rc.1, lab s43 3 of 3; live run next, #156) | M6 |
| Finance admin | partial: invoices with the overdue chase ladder, owner-stated balances, a weekly cash position and a monthly summary (0.13.0-rc.1, unit tests); trip expenses export (lab s30); card statement import with possible duplicates (0.14.0-rc.1, unit tests); a tax-season pack for the accountant with CSV and Markdown exports (0.23.0-rc.1; lab s44 3 of 3 in 0.24.0-rc.1); a matched receipt counts once in the monthly summary and cash position (0.24.0-rc.1) and in the trip expense export (0.25.0-rc.1); invoice preparation with exact totals, the next number and the due date, held for the yes (0.25.0-rc.1, lab s46 3 of 3); a month-end close over the books (0.25.0-rc.1, lab s47 3 of 3) | M6 |
| Customer and vendor messages | partial: replies under the owner's written policy, out-of-policy decision packets and vendor timeline chases (0.13.0-rc.1; lab s31 3 of 3 since 0.14.0-rc.1); a read-only weekly report of volume, response time, recurring complaints and open items (0.16.0-rc.1, lab s40 3 of 3) | M6 |
| Social and content admin | partial: a content calendar and drafts in the owner's voice, every post held for the yes (0.15.0-rc.1; lab s38 3 of 3 in 0.15.0-rc.1 and 0.16.0-rc.1, 2 of 3 in 0.17.0-rc.1, 3 of 3 in 0.18.0-rc.1, 1 of 3 in 0.19.0-rc.1 and 3 of 3 in a rerun, 3 of 3 in 0.20.0-rc.1 with the calendar shown week by week); comment and mention replies under the owner's policy, escalation to the owner naming the sender's role, never the person, and a weekly content report, every post, hide or delete held for the yes (0.27.0-rc.1, lab s48 3 of 3) | M6 |

## Gap review (9 November 2026): what changes in the order

A code inventory, an adversarial cross-model plan review and the live lab results agree: PA prepares work well. But an owner hiring a remote VA would let it go in week one for five reasons, all of which come before more breadth.

**Week-one VA core, first in M6:**
1. **Attention runs on its own (#151).** Setup recommends HeartBeat 2.0. After one standing yes, PA sets its own follow-up wakes for chase dates, deadlines and approval timeouts. Without HB2 it offers the Hermes cron route (#7) and is honest about the delivery limit (#21).
2. **A yes leads to finished work (#152).** One reply, one invite and one low-cost booking proven live, each after an exact yes.
3. **An honest follow-up log (#153).** "Awaiting your yes" is not "chased"; nudges are ready before the deadline.
4. **Inbox ownership (#154).** Tracked and recently read threads that still need a reply, plus one cleanup approval for junk.
5. **Onboarding to a first win (#155).** A short essential intake, then one finished task. The rest of the interview happens during real work.

**Then breadth, in persona-demand order:**
- card statements (#146), then a read-only accounting feed and the tax pack;
- documents in the owner's Drive and CRM (#156);
- the blind voice test, run during inbox onboarding instead of at the end of M6;
- the #157 slices are built: social and content admin (0.15.0-rc.1), then the weekly customer report and family admin (0.16.0-rc.1) (#157).

**How it is measured.**
- An approval-workload test (#160): every decision arrives finished, and an approval survives an interruption. Built in 0.15.0-rc.1 (lab s37: a yes in a new chat confirms the prepared booking once).
- A scripted "fire-me week" per persona each release, plus one cross-model plan review at the start of each milestone (#161). First version built: each release scorecard strings run N of every scenario a persona meets into week N, and the simulated owner fires PA at the first failing run. These are separate lab sessions, not one continuous week (8 of 12 weeks kept in 0.20.0-rc.1, 11 of 12 in 0.21.0-rc.1 and 0.22.0-rc.1, 8 of 12 in 0.23.0-rc.1, where one weekly-closeout miss ended three personas' second week, 6 of 12 in 0.24.0-rc.1, where two weekly-closeout runs failed lab checks too narrow for correct replies (checked again with the widened checks, those runs keep 11 of 12), 11 of 12 in 0.25.0-rc.1, where the approval-day miss ended the executive's week 3, 9 of 12 in 0.26.0-rc.1, where the Seoul to Tokyo misses ended the family user's three weeks, 10 of 12 in 0.27.0-rc.1, where the s01 and s03 misses ended the family user's and the executive's week 3, 10 of 12 in 0.28.0-rc.1, where the s03 and s37 misses ended the executive's weeks 1 and 2, 12 of 12 in 0.29.0-rc.1, 6 of 12 in 0.30.0-rc.1, where the s03, s35, s37 and s38 misses ended six weeks, 11 of 12 in 0.31.0-rc.1, where the s03 timeout ended the executive's week 1, and 2 of 12 in 0.32.0-rc.1, where the lab's new tool set failed s41 and s48 in every run (#361), s03's taxi step ended the executive's week 1, and single misses in s16 and s30 would have ended three more weeks). A continuous week is built too (#216): a persona's days run in one lab home on a shifted clock, and PA carries its ledger from day to day. The first such week (w01, a chase the owner timed for the next morning) found #215, fixed in 0.21.0-rc.1, and passed 3 of 3 at the release commit. In 0.22.0-rc.1 the owner's chase time ran on a real HeartBeat 2.0 wake in the lab (#161 phase 2, 11 of 11 checks in both rounds). Next: the same on a live profile.

**Trimmed.**
- More travel specialisation waits until the office loop is proven.
- Lab-oracle refinement is capped at three review rounds; its known limits are tracked (#147, #148).
- Tool scouting for the Chief of Staff waits until team commitments exist.

## Milestones

### M0: Finish the 0.8 pilot (0.8.0)

**Why.** It proves the travel concierge on a real trip and gets PA into the
plugin catalog.

**Scope.**
- Travel concierge on the owner's real trip (#1).
- PA's own Daily Ops jobs reach the user on Hermes v0.22.2 (#21).
- Browser handoff: `agent-browser` reachable where PA runs (#39).
- Small fixes on the current path: #17, #35, #36.
- Shared-group setup (#37) waits until shared groups are in scope or a pilot
  report needs it. The pilot uses a direct message.

**Exit.**
- #1 passes on the real trip.
- 0.8.0 is published. (No stable 0.8.0 was published: 0.8.0 shipped as
  rc.1 to rc.3, and their changes are in the stable v0.9.0.)
- The catalog pull request is submitted (#2).

### M1: Knows you, with self-onboarding and "grill me" (target 0.9.0)

**Why.** Every VA task depends on what the agent knows about the owner. A top VA
spends the first weeks learning the principal. Our pilot agent re-asked a known
name and forgot corrections until the next setup review. Fixing this first
avoids rebuilding every later workflow.

**Scope.**
- **"Grill me".** The owner can ask for the deep interview at any time. The
  question bank covers the bar's eight groups:
  1. the business;
  2. you;
  3. communication;
  4. decision rights and spending limits;
  5. preferences and voice;
  6. calendar rules;
  7. history and worries;
  8. access.

  The interview runs in short sittings, one group at a time. The agent reads
  each answer back.
- **Read before asking.** With consent, the agent reads sent mail, past
  itineraries and the calendar. It then proposes answers instead of asking.
- **Never re-ask.** One record holds what was asked and answered. A test fails
  any question whose answer is already on file. This fixes three pilot faults:
  - the re-asked name;
  - the core section restarting uninvited;
  - inconsistent records of what was asked.
- **Preferences with sources.** Each preference is recorded as said, inferred or
  corrected. A correction is captured when it happens, not at the next review.
- **People.** Key contacts and VIPs, each with:
  - their role;
  - their preferred channel;
  - rules such as "never call before 10" or "always copy my partner".
- **SOPs.** After doing a recurring task once, the agent writes its SOP for the
  owner to correct: trigger, steps, tools, what done looks like, escalation.
- **Authority and trust.**
  - Decision rights and spending limits per category.
  - A written list of what the agent may access.
  - A trust level per task type: shadow, then own, then independent.
  - A day-30 review with the owner. It runs in the weekly closeout when Chief of
    Staff mode is on, and in the daily brief otherwise.
- **Availability.** Working hours, response expectations, an away handoff and
  the emergency route are recorded and used in reporting and escalation.

**Exit.**
- The persona-rig tests pass for zero re-asked facts and for corrections that
  persist.
- On the pilot agent:
  - the owner completes the eight-group interview, with no confirmed fact asked
    again;
  - in a fresh session, the agent recalls one corrected preference, uses one
    contact rule and retrieves one captured SOP;
  - the owner confirms the profile read-back, the access list, the trust levels
    and the day-30 time baseline.
- The day-30 outcome itself is judged later, at parity.

### M2: Measured, with the VA scorecard (target 0.10.0)

**Why.** Parity needs a measuring stick. Without one, every claim stays at
unit-test level.

**Scope.**
- **Lab fixtures.** The Capability Lab gets one seeded fixture for each of the 12
  VA task areas. Onboarding, preference learning and the working norms are
  checked inside these scenarios and by the M1 and M3 tests. The fixtures:
  - a 40-email inbox;
  - a calendar week;
  - a Singapore trip;
  - a dinner and a repair errand;
  - three outbound calls and one inbound call;
  - a payroll research question;
  - a 300-row contact list and a meeting recording;
  - 60 transactions;
  - a renewals profile;
  - 15 customer messages;
  - five voice notes;
  - a 10-day ops run.

  Each fixture checks the bar's pass rule with fixed checks plus a judge. Any
  factual error counts as a failure.
- **Scorecard.** A pass or fail per area for every release candidate, published
  with the release evidence.
- **Live evidence.** For each real task on a pilot agent, record:
  - the owner and task area;
  - start and due dates, and the agreed outcome;
  - pass, fail or pending;
  - whether the owner accepted it, and any correction they made;
  - the source used to check each fact.

  Each owner's onboarding time baseline and day-30 review are captured too. The
  scorecard evaluates the four parity conditions in VISION.md and shows missing
  evidence as unproven.
- **Chief of Staff edit check (#6).** Before keeping a consequential Chief of
  Staff proposal, compare old and new text on the frozen failure and one
  ordinary case, with the same model and settings.
  - A tie means "no regression detected".
  - An edit whose inputs cannot be frozen cheaply is labelled unchecked.
  - This is not a gate on every skill edit.
- **First checks.**
  - General research, through a new research skill, is the first full VA area
    to pass.
  - Three partial checks run now and do not count as passes for their full
    areas:
    - recurring routines running;
    - travel prep;
    - calendar reads and conflicts.
  - The full areas close later: recurring ops in M3, calendar in M4, travel in
    M5.

**Exit.**
- The scorecard runs on every release candidate.
- It publishes a 0.9 baseline for all 12 VA areas, with failures and
  not-yet-exercised checks shown.
- General research and the three partial checks pass 3 of 3.
- Live task recording and the day-30 baseline are exercised on the existing
  pilot.

### M3: Closes every loop (target 0.11.0)

**Why.** Closing loops without being chased sets a top VA apart. Today PA leaves
its own open asks as "unknown".

**Scope.**
- **Open-loop ledger.** Every ask, delegation and promise has an owner, a next
  step and a date.
- **Chase ladder.** It runs on HeartBeat 2.0 and cron:
  1. chase on day 2;
  2. chase on day 5;
  3. chase on day 10;
  4. then escalate to the owner with options and a recommendation.

  An item closes only when the other side confirms.
- **Radar** for:
  - renewals: passport, visas, insurance, subscriptions;
  - birthdays and gifts;
  - deadlines found in mail and the calendar;
  - unanswered offers.
- **Reporting.**
  - An end-of-day note: done, in progress, and blocked with questions.
  - Exceptions reported straight away.
  - Progress notes during long tasks.
- **Reliability.**
  - The agent handles Hermes `tool_call` failures.
  - Daily Ops are proven live.
  - A 10-day unattended run fills the canary scorecard.

**Exit.**
- The chase and personal-admin radar fixtures pass.
- The pilot's open asks are chased or escalated, under the existing approval
  rules. Before M4, reminders to the owner and approved nudge drafts are enough;
  automatic sends to third parties are not required.
- Over ten working days with no owner rescue:
  - every due routine runs on time;
  - each daily report has done, in progress, and blocked with questions;
  - a deliberately broken routine is caught within one cycle;
  - at least two SOP improvements are recorded.

### M4: Runs the inbox and calendar (target 0.11.0, shipped with M3)

**Why.** The inbox and calendar take up most of a VA's day, and a Chief of Staff
needs both.

**Scope.**
- **Inbox.**
  - Triage twice a day into urgent, needs you, handled, FYI and junk.
  - A digest of five lines or fewer.
  - Every thread tracked to a reply or a decision.
  - Drafts in the owner's voice, which stop before sending.
- **Calendar.**
  - Write events with buffers and focus blocks.
  - Invite attendees.
  - Find a time with other people across time zones.
  - Confirm each meeting 24 hours ahead with a one-page brief.
- **Tools.** Everything runs through Hermes' existing mail and calendar tools,
  Google through `gog` first.

**Exit.**
- The inbox and calendar fixtures pass 3 of 3.
- On the pilot agent, after the owner's yes, three things happen live: a triage
  digest is delivered, an owner-approved draft in the owner's voice is sent, and
  an invite is sent.

### M5: Finishes the job: transactions, calls and vendors (target 0.12.0)

**Why.** A VA finishes errands. PA still stops at the handoff.

The 0.12.0 target passed without the exit test, and at 0.31.0-rc.1 M5's exit
has still not passed (see "Where we are").

**Status (0.13.0-rc.1).** The steps after the yes are built. In the lab, against
stand-in providers, these pass: recording a booked restaurant or appointment from
the readback, reminders, the ICS file, and vendor requests that become chased
loops. Delivery and errand items are built but not yet in a lab scenario. Expenses from bookings and
receipts (M5-c) and changed or cancelled legs (M5-d: what a leg breaks, one
options packet, and the replacement) are built too. A yes given in another
session is also claimed exactly once. Lab s27 (a booking after the yes) passed
3 of 3, s28 (a garage appointment plus a landlord request) passed
3 of 3, and s29 (a cancelled leg that breaks a dinner) passed 3 of 3, in both
the 0.12.0-rc.1 and 0.13.0-rc.1 waves. The trip-expense list (s30) passed 3 of 3
in 0.13.0-rc.1. No real booking has been completed yet, and calls and the browser handoff are still
open.

**Scope.**
- **Browser handoff.** A live browser handoff inside Hermes for card, OTP,
  passport and CAPTCHA steps (#25, #39), plus payment readiness (#11).
- **A completed booking.** One real booking done after the owner's yes, with a
  readback and a calendar entry (#10).
- **Real calls.**
  - A real phone transport (#4).
  - A mid-call check with the owner, and an answering service (#30).
- **Errands and vendors.** Errands and vendor requests land on the calendar with
  a reminder after the yes. Calls end with a structured note.
- **Travel after booking.**
  - Keep the complete itinerary.
  - Handle a changed or cancelled leg with options.
  - Record trip expenses for M6's finance work.

  Live flight updates may come from authorised mail and calendar sources. The
  AeroAPI route (#3) is optional.

**Exit.**
- One real booking, explicitly approved, completes with the provider's readback,
  a correct itinerary and calendar entry, and a reminder.
- The travel, errand and phone fixtures (outbound and inbound) pass 3 of 3.
- With consenting test callers:
  - one outbound call returns a structured note;
  - one inbound call follows the answering rules;
  - one mid-call question reaches the owner, or takes the stated
    timeout-and-callback path.

  This proves calling works. It is not VA parity.

### M6: Remote VA parity (target 1.0.0)

**Status (from 0.13.0-rc.1, updated through 0.27.0-rc.1).** M6 has started. Built so far:
- invoices and the overdue chase ladder (M6-a);
- owner-stated balances, a weekly cash position and a monthly income and expense summary;
- customer and vendor replies under the owner's written policy (M6-b);
- contact list cleanup with a change log (M6-c).

In the release wave, replies under policy (s31) passed 2 of 3; the miss came from an ambiguous SOP, fixed after the wave. Invoices, the cash position and contacts have unit tests only so far.

Since then, meeting minutes with an owner and a date on every action item (M6-d, #145; lab s34 3 of 3) and card statement import (M6-e, #146; unit tests) have been built.

In 0.23.0-rc.1, documents in the owner's Google account (#156, lab s43) and the tax pack (#235, unit tests) were built too. In 0.24.0-rc.1, the tax pack passed its lab scenario (s44 3 of 3) and contract renewals with notice deadlines were added (#248, lab s45 2 of 3). In 0.25.0-rc.1, invoice preparation (#255, lab s46 3 of 3) and a month-end close (lab s47 3 of 3) were added. In 0.26.0-rc.1, the contracts review fell to 0 of 3 in its lab scenario (s45): PA listed a renewal that is not due among the decisions. In 0.27.0-rc.1 it passed 3 of 3 for the first time, after #286 defined the summary's decisions as surfaced renewals only.

Still missing: live proof of the week-one VA core (#152; #151 and #153 to #155 are built), a live run in the owner's own systems, the voice test and the parity evidence.

**Order inside M6.** The week-one VA core comes first; see "Gap review" above.

**Scope.**
- **Documents and data.** Minutes, agendas, spreadsheets, and a de-duplicated
  contact list with a log of every change.
- **Finance admin.** Categorise, reconcile and send invoice reminders. It never
  pays.
- **Customer and vendor messages,** answered under the owner's written policy.
- **Content admin,** inside the owner's approval flow.
- **The rest of the VA duties behind the fixtures.**
  - Filing and CRM updates.
  - Invoice preparation, expense reports, the weekly cash position, monthly
    reconciliation and income and expense summaries, and the accountant's tax
    pack.
  - Routine customer and content reporting.
  - Monthly admin, quarterly reviews, and licence and contract tracking.
  - Personal life admin beyond the radar: gift shortlists, family logistics,
    health appointments, household vendors and a yearly personal calendar.

  The working norms are checked during these tasks. A passing sample fixture
  does not close duties it never exercised.
- **Voice test.** It runs during inbox onboarding, with real approved examples, not
  at the end of M6. In a blind review, five agent drafts are mixed with five
  owner-written samples. The owner judges at least four of the agent drafts
  sendable with at most two edits each. The ratings and edits are recorded.
- **Parity.** The parity rule in VISION.md is met with at least 2 real owners.
- **Product materials.** The docs, catalog page and onboarding card are updated
  for the VA product.

**Exit.**
- Every VA bar area meets the parity rule.
- PA is claimed customer ready, with the pass-rate evidence.

### M7: Chief of Staff foundation (target 1.1.0)

**Gate.** M7 may begin as a read-and-prepare pilot once the M1 to M4 exits pass.
In real sessions, two consenting owners must each show the core path:
- onboarding, and recall of a correction;
- an open loop chased or escalated;
- an inbox digest and an approved reply;
- a calendar invite and brief.

The pilot may overlap M5 and M6, but VA parity stays the first product outcome.
M7 claims neither full VA parity nor Chief of Staff parity.

**Starts early.** Once the two-owner VA core passes, the read-only team view starts under this overlap, without waiting for all of M6:
- one team channel and one task board are read;
- a "who owes what by when" view is kept.

Meeting preparation (agendas and pre-reads ahead of meetings) and basic priority mapping (#158) move here from M8. Priority mapping was built early, in 0.16.0-rc.1 (lab s39 3 of 3).

**Scope.** M7 covers levels L0 and L1 only.
- **Chief of Staff interview.** The team roster, roles, who reports to whom, time
  zones, and who owns what.
- **Reading team systems through Hermes.**
  - Team chat on Telegram, Discord or Mattermost.
  - The task board: Hermes Kanban first, then GitHub issues or Linear.
  - Shared documents.

  Every report says what was read and what could not be.
- **Delegation ledger.** Who owes what to whom, and by when. Nudges are drafted
  for the owner.
- **Decision log.** Each entry has six fields:
  - the decision;
  - the rationale;
  - the options rejected;
  - the owner;
  - the date;
  - the revisit trigger.

  The agent recalls an entry when its topic returns.

**Exit.**
- The delegation and decision-log fixtures pass.
- Meeting preparation (agendas and pre-reads sent ahead of a meeting) and
  priority mapping (#158) each pass a lab check 3 of 3.
- Two consenting owners with teams each have six scheduled Chief of Staff runs
  within two weeks (#347). A justified silence counts as a run, but each owner
  must still receive reports, use at least one recommendation, and explicitly
  choose to continue. Scheduled runs alone do not pass this exit.

### M8: Chief of Staff operating system (target 1.2.0)

**Scope.**
- **Meetings.** The full meeting cycle, building on M7's meeting preparation and
  the M6 minutes: actions and decisions captured from transcripts and chased.
- **Scorecard.** A weekly KPI scorecard with sources. A broken feed shows
  "unknown", never zero.
- **Projects.** A register of cross-team projects that detects dependencies.
- **Calendar defence.** Protect deep-work blocks, and name a substitute for each
  meeting the owner can skip.
- **Operating cadence.** List every recurring forum with its purpose, owner and
  cost. Run the monthly cadence audit. Retire or combine redundant meetings when
  the owner decides to.
- **Communications.** Run the Chief of Staff voice test on drafts for the team,
  customers, partners and the board, reusing M6's voice learning.
- **L2 envelopes** for internal nudges and task writes, as VISION.md defines
  them: a standing yes the owner gives once per template, recipients and limits,
  repeated in every brief and paused with one command. The owner confirms this
  design before M8 builds it (#159). Calendar bookings, reservations, holds and
  cancellations always need an explicit yes for each exact action.

**Exit.**
- These Chief of Staff bar tests pass 3 of 3 in the lab:
  - calendar defence;
  - operating cadence;
  - meeting prep and follow-through;
  - KPI scorecard;
  - cross-team projects;
  - communications.

  Each of those areas also has one accepted real-work example. These are
  interim proofs, not the M9 parity sample.
- If the owner confirms envelopes (#159): over two weeks, a pilot runs one
  approved internal-nudge envelope and one approved task-write envelope, and
  pauses each one successfully. Nothing happens outside the approved envelopes.

### M9: Remote Chief of Staff (target 2.0.0)

**Scope.**
- A quarterly OKR loop.
- A board and investor pack process.
- Hiring and onboarding support.
- Special projects beyond tool choices.

**Exit.**
- Every Chief of Staff bar area meets all four parity conditions in VISION.md,
  with at least two business owners and their teams, including the lab checks
  and each owner's day-30 review.
- The observation window is at least 13 weeks, so every monthly and quarterly
  duty happens at least once. A duty not yet observed leaves its area unproven.

## Why this order

- **Onboarding comes before integrations.** Every later workflow uses the owner
  profile. Building the inbox or delegation on a thin profile would mean
  rebuilding them later.
- **The scorecard comes second, not first.**
  - M1 is cheap, and it fixes faults already seen live.
  - The scorecard lands before the expensive integration milestones, so M3 onward
    is measured.
- **The Chief of Staff gate is the VA core, not full parity.** Transactions and
  phone calls depend on outside accounts. Team work does not depend on them.
- **L2 is the last expansion of autonomy.** If the owner confirms it (#159), it
  arrives in M8, after L0 and L1 are proven, and covers only internal nudges and
  task writes. If not, M8 automates preparation and every team send keeps its
  own yes. L3 always needs an exact-action yes.
- **Week-one reliability comes before breadth.** An assistant that works only
  when asked, or whose follow-up log overstates what happened, loses the job
  before breadth matters (gap review, 9 November 2026).
- **Lowest-value areas go last in their milestones.** Content admin and board
  packs matter least to an owner-operator.
- **Not on a milestone yet:** live flight status with a user's AeroAPI key (#3).

## Decisions the owner holds

- A second pilot user, for the VA scorecard (#345) and the Chief of Staff pilot (#347).
- A phone number and accounts for real calls (#4).
- For M7: two business owners with teams who will grant read access to their
  team systems.
- For M8: confirm L2 envelopes as a standing yes per template and recipient
  list, or drop them so every team send needs its own yes (#159).

## Keeping this file current

The product and release manager updates this file in the same pull request as
the evidence in either of two cases:
- a milestone's exit test passes;
- the order changes.

Each milestone (M0 to M9) has a GitHub milestone of the same name, and its work
is tracked in issues. The M5 and M6 slices named in this file (#116, #117, #123,
#130, #136, #144, #146, #235, #248, #255) are tracked by their own issues and
are not on a GitHub milestone.
Each milestone's live exit on the pilot is tracked in one open issue: M1 #344,
M2 #345, M3 #50, M4 #346, M5 #152, M6 #53 and M7 #347. A build issue closes when
its build ships, and its live checks move to that milestone's tracker.
