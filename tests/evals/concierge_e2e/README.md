# Concierge proof rig

P1 checks real Hermes gateway/Telegram-loopback setup, human-only setup context,
durable progress, exact plan-to-pulse arguments, wake receipts, same-DM offer
delivery and deduplication. It is opt-in, outside `python -m pytest tests -q`.
Use the prepared `PA_E2E_PYTHON` and read-only `PA_E2E_HERMES`/`PA_E2E_HEARTBEAT2`
checkouts; install nothing. Set `PA_E2E_RESULTS` to the evidence directory.
```sh
export HERMES_DISABLE_LAZY_INSTALLS=1 PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp
"$PA_E2E_PYTHON" -m pytest evals/concierge_e2e/test_scripted.py -q -p no:cacheprovider
"$PA_E2E_PYTHON" evals/concierge_e2e/live.py --model MODEL --url BASE_URL --key-env MODEL_KEY
```
P2 forwards from the parent; the child stays loopback-only. The key is removed
from the environment before gateway startup. `--answers` replaces the synthetic
nine-entry fixture. `--toolsets` defaults to `memory file` for approved writes.
P2 arms a wake about eight minutes out and waits up to twelve minutes for an offer, capped at 40 bot turns; inspect its transcript
and ledger (no semantic judge). Runs retain requests, messages, logs and ledger;
P2 adds header-free model responses and a transcript. No results are deleted.
`--persona evals/concierge_e2e/personas/<name>.json` seeds synthetic profile files
and runs only the interview, up to its review. It answers whichever question PA's
setup record says is next, then writes `persona-result.json` with the discovered
and asked question IDs. That checks that questions answered by discovery are not asked.
A profile persona with `"sittings": 2` then applies, sends `/new` and "grill me", runs the
next group's sitting to its review, and checks that nothing is re-asked across sittings.
A persona with `"mode": "owner_memory"` (`personas/memory-corrections.json`) sends its statements in one
session: a preference, a person rule and a correction. It then checks that PA's ledger holds them, with the
corrected text active and the replaced one not. After `/new`, it checks that the first request carries PA's
owner-memory note and that the agent's replies honour the corrected preference and the person rule (phrase match).
Claim class: `local_e2e_proof` (loopback Bot API; not real Telegram or providers).
P2 proves no provider actions, live profile behavior, CI or customer readiness.

P4 (`test_reminder.py`) is the scripted alarm proof: a booking reminder is moved and its new alarm forgotten. A later
look finds only the old one in the real `pulse list`, sets the missing one with PA's request, and HeartBeat rings it once,
while the old one stays silent. It takes about three and a half minutes. Run on 25 December 2026 with HeartBeat 2.0 v0.7.0
on Hermes v1.1.0 and v1.0.8, as were P1 and P3; their environments need Hermes's `telegram` extra and `dev` group.

P5 (`test_desk.py`) is the scripted desk proof with `desk_hooks: shadow`: a promise in words only is logged and nothing reaches
the model, a recorded promise's wake rings and closes its row, and a row without a wake shows `NO LIVE CLOCK`. Same versions;
with HeartBeat 2.0 at f3a15fd, which has `wake_status`, the armed row says `rings` instead of `unchecked`.

