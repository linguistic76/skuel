---
title: "Dependency Catch-up — Ledger"
updated: 2026-12-18
status: "active — ruled 2026-12-18; PR 1 (the policy, no version moves) in review; one fresh context per PR"
registered: 2026-12-18
ruled: 2026-12-18
---

# Dependency Catch-up — Ledger

**Status:** ACTIVE. Mike ruled on 2026-12-18. One pull request per row, each in a fresh context.
The **Status** column of [§ The rows](#the-rows) is the progress ledger.
**Policy:** [ADR-067](../decisions/ADR-067-dependency-upgrade-policy.md), amended by row 1.
**Measured on:** `main` at `17a02dc2e`, 2026-12-18. Re-measure before relying on a figure:
`./dev deps` for the Python packages, `npm outdated` for the JS ones.

## Why this arc exists

The pinning worked and the moving did not. Every Python package SKUEL runs is held at one exact
version in `uv.lock` (159 of them), and nothing was known vulnerable. But Renovate's last merged PR
was #1076 on 2026-08-21, and its weekly lock PR could not be merged as opened: it carried every
major at once and did not raise the floors the policy then required. So packages fell behind until
the CVE audit went red or someone ran a pass by hand (#1598, 2026-10-22). On 2026-12-18, 36 of the
53 direct Python packages and all six JS ones were behind their newest release.

Row 1 changes how packages are pinned and proposed. The rows after it move them.

## The rulings (Mike, 2026-12-18)

1. A major version arrives only as its own PR (ceilings in `pyproject.toml`).
2. "Each floor names the locked version" is let go. The lock says what runs.
3. Cadence: once a month, when the Neo4j pin check turns `./dev quality` red. In that session: the
   Neo4j server bump, Renovate's lock PR if green, at most one waiting major.
4. A release younger than a week stays out of the lock.
5. The Neo4j driver may move inside its 5 line. The 6.x driver stays a separate decision.
6. `stripe`, `python-slugify`, `rdflib`, `psutil` and `python-frontmatter` are staged work and stay.
7. Python 3.15: after the backlog. Until then ADR-067 records 3.14 as the line in use.
8. #1599 (Renovate's Python 3.15 PR) is closed.

## The rows

| # | PR | What it does | Status |
|---|---|---|---|
| 1 | The policy (#1854) | Ceilings on the runtime packages, the waiting period, uv named in fourteen places, the Renovate settings, ADR-067 amended. Moves no package: all 159 (name, version) pairs in `uv.lock` are `main`'s. | in review |
| 2 | The routine pass | Everything inside its range, Python and JS: Renovate's lock PR (#1141) if it is green after row 1, otherwise `uv lock --upgrade` by hand. The JS half by hand (see below). Also `setup-uv` (#1309), osv-scanner (2.5.0, pinned with a checksum in `.github/actions/install-osv-scanner`; nothing proposes its bump), and the vendored Chart.js copy. The driver moves inside 5 here; the integration tier is its test. The development group has no ceiling, so `isort` 9 arrives here. | open |
| 3 | Neo4j server `2026.11.0` | The monthly image bump, as its own PR. **It has a date** (below). | open |
| 4 | FastHTML 0.15 | Alone: it is the framework, `typings/` is held to the installed version, and the last two patch releases needed a fix here. Lifts `<0.15`. | open |
| 5 | Anthropic SDK 2 | Alone. 2.0.0 moves every request to a new API version and a new auth header, and the tests mock the client: one real call in FULL tier before merge. `scripts/docs_update.py` uses the SDK too. Lifts `<2`. | open |
| 6 | Hugging Face 2 | Alone. 2.0.0 replaces its HTTP library: one real embedding call before merge. Lifts `<2`. | open |
| 7 | The staged packages | Only if the answer to the open question below changes what stays. | waiting on Mike |
| 8 | JS development majors | `vitest` 5 (#1236) and `jsdom` 31 (#1785), each by a tick on the dashboard. Both accept the Node SKUEL runs. | open |
| 9 | Python 3.15 | One hand-written PR over every place ADR-067 § 2 lists. The lock installed on 3.15.3 and the unit tier passed there on 2026-12-18; the integration tier was not run on it. | open |
| 10 | Later, each a decision of its own | Deepgram's current major (the cap's planned end, ADR-067 § 3); HTMX 2 and a watcher for the other vendored browser files; the Neo4j 6.x driver (before Python 3.16); Node 26; the dev-only Prometheus and Grafana images; the two floating image tags (`caddy:2-alpine`, `fireflyiii/data-importer:latest`). | open |

## Carried forward by row 1, not fixed by it

- **Renovate cannot rebuild `package-lock.json`**, and has not been able to since 2026-09-15: npm in
  Mend's environment refuses a download (`EALLOWREMOTE`, on `@tailwindcss/oxide-wasm32-wasi`), and
  its lock PR says so ("You probably do not want to merge this PR as-is"). Until it can, "merge the
  lock PR as opened" holds for Python only. Row 2 fixes it or does the JS half by hand.
- **The Neo4j server bump has a date.** `2026.11.0` was published about 2026-12-10. The pin check's
  14-day grace ends about 2026-12-25, and `./dev quality` fails after it. If row 2 will not be merged
  by then, row 3 goes first.
- **The waiting period does not yet hold the JS lock at resolution.** Renovate's
  `minimumReleaseAge` holds the releases it proposes by name. What npm picks when
  `package-lock.json` is rebuilt (Renovate's lock maintenance, a hand-run `npm update`) has no
  window, so an indirect JS package can enter that lock on its first day. The installed npm
  (11.21.3) knows a `min-release-age` setting; it is not set. Row 2 measures it before setting it,
  as row 1 did for uv: whether it moves or refuses anything in today's lock, whether `npm ci` is
  affected, and how a security fix is let through.
- **The open Renovate PRs** are left for the rows above to supersede: #1141 (row 2), #1309 (row 2),
  #1236 and #1785 (row 8). #1853 is Renovate's re-creation of #1599 and is closed once row 1's
  approval rule is live, so that it stays closed.

## Open questions for Mike

- **"Except Resend."** His ruling on the staged packages was: "they are for staged work except
  Resend, I see not use for Resend at this time." `resend` is not one of the five: it is imported
  (`adapters/outbound/email_service.py`, the password-reset email, built only when
  `EMAIL_ENABLED=true`). Whether he meant `rdflib`, or wants the Resend email path removed, is
  asked and not answered. Nothing is removed until it is.
- **What each staged package waits for.** The repo records a purpose for `stripe` only (ADR-051).
  ADR-067 § 3b says "not recorded" for `python-frontmatter`, `rdflib`, `psutil` and `python-slugify`,
  and wants one line each.

## After row 1 merges: what Renovate's next run shows

Row 1 rests on four behaviours Renovate's documentation does not state (ADR-067 § 5a). Read issue
#947 and the lock PR after its next run, and write what was seen here. If Renovate did not do what
its documentation said, that is a finding for Mike, not something to patch around.

| Expected | Seen |
|---|---|
| The Python majors (`anthropic` 2, `huggingface-hub` 2, `neo4j` 6, `deepgram-sdk` 5+) are lines waiting for approval on #947, not open PRs | not yet read |
| `python-fasthtml` 0.15 and `httpx` 0.29 wait for approval the same way | not yet read |
| The Python line (3.15) waits for approval, and #1853 stays closed | not yet read |
| The lock PR (#1141), rebuilt, crosses no first number on a capped package, and holds nothing younger than a week | not yet read |
| No Renovate branch was rebuilt merely because `main` moved | not yet read |
| uv is proposed as one PR over both Dockerfiles and all twelve workflow steps | not yet read |
