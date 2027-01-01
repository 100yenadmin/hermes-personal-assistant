# Personal Assistant Plugin release process

The native Hermes plugin ID is `personal-assistant`. The GitHub repository and
legacy archive name remain `skill-personal-assistant` and
`travel-agent-skills` respectively. The travel ledger remains profile data at
`state/travel-ledger/travel.sqlite`; it is never packaged into a release.

This repository has two delivery paths. An ordinary implementation pull request
may change source, tests, documentation, and release tooling, but its merge must
not publish a tag or asset. A release pull request deliberately changes
`VERSION`, adds matching release notes, and declares `Release impact: publish`.
Only the merge of that reviewed release pull request to `main` may publish.

Releases from `0.10.0` (including prereleases) require `scorecard.json` and `scorecard.md` in `releases/<version>/`, with schema 1, the matching version and reviewed implementation commit, 14 areas, and the `# PA <version> VA scorecard` Markdown heading.
HTML comments are removed from extracted release notes before publication, and the remaining notes must be substantive.

## Candidate validation

Every pull request runs the required `validate` check. It aggregates package
validation, the affected test suite, deterministic archive checks, PR metadata,
the release-contract dry run, the native lifecycle matrix on both supported
Hermes commits, and an install of the PR's commit with the security scan on (no
`--force`) on Hermes v0.22.2, v0.23.2, v1.0.8, and v1.1.0, as a user installing from the
README would. The v1.0.8 and v1.1.0 jobs also check that PA declares no Python packages,
run the whole test suite in that Hermes's Python, and run
`tests/hermes_checks/check_hermes_hooks.py`, which loads the installed plugin and fires its desk hooks
with made-up turns. A skipped,
cancelled, or failed mandatory job fails the aggregate.

Release PRs also run the reviewed-implementation guard against GitHub's
test-merge commit, so it sees packaged changes from both the PR and its base branch
as of the PR's latest run. A run does not repeat when only main moves, so push to
the release PR again if main changed after its last green run.

The current supported Hermes pins are:

- `49c6d4a9e0dddc64d6333c5b1fcc9d911463a8fd`
- `6e2b8e070d28b1a3381a3fb290b6b8d6cce13cef`

The native matrix uses disposable synthetic profiles. It installs the plugin
from Git with a full 40-character commit SHA, explicitly enables it, verifies
`pa` and qualified skill discovery, imports one timed and one all-day event,
exports them, and checks ledger replay. It then moves the pin with
`hermes plugins install --force --ref`, proves that the profile ledger
survives, and reports whether that Hermes version carried PA's local
configuration files across the move (`local_config_carried_by_hermes`). Disable/re-enable and missing dependency/access cases must remain
truthful. These checks do not use real profiles or provider credentials.

## Native install and approved revision changes

Hermes treats a Git checkout and a downloaded release archive differently.
Native Git installation records the source and exact revision in the profile's
install metadata. An extracted archive has release metadata and checksums, but
it is not an updateable Git installation.

Install an approved Git revision explicitly and leave it disabled for review:

```bash
hermes plugins install 100yenadmin/hermes-personal-assistant \
  --ref <40-character-approved-commit> --no-enable
```

After reviewing the install output and `after-install.md`, enable and reload at
an authorized idle point. PA has no Python packages to install. Schema-validated
actions use `jsonschema` from Hermes' `mcp` or `all` extra.

```bash
hermes plugins enable personal-assistant
```

Catalog installs update with `hermes plugins update personal-assistant`, which
moves to the catalog's current reviewed pin. A direct pinned Git install never
moves automatically; `hermes plugins update` refuses it. After a newer revision
is approved, move the pin with Hermes itself. A same-source `--force` install
does not enable the plugin or restart Hermes, but some Hermes versions replace
the whole plugin folder, dropping PA's local configuration files
(`clients.json`, `daily_ops.config.json`, `daily_ops.state.json`,
`location.json`). Copy them out of `<HERMES_HOME>/plugins/personal-assistant/`
before the move and put them back after it:

```bash
hermes plugins install 100yenadmin/hermes-personal-assistant --force \
  --ref <40-character-approved-commit> --no-enable
```

Ledger, session, memory, job, and provider state live outside the plugin
package and are never copied or rewound. An extracted release archive is not
an updateable Git installation; replace it with the same native Git install.

## Read-only release check

`scripts/check_release.py` uses the already-authenticated `gh` CLI. It never
downloads or executes release assets and never substitutes credentials. Stable
releases are checked by default; the `--channel pilot` flag is required to see a
prerelease. The result distinguishes:

- installed native Git revision or archive metadata;
- selected release version, source SHA, and asset digest;
- release notes since the installed version;
- the exact profile-bound `hermes plugins install --force --ref` command, with
  the local configuration files to copy out first (`before_command`), and
  for an archive install the canonical operator archive path it replaces.

Missing GitHub access, missing dependencies, absent install metadata, and an
unreleased installed commit are reported as such. They are never converted into
an update-ready result.

## Packaging and publication

Build from the exact clean candidate commit. `VERSION`, `plugin.yaml`, native
and legacy manifests, release notes, and the selected `releases/<version>` entry
must agree. The packager rejects dirty input and missing required files, writes a
sorted archive with commit-derived normalized timestamps and ownership, emits a
portable basename-only checksum file, and writes an external manifest containing
the source SHA, native ID, artifact digest, and tested Hermes pins. The external
manifest is outside the archive so it does not create a self-hash cycle.

```bash
bash scripts/package_release.sh --output-dir dist
```

On an exact `main` merge of a valid release pull request, a build job without
write credentials packages the archive, runs the archive tests and verifies the
local assets. Only the separate publish job holds `contents: write`: it
downloads that build and verifies the uploaded assets before and after making
the release public. It creates the
immutable `v<VERSION>` tag and GitHub release, a prerelease when VERSION has a
suffix (`-rc.N`) and a stable release otherwise. A retry may resume a partial
draft only when the existing tag target, approved title, approved release-note
body, prerelease setting, and every existing asset byte-for-byte match. It
refuses unknown or edited draft metadata and never clobbers a mismatched tag or
asset.

The `v0.4.0-rc.1` initial publication left an approved empty draft while its
original build remained attached to Actions run `34879649204`. After the
recovery change is reviewed and merged, an owner may run
`gh workflow run release-recovery.yml --ref main`. This dispatch downloads that
exact artifact, verifies its run, source commit, version, file set and pinned
digests twice, then uses the corrected publisher from reviewed `main` to resume
the existing draft. It cannot rebuild, retag, or select another artifact or
version.

`v0.9.0` is the first stable GitHub release of this repository; the earlier ones were prereleases. Release selection is a separate PR after
implementation acceptance. Main requires CI and resolved conversations, but no
mandatory non-author GitHub approval. Independent semantic review evidence for
changed installation/release paths is retained. Support Control stays at
approved version `0.1.0`; publication never authorizes fleet installation.

## Proof boundary

Passing source, archive, and native synthetic CI can establish a reviewable
release candidate and the integrity of its packaged bytes. It does not establish
merge, tag publication, installed runtime activation, provider qualification,
fleet approval, or customer readiness. Those states need their own exact-head,
runtime, and end-user evidence.