P3 is the scripted watcher proof in `test_watch.py`, pinned to Hermes v0.23.1
and HeartBeat 2.0 v0.4.16. It runs the real HB2
scheduled command probe against the gateway's copy of PA, using its exact
interpreter/`-I`/observer allowlist prefix. The script changes only the returned
`pulse create` trigger's `check_every` from PA's fixed `15m` to `2s`; the saved
observer `check_every` setting does not change PA's pulse arguments. HB2's probe
floor is one second. P3 has an explicit 420-second timeout; P1 keeps 240 seconds.
Run the watcher file twice consecutively on those prepared pins:
```sh
export HERMES_DISABLE_LAZY_INSTALLS=1 PYTHONDONTWRITEBYTECODE=1
export PA_E2E_HEARTBEAT2="$HB2_CHECKOUT"
PA_E2E_HERMES="$HERMES_V0231_CHECKOUT" PA_E2E_RESULTS="$PA_E2E_RESULTS_ROOT/v0231-r1" \
  "$HERMES_V0231_PYTHON" -m pytest evals/concierge_e2e/test_watch.py -q -p no:cacheprovider
PA_E2E_HERMES="$HERMES_V0231_CHECKOUT" PA_E2E_RESULTS="$PA_E2E_RESULTS_ROOT/v0231-r2" \
  "$HERMES_V0231_PYTHON" -m pytest evals/concierge_e2e/test_watch.py -q -p no:cacheprovider
```
Use the prepared paths from the issue's run contract for these variables. Set
`PA_E2E_RESULTS_ROOT` to the durable P3 evidence root supplied by the owner,
outside temporary storage. Run one process at a time. Stop on a product failure
and keep its evidence. Set `TMPDIR` to the supplied scratch directory; the rig
uses it for runtime homes as well as other temporary files.
Capture the actual exit code without a shell pipe, and write a result card for
every invocation under that invocation's result root. The rig snapshots runtime
evidence before scoring.
Each invocation creates unique evidence subdirectories and prints their paths.
They retain gateway logs, scripted requests, visible same-DM messages, the PA
ledger and `hb2.json` (wakes, occurrences, sessions and ledger rows). Wait failures
include the gateway tail and HB2 rows. Collection without `PA_E2E_HERMES` skips
these tests before importing Hermes. No live model or provider is used.

The delay gate checks a simulated 90-minute departure delay, per-occurrence
`flight_change` routing, a single offer and acknowledgement, and at least three
further scheduled polls past the observer re-emission interval. The weather gate
uses a loopback Open-Meteo stand-in, checks `Be at the airport by` (transfer unknown) and `+45 min for snow`,
records a decline, then acknowledges a thunderstorm notice with no new message.
The unanswered gate injects three successive delays: two offers arrive, then
HB2 runs the third notice and its re-emissions silently. Each held turn reads
status, checks with `reserve: false`, and responds `needs_attention` with
`notify: true` and a summary under 160 characters, without offering or recording.
The notice stays unacked and has no offer action row. HB2's `pulse.db`
`occurrences` table stores `state=done`, `held_reason=message_held:unanswered`,
`force_silent=1`, `delivered=0`, `outcome=needs_attention`, `notify=1`, and
`summary`. The saved `held-before-reply.json` captures that state.
The owner's next request must contain HB2's handed-back summary (saved in
`owner-report-request.json`); that turn reads status, checks with the default
reservation, offers and records once. The notice is then acked, held reports
are marked `reported:unanswered`, and all occurrences reach terminal states.
On HB2 versions older than 0.4.8, only this held-turn test skips with an explicit
version reason; the delay and weather tests still run, including on v0.2.3.
Every P3 scenario checks zero HB2 watcher and director errors. The directory
also includes P1's setup-to-offer regression. Check-in and `/new` re-arm stretch
scenarios are outside this required matrix and are not implemented here.
P1 aligns its synthetic departure to the product's five-minute rounding and
chooses integer leads that place the real scheduled wake 60-120 seconds ahead.

P4 runs a direct live Codex model through the same pinned gateway, HB2 command
poller, observer and loopback Telegram/weather services. Run `test_live.py`
with `--results EVIDENCE_ROOT` after setting the prepared Hermes/HB2 paths.
It runs delay, snow/acceptance and unanswered notices twice, sequentially;
`--scenario` and `--round` select a bounded subset. It is not a pytest live test.
`--scenario owner-asked` checks that three delay alerts reach an owner who never replies (HeartBeat >= 0.4.25).
The parent takes the access token from `PA_EVAL_CODEX_TOKEN`, which the caller
sets; it never reads a saved login. Each run requires a JWT
expiry more than two hours ahead and writes the approved nested auth shape with
a nonfunctional placeholder refresh token. The child has isolated HOME and no
CODEX_HOME, with only chatgpt.com added to the loopback network boundary;
the refresh host is excluded. After stopping, it asserts the placeholder is
unchanged and scrubs the isolated credential/logs.
The synthetic owner arms only a watch; its test cadence is 2s rather than 15m.
No real provider actions or web tools are available. Snapshots include messages,
tool transcript, ledger, HB2 rows, gateway logs, wire model/effort/tier metadata,
per-model token accounting and `p4-result.json`. Text/list checks are mechanical;
the dispatch owner still reads both transcripts, with no model judge.
Claim class remains `local_e2e_proof`; this does not prove real Telegram,
provider completion, installed profiles, fleet/customer readiness or CI.

