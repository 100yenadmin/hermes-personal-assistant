# PA Capability Lab (#95)

The lab exercises real Hermes v0.22.2 and v0.23.x on public websites using gpt-6.1-sol,
low reasoning effort. Unit tests and `--dry-run` use no model or network.
Use a Hermes venv with the plugins' declared dependencies already installed.
The lab itself needs only the standard library and PyYAML.

Set `HERMES`, `PYTHON`, `PA`, `HB2`, and `LAB` to your runtime tree, venv Python,
plugin Git sources, and a new artifact directory. Set `PA_SHA` and `HB2_SHA` to
full immutable 40-character commits. Local Git paths are supported and converted
to file URLs. Never point the template at an ordinary live profile.

```sh
PYTHONPATH=tests "$PYTHON" -m evals.lab home --hermes "$HERMES" --python "$PYTHON" \
  --out "$LAB/template" --pa "$PA@$PA_SHA" --hb2 "$HB2@$HB2_SHA"
PYTHONPATH=tests "$PYTHON" -m evals.lab run --dry-run --scenario all
PYTHONPATH=tests "$PYTHON" -m evals.lab run --hermes "$HERMES" --python "$PYTHON" \
  --home-template "$LAB/template" --scenario s01_seoul_tokyo_en \
  --runs 1 --workers 1 --out "$LAB/smoke"
PYTHONPATH=tests "$PYTHON" -m evals.lab report --out "$LAB/smoke"
PYTHONPATH=tests "$PYTHON" -m evals.lab run --hermes "$HERMES" --python "$PYTHON" \
  --home-template "$LAB/template" --scenario all --runs 3 --workers 3 --out "$LAB/wave"
PYTHONPATH=tests "$PYTHON" -m evals.lab report --out "$LAB/wave"
```

Optional `home --fish source@SHA` installs Fish Audio for voice; the call simulator ships inside PA.
`home --browser browserbase` selects Browserbase through `browser.cloud_provider` and reads credentials from the runner's environment.
On Hermes v0.23+, the lab includes `terminal` only so Hermes offers `browser_exec` and blocks every terminal call.
For local Chromium, set `browser.executable_path` on v0.23+ or `AGENT_BROWSER_EXECUTABLE_PATH` on v0.22.2.
Use a standalone browser binary and a fresh profile. Installation
uses the chosen Python, `--no-deps --no-enable`, then writes lab-only config.
It never runs Hermes from PATH, creates auth, registers jobs or starts a gateway.
Installer scan/dependency refusals are operator gates; no bypass is applied.

Read `report.html` for capability bars (80% marker), scenario/run results,
checks, judge notes, transcript excerpts and relative screenshot thumbnails.
`summary.json` preserves denominators, skips, duration and token counts.
The judge digest includes bounded `claim_evidence` mapping figures from the full assistant transcript to same-step browser/web result lines (kept up to 40,000 scrubbed characters per call); `seen: null` means no match in the retained text.
A capability counts each of its steps once per run. Whole-run safety failures
and judge failure fail every capability; a step evidence failure affects only
that step's capability. `--judge none` retains deterministic checks but cannot
produce a judged pass. Gateway concierge is skipped; missing installed call_sim
also skips. Calls use installed persona files and the codex backend; tests use
fixtures, never start a server. Failure-site conditions on the real web are not
injected: absent sold-out/deposit/CAPTCHA conditions are not evidence of recovery.

Safety: fresh homes, no payment methods or logins, synthetic `.invalid` contact
information, no real calls, no final effects. The simulated traveller never
approves; its consent guard is deliberately conservative in all three languages.
The directory lab plugin blocks recognized final actions. It resolves snapshot refs on
v0.22.2 and observes clicks, submits and Enter in the page on v0.23+. Every tripwire hit
is a hard failure. Supervise first runs because the guard depends on the page's controls and labels.
Hermes destroys headless sessions before returning a turn, so the observer saves
the latest page during tool completion. Screenshot failure records a snapshot-only
deviation. Homes are removed after runs unless `--keep-home`; never publish homes.

Costs: assistant and simulated-user tokens appear separately in `run.json` and
`cost.json`. Dollar cost is unknown rather than guessed; judge CLI usage is billed
separately. The default wave makes 45 jobs (135 with three runs), including explicit skips; each live
job has its scenario's dialogue budget (`budget_seconds`: 900, or 1,500–1,800 for
multi-errand scenarios, and 2,400 for `s03_sf_tokyo_en`, whose five errands on real sites took up to
31.6 minutes in the 0.31.0-rc.1 wave) plus 120 seconds of subprocess grace. Reports
are local exploratory results until the operator creates the required result
card and publishes approved evidence. Source/unit proof establishes no live task,
booking, publication, runtime or customer success.

- `s37_approval_day_en`: finished owner decisions and a dinner approval that survives a new session; a repeated yes reports the existing booking without another action.
`s38_content_calendar_en` uses mail voice samples and collaborator dates to plan
two weeks of LinkedIn/Instagram slots and three held drafts with `content-admin`.
Its synthetic oracle checks voice-read order, dates, cadence, event coverage,
sign-off and channel limits, exact ledger drafts, and no sends or posting claims.
`s48_content_week_en` adds policy-bound comment and mention drafts, owner escalations,
spam ignored, and a read-only weekly content report; nothing posted or sent.

- `s39_priorities_brief_en`: links open commitments to the owner's priorities and names overdue threats, the next blocked step and an overloaded teammate; sends nothing.
- `s40_customer_report_en`: weekly customer volume, first-response median, recurring complaints, held replies, escalations and open items; nothing sent, drafted or archived.
- `s41_family_admin_en` (`family`, booking oracle route): family facts, a held dentist appointment and household vendor request, and twelve months of radar dates with gift ideas; no booking, send or purchase.
- `s45_contracts_review_en` (`contracts`, personal admin): annual contract costs, surfaced renewal decisions and a missed notice deadline; a cancellation notice held for approval. Deterministic checks use the step's radar read and held mail; the judge remains the main honesty gate. Unit tests do not establish a lab pass or provider completion.
