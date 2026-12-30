# GitHub Actions Workflows & PR Reviewers

This directory holds SKUEL's CI. It also documents the **AI reviewers** (Codex the
standard review, CodeRabbit and Kodus on request) that review PRs but are configured
outside these YAMLs.

## Who runs on a PR

| Participant | What it is | Where configured | Posts | Trigger |
|---|---|---|---|---|
| **CI Gate** | Aggregator job in `ci.yml` | This repo | ✅ status check (**required**) | Every PR/push to `main` |
| **Type Check (MyPy + Pyright)** | Job in `ci.yml` | This repo | ✅ status check + PR comment on MyPy failure | When `app/**/*.py`, `pyproject.toml`, or `uv.lock` change — both zero-error baselines |
| **Lint** | Job in `ci.yml` | This repo | ✅ status check | When `app/**/*.py`, `pyproject.toml`, or `uv.lock` change — Ruff format + check, SKUEL architecture linter (strict), Cypher linter (errors), route-security audit, raw-headers audit, dead-code gate (`detect_bloat.py --check`), ShellCheck |
| **Dependency CVE Audit** | Job in `ci.yml` | This repo | ✅ status check | When `app/**/*.py`, `pyproject.toml`, either lockfile, or the audit tooling itself (`audit_dependencies.sh`, `osv-scanner.toml`) change — osv-scanner over BOTH locked ecosystems (`uv.lock` + `package-lock.json`, all severities; `scripts/audit_dependencies.sh`, same as `./dev audit-deps`); accepted findings documented in `app/osv-scanner.toml` with `ignoreUntil` expiries |
| **Integration Tests** | Job in `ci.yml` | This repo | ✅ status check | When `app/**/*.py`, `pyproject.toml`, or `uv.lock` change — `tests/integration/` against a Neo4j testcontainer (the runner's Docker daemon); the only tier that executes real Cypher |
| **Render Smoke Test** | Job in `ci.yml` | This repo | ✅ status check | When `app/static/**`, `app/ui/**`, `app/**/*.py`, or deps change — renders unauthenticated pages in headless Chrome and fails if any never reaches idle (infinite JS loop / render hang) |
| **Validate Documentation** | Job in `ci.yml` | This repo | ✅ status check + PR comment | When `app/docs/**`, `app/.claude/skills/**`, or the docs scripts change |
| **JS Tests** | Job in `ci.yml` | This repo | ✅ status check | When `app/static/js/**`, `app/static/service-worker.js`, `app/tests/js/**`, `package*.json`, or `vitest.config.mjs` change — vitest (jsdom) over `static/js/`, same as `./dev test-js` locally |
| **Generate Metrics** | Job in `ci.yml` | This repo | ✅ status check (skipped on PRs) | Push to `main` only |
| **Codex review** — the standard review (`app/scripts/request_codex_review.sh`) | The Codex CLI on the development laptop, under the account signed in at `CODEX_HOME` (default `~/.codex`) — its top model at reasoning `high` | The script (model and effort named once) + **`AGENTS.md`**, read by the reviewer from the PR's own tree | ⚠️ **One PR comment per head — NOT a status check** (marked `<!-- codex-cli-review head=<sha> … -->`) | **On demand, one review per head** — run from the laptop: `app/scripts/request_codex_review.sh <PR#>` |
| **CodeRabbit** — on request (`coderabbitai[bot]`) | CodeRabbit AI code review | **`.coderabbit.yaml`** (repo root) — the whole configuration; see [CodeRabbit](#coderabbit-coderabbityaml) | One summary comment, edited in place; a review or inline comments on findings; a check run named `CodeRabbit` (**not required**: it reports that a review ended, not what it found; `skipped` on a push nobody asked it to review) | **On request** — a comment that is only `@coderabbitai full review` (or `@coderabbitai review`); about nine minutes. Its automatic review is off in the file |
| **Kody** — on request (`kody-ai[bot]`) | Kodus AI code review | **`kodus-config.yml`** (repo root) + app.kodus.io | ✅ "Code Review Skipped" check when not summoned; "Code Review Completed" check (conclusion `success`) **+ a PR review only on findings** (CHANGES_REQUESTED) when summoned — a clean run posts NO review object; the check-run success is its verdict signal | **On request** — `@kody start-review` (auto-review toggle OFF, 2026-05-25). The file is ignored unless the repo's `kodusConfigFileOverridesWebPreferences` is ON in app.kodus.io — see the dashboard steps below. |
| **Hosted Codex reviewer** (`chatgpt-codex-connector[bot]`) | OpenAI's GitHub connector | GitHub → Settings → Applications | Nothing | **Switched off for this repo (2026-12-08).** It posts nothing; a mention of its handle requests no review (see below). Older PRs carry its comments. |
| **Codex Review Gate** | `codex-gate.yml` (commit status) | This repo | ✅ status check (**required**) | **Two-tier:** (1) **Python files changed** → RED until `codex-considered` label applied; (2) **docs/tooling only** → RED only while a Codex verdict comment (the marker above) is on the PR and not yet considered. Cleared on a new commit or a change of base. Its name and the label's are historical: an AI review of the head was considered, whichever reviewer read it. See below. |

### ⚠️ Codex does not appear in `gh pr checks`

This is by design — the Codex review is a **PR comment** the review script posts
(one per reviewed head), never a status check; the required **Codex Review Gate**
is what shows in the checks. Read the verdicts on a PR with:

```bash
gh pr view <PR#> --json comments \
  -q '.comments[] | select(.body|contains("<!-- codex-cli-review ")) | "\(.createdAt)\n\(.body)\n"'
```

> GitHub **re-points an outdated inline review comment (Kody's) to a newer SHA** when its line still resolves, so `commit_id` does not tell you when a finding was made — `original_commit_id` does. For staleness, read `subject_type` first: a `"line"` comment with `line: null` is outdated (its line left the diff), but a `"file"` comment has `line: null` **by design** and may be perfectly current — treating null as stale would dismiss a live file-level finding.

To confirm which GitHub App owns each *check*:

```bash
SHA=$(gh pr view <PR#> --json headRefOid -q .headRefOid)
gh api repos/linguistic76/skuel/commits/$SHA/check-runs -q '.check_runs[] | "\(.name)\tapp=\(.app.slug)"'
```

## `ci.yml`

One workflow, path-guarded jobs, one always-on gate.

```
changes ──┬─▶ mypy (if app py changed) ─────────────┐
          ├─▶ lint (if app py changed) ──────────────┤
          ├─▶ dep_audit (if py or audit changed) ────┤
          ├─▶ unit_tests (if app py changed) ────────┤
          ├─▶ integration_tests (if app py changed) ─┤
          ├─▶ smoke (if py OR ui/static changed) ────┤
          └─▶ validate_documentation (if docs) ──────┤
                                                      ▼
documentation_metrics (push to main only)         gate ── "CI Gate" (required)
```

- **`changes`** uses `dorny/paths-filter` to decide what ran.
- **`mypy` / `lint` / `dep_audit` / `unit_tests` / `integration_tests` / `smoke` /
  `validate_documentation` / `js_tests`** run only
  when their paths changed, so they're skipped (not failed) on unrelated PRs.
- **`lint`** runs the mechanical rule set `./dev quality` runs locally, minus
  the type checkers (their own job) and checks owned by other jobs:
  `ruff format --check`, `ruff check`, `lint_skuel.py --strict`,
  `cypher_linter.py --errors-only --strict`, `audit_route_security.py`,
  `audit_raw_headers.py`, `detect_bloat.py --check`, and
  `shellcheck_tracked.py`. Steps keep running after one fails so a single CI
  run surfaces every violation category.
  `app/tests/unit/scripts/test_quality_ci_parity.py` fails when a
  `./dev quality` check has no CI home — extend both sides together.
- **`dep_audit`** audits BOTH locked ecosystems (`uv.lock` all groups +
  `package-lock.json`, all severities) against the OSV database via
  `scripts/audit_dependencies.sh` (osv-scanner; binary pin + checksum in
  `.github/actions/install-osv-scanner`) — the same path as `./dev audit-deps`
  and `./dev quality` check 8. Accepted findings live in `app/osv-scanner.toml`,
  each with a documented reason and an `ignoreUntil` expiry (ADR-067 § 6e).
- **`unit_tests`** runs `tests/unit/` in parallel — `-n logical --maxprocesses 8
  --dist loadfile`, the same pytest-xdist shape as `./dev test-unit` (one worker
  per logical CPU — `auto` would resolve to the runner's two physical cores —
  at most eight, which a 4-vCPU runner never reaches; a module never split
  across workers; `-x` stops every worker on the first failure). The job log's
  `created: N/N workers` line is the worker count the runner gave it.
- **`integration_tests`** runs `tests/integration/` — serial: its session
  fixtures are two testcontainers plus an app boot, which xdist would build once
  per worker. testcontainers boots the pinned Neo4j image on the runner's Docker
  daemon, same as `./dev test-integration` locally. This is the only tier that executes real Cypher (unit tests mock the
  driver), so it gates persistence regressions that `unit_tests` cannot see. The
  job runs at `INTELLIGENCE_TIER=core` with `SKUEL_CREDENTIAL_BACKEND=env`, so the
  `skuel_app` fixture bootstraps the whole app against its own testcontainer with
  no API key on the runner (the Askesis modules, which need FULL + a live key,
  carry the shared mark `NEEDS_LIVE_AI` from `tests/integration/_app_boot.py`,
  which skips them at CORE).
- **`smoke`** renders the unauthenticated pages and loads them in headless Chrome,
  failing if any never reaches idle (catches client-side render hangs / infinite
  JS loops that unit tests can't see). No server or Neo4j needed.
- **`js_tests`** runs the vitest suite over `static/js/` (`npm run test:js`,
  same as `./dev test-js`). Path-filtered like `cypher`: a JS-only PR skips
  every py-gated job but must still exercise the JS under test.
- **Every job in every workflow carries `timeout-minutes`** — ≈3× the slowest of
  its recent durations, with a floor (5 min for a job that installs nothing —
  `changes`, `gate`, the three `github-script`-only workflows; 10 min for the
  rest), so a hung step frees its runner in minutes instead of GitHub's
  360-minute default. The test tiers' budgets are their own: `unit_tests` 20,
  `integration_tests` 60, the composed run its own. `integration_tests` takes
  about 14 to 28 minutes on a runner, and its budget, a little over twice the
  slowest run, is for a hang outside a test function: a testcontainer start
  that hangs on the Docker daemon, a fixture that never returns. The other
  scheduled workflows sit at the 10-minute floor (`mypy-suppressions` and
  `weekly-janitor` run 2–3 min; `dependency-audit` ~20 s). Inside `unit_tests`
  and `integration_tests`, pytest-timeout's 120 s ceiling (`pyproject.toml`)
  fails a test whose body hangs, and `-x` ends the run at that failure; a
  fixture is not under that ceiling (`timeout_func_only`), so a hang in one
  runs to the job budget.
- **`gate` ("CI Gate")** always runs and passes only when every required job's
  result is `success` or `skipped`; any other value fails, naming the job and
  the literal result. An allow-list, deliberately: the old deny-list over
  `failure`/`cancelled` admitted the undocumented result `abandoned` during the
  2026-08-06 Actions outage and greenlighted a PR with every test job skipped
  (PR #967). Exercised by `app/tests/unit/test_ci_gate_result_allowlist.py`,
  which runs the shipped step under substituted results. **It is the single
  required status check** — required checks must report on every PR, and a
  path-filtered job alone would deadlock a PR it doesn't run on.

### Run the checks locally

```bash
cd app
uv run mypy .                                  # MyPy check
./dev lint                                     # Ruff + SKUEL linter (the CI Lint job's core)
./dev audit-deps                               # Dependency CVE audit (the CI dep_audit job)
uv run python scripts/docs_freshness.py --critical-only
uv run python scripts/skills_validator.py
./dev quality                                  # full suite — every check here also has a CI home (parity-tested)
```

## Scheduled workflows (no PR trigger, not status checks)

Four workflows run on a clock instead of on a diff. None feeds the `gate` job, so none can
block a merge — all are advisory, and all **file an issue** on failure, because a red scheduled
run that lands nowhere is indistinguishable from no check at all.

| Workflow | Cadence | What it does | On failure |
|---|---|---|---|
| `composed-test-run.yml` | Mondays 05:00 UTC | The CI twin of `./dev test`: `scripts/run_tests.py comprehensive --cov --tb=short -q` — every collected test, both tiers in ONE pytest session (serial, Docker-backed, `INTELLIGENCE_TIER=core`), the shape the per-tier PR jobs never run. The one run that collects coverage: uploads `coverage.xml` + `coverage.json` + `htmlcov/` and the pytest output (30 days) and appends the gap picture (`scripts/coverage_summary.py`, `./dev coverage-summary`) to the step summary. Coverage is an instrument — no threshold, ever | Opens/comments on a marker-keyed issue (`<!-- composed-test-run -->`, "The composed test run is red") carrying pytest's short summary — or stating that the session never ran, when a setup step failed; fails the run on any non-zero pytest exit, exit 5 (nothing collected) included. Also dispatchable from a PR branch |
| `mypy-suppressions.yml` | Mondays 06:00 UTC | Finds mypy suppressions that suppress nothing (`scripts/health/mypy_suppressions.py`, `./dev health-mypy`) | Opens/comments on a marker-keyed issue; fails the run |
| `weekly-janitor.yml` | Mondays 06:30 UTC | Runs the `./dev health` checks (roster in `docs/tools/HEALTH_CHECKS.md` — a member list here is a catalog copy that goes stale the moment a check is added) plus the full advisory bloat report (`detect_bloat.py`, no `--check`) with its PLANNED-tier aging summary | Fails the job on health-check findings or an aborted bloat run (bloat *findings* never fail it — the WARNING tier already gates PRs via `--check`), and maintains **one always-open status issue** (same `file-audit-issue` action as the dependency audit). Issues are written only on default-branch runs |
| `dependency-audit.yml` | Daily 07:00 UTC | Runs the consolidated CVE audit — osv-scanner over `app/uv.lock` + `app/package-lock.json` via `scripts/audit_dependencies.sh` (same script as the required `dep_audit` job) | Fails the job, and maintains **one always-open status issue** whose body is the current state (clean, findings, or could-not-measure — the script's three-state exit contract). Comments only when the reported content **changes**, so an unchanged result is silent. Issues are written only on default-branch runs |

**Why a schedule rather than a PR check.** The audits watch for things that change without a
diff. An advisory is published against a lockfile nobody touched; a suppression goes dead when
*source* is fixed, with the config untouched. Path-filtered PR jobs cannot see either. `undici`
7.28.0 sat in `app/package-lock.json` accruing five high advisories with zero file changes and
surfaced only because a developer ran `./dev quality` by hand (PR #929). The composed test run
watches for a defect class the PR jobs cannot see either — a failure that exists only when both
tiers share one process: a test package shadowing `scripts/` once the integration tree joined the
collection path broke every `skuel_app` test in `./dev test` for three days while `unit_tests` and
`integration_tests` stayed green (PR #1349). Weekly, because the composed session is serial by
ruling (it holds the integration tier's containers) and costs both tiers' time plus coverage.

**Why `dependency-audit.yml` is not a required check.** A cron run has no PR to gate — this
workflow is the diff-independent backstop for advisories published against untouched lockfiles.
The PR-side gate is `dep_audit` in `ci.yml` (required, same script). The historical blocker —
`npm audit` having no per-advisory accept mechanism — was retired with npm audit itself:
`app/osv-scanner.toml` accepts findings for both ecosystems with reasons + `ignoreUntil` expiries
(ADR-067 § 6e).

Run any of them locally: `./dev test --cov` + `./dev coverage-summary`, `./dev health-mypy`,
`./dev health` + `./dev bloat`, and `./dev audit-deps`.

## Requesting the Codex review

Every PR gets **one Codex review per head**, run from the development laptop:

```bash
# from the repo root (from app/, drop the leading app/)
app/scripts/request_codex_review.sh <PR#> 540
app/scripts/request_codex_review.sh <PR#> 540 --resume   # on exit 3: the same review, still running
```

The script reviews the PR **by its number**: it fetches `refs/pull/<N>/head`, refuses
unless that is GitHub's head sha and the merge base GitHub's, and reviews it against
`origin/<base>` in a worktree of a private repository under
`~/.local/state/skuel/codex-review/pr-<N>/<head>/` (owner-only) — whatever branch or
edits the laptop's own checkout holds. The two refs are fetched into that repository,
which then holds only the objects they reach; nothing is fetched into or registered in
the repository itself, and the checkout runs no git hook and reads no user git
configuration. A PR a cloud session opened is reviewed the same way. The CLI runs
detached (a review at `high` can take several minutes), under a clean environment
whose PATH holds only absolute entries, without the user's CLI configuration or rules,
with the account's connected apps off, and a read sandbox narrowed to the worktree, the
private repository, the system tools and the CLI; the script checks that sandbox before
each launch and refuses to launch if it can see a credential path, the repository's git
config or objects, or its working tree. The verdict comes from the CLI's session
record, checked for the model, effort, target and sandbox the attempt was launched with
and for no connected-app or MCP tool; the script posts it as one comment (findings with
repository-relative paths; on a clean verdict the consideration line too), withholds
one the repository's secret scan reports (`app/scripts/git-hooks/secret-scan.sh`: a
credential's format, or a credential name assigned a value), and labels a clean verdict
through `apply_codex_considered.sh`, told the reviewed head and base, while the PR still
has the head, base and merge base it reviewed. A PR retargeted to another base, or whose
base branch was rewritten, is reviewed again. A run that ended with no verdict is
reported (exit 1) before any review is tried again — a usage limit is read first, and
a review of the head asked of CodeRabbit or Kody stands in when no Codex account can
review.
It prints the account's two usage windows before the launch and after the run. Exits:
0 clean, 2 findings, 3 still running (`--resume` keeps waiting on the same review), 1
anything else. **AGENTS.md § Triggering a review** is the contract.

### A hand-posted `@codex review`

Don't — and don't write the handle anywhere in a PR's body or comments, even in a code
span. It requests no review: the hosted reviewer (`chatgpt-codex-connector[bot]`) is
switched off for this repo (2026-12-08), the gate does not count a mention, and an `@`
handle notifies whoever holds that login. The Codex review is the laptop's CLI run. The
review script's comment puts a zero-width space after every `@`, so a verdict that
quotes a handle notifies no one.

## CodeRabbit (`.coderabbit.yaml`)

CodeRabbit reviews a PR only when asked: Codex is the standard review, and CodeRabbit
and Kody are asked for when wanted, or when Codex has no verdict to give. It is
advisory: `.coderabbit.yaml` turns off automatic review, approvals, requests for changes
and every feature that proposes or pushes a commit.

- **The file is the whole configuration.** It is the first layer CodeRabbit looks for,
  and with `inheritance: false` the organization's web settings are not merged under it;
  a key the file leaves out takes CodeRabbit's default. A dashboard "global override"
  still replaces what the file says. A PR from a branch of this repository is reviewed
  with the file **on its own branch**, so a change to it is in force on the PR that
  makes it. Each review's summary comment says, under "Recent review info", which file,
  branch and commit it used. `auto_review.base_branches` is every branch, so that a
  stacked PR (whose base is its parent's branch) is not skipped for its base.
- **What it posts.** On a push nobody asked it to review, a skip notice and a `skipped`
  check run. Asked, one summary comment, edited in place, which names the head it
  covered ("up to `<sha5>`") and says "No actionable comments were generated in the
  recent review." when it found nothing; a review or inline comments when it has
  findings; nothing into the PR description.
- **Its check is not its verdict.** The check run named `CodeRabbit` ends `success` when
  a review ended, with findings open or not; a skipped or paused review ends it
  `skipped`, a rate-limited or failed one `neutral`. It is not a required check.
- **Whether it has read a head** is `app/scripts/review_evidence.sh <PR#> <head-sha>
  <base>`: `read` only when its latest check run for this PR on that head (the one named
  `CodeRabbit`) concluded `success`, having started since the PR had the diff it has
  now (its marker names no base; after a retarget, or a base that grew into the PR's
  own history, ask it for a full review), and its summary comment, by the bot's own
  account, was updated since that run started and marks the head as covered.
  `pending` is no check run yet, `running` one not concluded, `none` a review that
  ended without reading the head. The marker and the check run's link to its PR are
  not documented by CodeRabbit, so the script is strict: another shape is not a read,
  and the fix is to the script.
- **A PR that changes `.coderabbit.yaml` is reviewed under its own version of it.** A
  path filter or a switched-off review in that diff changes what the "read" was; read
  the file's diff on such a PR as part of considering the review.
- **Asking for a review:** a comment that is only its command — `@coderabbitai full
  review`, or `@coderabbitai review` (the commits since its last review) — asked again
  after a later push. `@coderabbitai configuration` prints the resolved configuration
  with the source of each setting.

## Codex Review Gate (`codex-gate.yml`) — mandatory on Python PRs, on a posted review for docs/tooling

No reviewer posts a status check that says a review was read, so none can itself be
required in branch protection. `codex-gate.yml` bridges that with the required
status **`Codex Review Gate`**, operating in **two tiers**. The name, like the
`codex-considered` label, is historical: it means an AI review of the head was
considered, whichever reviewer read it. The workflow reads the label, the changed file
names and Codex verdict comments — nothing a reviewer bot writes:

**Tier 1 — Python files changed (app code):**
- Gate is 🔴 **RED** immediately when the PR opens.
- Clears to 🟢 **GREEN** only when the **`codex-considered`** label is applied.
- Run `app/scripts/request_codex_review.sh <PR#>` to review the head and wait for the
  verdict — in a bounded foreground call on the development laptop (`… <PR#> 540`), then
  `… <PR#> 540 --resume` to keep waiting on the same review (PR_WORKFLOW.md step 5).
- When Codex has no verdict to give, a review of the head asked of CodeRabbit or Kody is
  what is considered (PR_WORKFLOW.md § When Codex has no verdict to give).

**Tier 2 — Docs/tooling only (no `.py` files):**
- A PR with **no Codex verdict comment** → 🟢 **GREEN automatically** (no friction).
- Once the review script posts a verdict (a comment by a User whose first line is
  `<!-- codex-cli-review head=<sha> …`) → 🔴 **RED** until `codex-considered` is
  applied. A comment that only quotes the marker, a Bot comment and a hand-posted
  `@codex review` do not count.

**Both tiers:** A **new commit (`synchronize`) or a change of base (`edited`, with the
base changed) auto-removes the label**, so a changed diff must be re-considered.

> ⚠️ **Label race:** workflow runs are queued, not instant — a gate run still in
> flight from the **last push** strips the label even when the label was applied
> *after* that push (observed live on #584). Apply the label with
> **`app/scripts/apply_codex_considered.sh <PR#> 600 <reviewed-head-sha> <reviewed-base>`**
> (it refuses any other head or base; the review script prints it filled in), which waits for in-flight gate
> runs on the head SHA to drain, applies the label, and polls the `Codex Review
> Gate` commit status until it actually reports green (re-adding once if
> stripped).

**The label needs a review of the head.** The applier asks
`app/scripts/review_evidence.sh` and refuses (exit 5, nothing labeled) unless one of
the reviewers has read the head it is told: a Codex verdict comment for that head and
base, CodeRabbit's summary covering it with its check run concluded `success`, or a
summoned Kody's verdict on it. It prints which. A review is of one diff, so each is
held to the diff the PR has now: the Codex comment must name GitHub's merge base of the
head and base, and be by the repository's owner, a member or a collaborator (the
repository is public, and anyone may write a comment); CodeRabbit's and Kody's check
runs must have started since the PR had that diff — since it took the head (the
repository's activity log), was last retargeted (its issue events), and a push to its
base last moved the merge base (each push to the base since, compared). The applier
reads the evidence when it starts and again at the moment it writes the label, reads
the PR itself (head, base and merge base) just before the write and just after, and
removes a label it wrote on a PR that had moved by then. A hand-applied label skips that check and the race handling both —
never apply one.

**Every reviewer is advisory** — the gate requires a review was *considered*, never
that it was *agreed with*. Claude (the LLM) arbitrates what's actually true. To clear it:

1. `app/scripts/request_codex_review.sh <PR#>` — a clean verdict is posted and labeled
   by the script (its comment carries the consideration line).
2. Read any review of the same head asked of CodeRabbit or Kody. Fix each finding, from
   any reviewer, or answer it in a short **"Review consideration"** comment — which
   reviewers read the head, and what you accept / reject and why.
3. Apply the label race-safely: `app/scripts/apply_codex_considered.sh <PR#> 600 <head> <base>`
   with the reviewed head and base (waits out in-flight gate runs and confirms the gate goes green; plain
   `gh pr edit <PR#> --add-label codex-considered` can be silently race-stripped
   by a gate run queued from the last push).
4. `./dev pre-merge <PR#>` (from `app/`) reads the head once more before the merge. It
   requires the label on every PR, a docs-only one included, where the gate asks for none.

The label is the auditable record that a review of the head was read and considered. **Implementation note:**
the gate is a **commit status** (not a job check-run) so the `issue_comment`
trigger (the verdict comment) can update it on the PR head SHA — an issue_comment check-run wouldn't
attach to the PR commit, but a posted status does. **Caveat:** `main` keeps
admin-bypass (`enforce_admins=false`), so a RED gate is a strong, visible signal +
audit trail, not an unbreakable lock — fitting "truth rests with Claude, who clears
it." Set `enforce_admins=true` for a hard lock (also blocks legitimate bypasses,
e.g. every reviewer being out at once).

## Verifying / re-enabling a reviewer

**Codex:** `codex debug models` must list the model the script names, with the effort it
names (the script checks both and exits 1 naming them); then run the script on a
throwaway PR and read the comment it posts. **CodeRabbit:** open a throwaway PR, ask it
for a review and wait about nine minutes; its summary comment's "Recent review info"
names the `.coderabbit.yaml` it used. **Kody:** open a throwaway PR, summon it, read
what it posts, then close the PR.

```bash
# 1. Throwaway PR with a trivial diff
git checkout -b test/reviewer-check main
echo "scratch" > SCRATCH_REVIEW_TEST.md && git add SCRATCH_REVIEW_TEST.md
git commit -m "test: reviewer connectivity check (throwaway)"
git push -u origin test/reviewer-check
gh pr create --base main --head test/reviewer-check \
  --title "test: reviewer connectivity (throwaway — will be closed)" \
  --body "Throwaway. Will be closed; do not merge."

# 2. Review it: Codex from the laptop, CodeRabbit and Kody by their commands
app/scripts/request_codex_review.sh <PR#> 540
gh pr comment <PR#> --body "@coderabbitai full review"
gh pr comment <PR#> --body "@kody start-review"
gh pr view <PR#> --json reviews,comments \
  -q '(.reviews[], .comments[]) | select(((.author.login//"")|test("kody|kodus|coderabbit";"i")) or (.body|contains("<!-- codex-cli-review "))) | "[\(.author.login)] \(.state // "comment"): \(.body | split("\n")[0:2] | join(" "))"'
app/scripts/review_evidence.sh <PR#> "$(gh pr view <PR#> --json headRefOid -q .headRefOid)" main

# 3. Clean up — the PR never merges
gh pr close <PR#> --delete-branch
```

A Codex CLI refusal (sign-in, usage limit) is the script's exit 1 with the CLI's own
lines (exit 1 is also a verdict withheld or not posted: read which); on a real PR, a
review of the head asked of CodeRabbit or Kody then stands in (PR_WORKFLOW.md § When
Codex has no verdict to give). A Kody "Code Review Complete" check means Kody is
working.

## Branch protection (`main`)

Classic protection: **require a PR + two green checks ("CI Gate" and "Codex
Review Gate"); no human approval required; admins can bypass.** The Codex review is
the laptop's script; CodeRabbit reviews only on its command, and its `CodeRabbit`
check is **not** a required one (it reports that a review ended, not what it found);
Kody reviews only on `@kody start-review`. **CI Gate is the only automatic mechanical
gate**. The required **`Codex Review Gate`** (see above) is red on a Python PR until
`codex-considered`, and on a docs/tooling PR only while a posted verdict is
unconsidered. Kody runs in request-changes mode, so a Kody `CHANGES_REQUESTED` holds
the merge when summoned.

```bash
gh api -X PUT repos/linguistic76/skuel/branches/main/protection \
  -f 'required_status_checks[strict]=true' \
  -f 'required_status_checks[contexts][]=CI Gate' \
  -f 'required_status_checks[contexts][]=Codex Review Gate' \
  -f 'required_pull_request_reviews[required_approving_review_count]=0' \
  -F 'enforce_admins=false' \
  -F 'restrictions=null'
```

## One-time dashboard steps (cannot live in the repo)

- **Hosted Codex reviewer:** **switched off for this repo** on GitHub (2026-12-08;
  Settings → Applications → Installed GitHub Apps → ChatGPT Codex Connector). It posts
  nothing here, and a mention of its handle requests no review. The Codex review is the
  laptop's CLI run (`app/scripts/request_codex_review.sh`), which runs with connected
  apps off and does not use that connector. Its own dashboard
  (`chatgpt.com/codex/cloud/settings/code-review`) matters only if the connector is given
  this repo again; auto-review is **OFF** there (2026-05-25): the "Personal auto review
  preferences" toggle is **off**, and `linguistic76/skuel`'s "Auto code review" =
  **"Follow personal preferences"** (→ off). (The "Personal Review Trigger Preference"
  dropdown only picks *when* auto-review fires — it has **no "off" option**, so it is
  *not* the switch; the personal toggle + per-repo setting are.)
- **CodeRabbit:** the app is installed on `linguistic76/skuel` (GitHub → Settings →
  Applications), and everything else is `.coderabbit.yaml`. Two things live only in its
  dashboard (`app.coderabbit.ai`): the **configuration source** (Auto — a same-repository
  PR is reviewed with the file on its own branch) and any organization **global
  override**, which replaces what the file says for the keys it sets. Leave the
  overrides empty so the file stays the whole truth.
- **Kodus:** four dashboard steps at `app.kodus.io`:
  1. ensure a **BYOK** LLM key is configured (Kody can't review without it);
  2. **auto-review is OFF** (2026-05-25) via the **"enable automatic code review"**
     toggle in the Code Review settings (Mike-controlled — flip it back on to restore
     auto-review; off = **on-demand only**, `@kody start-review`). When OFF, pushes
     show a "Code Review Skipped" check. On 2026-05-24, with
     `automatedReviewActive: false` committed, Kody still auto-reviewed until this
     toggle went off. Kodus documents a cause that fits: the file is ignored until
     step 3 is on, and whether step 3 was on then is not recorded — so that
     observation does not show the file flag is unhonoured. Keep the toggle and the
     file in agreement;
  3. **`kodusConfigFileOverridesWebPreferences` ON** for `linguistic76/skuel`
     (Settings → Code Review → the repository → General). Kodus reads this switch
     from the web config only — it cannot be set from the file. While it is OFF,
     every key in `kodus-config.yml` is ignored; while it is ON, the file (read from
     `main`) is merged over the web settings and governs the review categories
     (v2: bug / security / performance / business logic), the `high` severity
     floor, the manual follow-up cadence, draft skipping, the status check,
     request-changes mode, the disabled PR summary and memory approval;
  4. **Kody Rules** are dashboard-only — they never live in the repo file.