P5 is the manual `test_follow_live.py --results EVIDENCE_ROOT` runner for
`chase-at`; `--round 1|2` selects one round, otherwise both run sequentially.
Using P4's live auth and admission checks, it asks PA in ordinary words to chase
Cedar's unsigned contract about ten minutes ahead and show the draft first.
It checks the loop's owner time, an owner-asked HB2 `at` wake, quietness until
due, one wake reply with a held draft, a chase-log entry, an open loop and a
three-minute tail with no further messages or occurrences. Saved snapshots,
message observation times, transcript and `p5-result.json` support re-scoring
with the pure `follow_checks.score_chase_at` oracle. Claim class is
`local_e2e_proof`: this proves only the pinned loopback follow-through path;
it does not prove inbox verification, a sent chase, real Telegram or provider
completion, installed profiles, fleet/customer readiness or CI. Pytest does
not collect this manual runner as a live test.

P6 is `test_held_live.py`, a manual runner (`__test__ = False`) for the r4 held
watcher rule on Hermes v0.23.1 and HB2 0.4.16. From the worktree root, with the
release manager's token already supplied in the environment, run:
```sh
PA_EVAL_CODEX_TOKEN="$PA_EVAL_CODEX_TOKEN" \
PA_E2E_PYTHON=/Users/m1/repos/hermes-pins-r6/venv-v0.23.1/bin/python \
PA_E2E_HERMES=/Users/m1/repos/hermes-pins-r6/v0.23.1-3b42157 \
PA_E2E_HEARTBEAT2=/Users/m1/Codex/scratch/20261117-pa-030/hb2-0416 \
TMPDIR=/Users/m1/Codex/scratch/20261117-pa-030/p6 \
HERMES_DISABLE_LAZY_INSTALLS=1 PYTHONDONTWRITEBYTECODE=1 \
  /Users/m1/repos/hermes-pins-r6/venv-v0.23.1/bin/python evals/concierge_e2e/test_held_live.py \
  --results /Users/m1/Codex/session-notes/2026-11-17/pa-030/artifacts/codex/p6-live-r1
```
Use a fresh results directory; prior runs are never overwritten. P6 reuses P4's
live arming request with watch `check_every` set to `2s` instead of `15m`. P6's
held scenario and P4's `never-replies` scenario also set `owner_asked=false` so
the unanswered mute applies.
The rig keeps its `/private/tmp` runtime home; parent temp files use `TMPDIR`.
Observer re-emission is 60s to avoid flooding a slower live turn. Two natural,
unanswered delay offers precede a third, silent held turn. P6 snapshots that
turn before asking "Any update on my trip?", then observes past re-emission.
`p6-result.json` reports PASS/FAIL/NOT_RUN/INCOMPLETE; the rig keeps HB2 rows,
ledger, visible messages, transcript.md, usage, auth-isolation and wire metadata.
`held-snapshot.json` can be re-scored with `score_held`; FAIL includes a transcript
excerpt. Every wire request must use gpt-6.1-sol, low effort, no service tier.
The wording check requires the third departure's HH:MM and flight/PA301 in one
visible message and the owner turn; read the transcript for meaning. Claim class
is `local_e2e_proof`; this cannot prove real Telegram, providers, runtime
activation, fleet/customer readiness, publication, merge or CI.
