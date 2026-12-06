# AGENTS.md

Repository guidance for AI coding agents (OpenAI Codex and any other agent that
reads `AGENTS.md`). Codex applies the **closest** `AGENTS.md` to each changed
file, so this top-level file sets repo-wide expectations. Most code lives under
`app/`; the authoritative, detailed specification is `app/CLAUDE.md` plus
`app/docs/` — read those when you need the "why."

SKUEL is a uv-based Python monorepo. The app is at `app/`; CI workflows are at
`.github/workflows/`.

## Review guidelines

Flag a change when it violates one of these. These are SKUEL's enforced
invariants — keep comments focused on real, high-priority risks.

### Error handling
- Services return `Result[T]`. Use `.is_error` (never `.is_err`).
- Create errors with the `Errors` factory; propagate across type boundaries with
  `Result.fail(result)` (not `return result`). Use `.expect_error()` only to
  *read* an error.
- Route handlers use `require_found(result, resource, uid)` for the fetch +
  not-found guard.
- No bare `except Exception`. Use the specific tuples in
  `app/core/utils/exception_types.py` (`NEO4J_EXCEPTIONS`, `LLM_EXCEPTIONS`,
  etc.). Intentional broad catches must carry a `# intentional-broad:`,
  `# safety-net:`, or `# skuel-lint: disable=SKUEL017` annotation.

### Enums over magic strings
- No raw string comparisons for roles, scopes, statuses, relationships, or
  domains. Use `EntityType` / `NonKuDomain` (entity & domain discriminators),
  `RelationshipName` (edges), and the domain enums in `app/core/models/enums/`.
- Presentation logic belongs on enum methods; magic numbers live in
  `app/core/constants.py`.

### Neo4j / persistence
- No APOC above the boundary — `core/`, `adapters/inbound/`, `ui/` (SKUEL001,
  CRITICAL, unsuppressable). `apoc.meta.*` is NOT an exception to this rule: it
  is banned there too. The `apoc.meta.*` allowance is the Neo4j *server* plugin
  allowlist (`dbms_security_procedures_allowlist` in the compose file), exercised
  only by two integration modules: `tests/integration/test_apoc_canary.py`
  (permissive fixture — "is the plugin alive?") and
  `tests/integration/test_apoc_allowlist_lockdown.py` (compose-shaped container —
  "is the lockdown on?"). They require opposite server configs, so neither can
  absorb the other. Domain Cypher is pure Cypher.
- Domain-specific Cypher belongs on the domain backend; services call
  `self.backend.method_name()` and never inline `execute_query()`.
- Cross-domain aggregation stays in services, not backends.

### Type safety
- Every new `Any` must be justified with a `# boundary:` comment, or replaced
  with a specific type (`Neo4jProperties`, `FT`, a domain model, a TypedDict).
- New protocol methods and route handlers return a concrete model or TypedDict —
  not `Result[Any]`. `Result[FT]` is correct for HTMX fragment handlers.
- `./dev quality` enforces **0 MyPy errors**; a regression is a blocker.

### Ownership & auth
- User-owned reads return **404** (not 403) for entities the user doesn't own.
- Role gates use named functions, never lambdas (SKUEL012). Credential reads use
  `get_credential()`, never raw `os.getenv()` on credential-shaped names
  (SKUEL019).

### Style / general
- No `hasattr()` — use Protocol / `isinstance` / `getattr` (SKUEL011).
- No lambdas (SKUEL012). No `print()` in production code — use the logger
  (SKUEL015). `print()` is fine in interactive CLI scripts.
- `async def` only when the function awaits I/O; otherwise `def`.
- **Present tense, no history in comments/docstrings:** a comment states what the
  code does now. Flag a docstring or comment that narrates what the code used to do,
  which PR changed it or when ("used to", "no longer", "fixed 2026-…", "#NNN") —
  that belongs in the commit message and the ADR/`done/` doc; a pointer to the
  record is fine, a retelling is not.
- **One Path Forward:** SKUEL keeps no backward-compatibility shims. Flag added
  legacy wrappers, deprecation periods, or alternative code paths — the old path
  should be deleted, not preserved.
- Downloadable documents are Markdown (`.md`). Flag any new binary document
  format (PDF is reserved for finance invoices).

## Triggering a review
- **No AI reviewer runs on its own.** What runs automatically is the mechanical
  **CI Gate** (and the Codex Review Gate below, which checks only that a review was
  considered). Each PR gets **one Codex review per head**, run from the development
  laptop: `app/scripts/request_codex_review.sh <PR#>`. A PR opened by a cloud session is
  reviewed the same way, by its number, from the laptop.
- **Codex** is the Codex CLI on the laptop, signed in to the business workspace, on its
  top model at reasoning `max` (the script names both once and checks them against the
  CLI's catalog, `codex debug models`). It reviews the PR's fetched head
  (`refs/pull/<N>/head`) against `origin/<base>`, whatever the laptop's own checkout
  holds, with this file as its guidelines, in a worktree of a private repository outside
  the repository, fetched into and holding only what those two refs reach (the checkout
  runs no git hook and reads no user git configuration; the repository's own git
  directory, its config and its other objects are never readable, and nothing is
  fetched into it) — under a clean environment whose PATH holds only absolute entries,
  without the user's CLI configuration or rules, with the account's connected apps
  turned off, and a read sandbox narrowed to that worktree, the private repository, the
  system tools and the CLI's own files (no other part of the home directory, no
  credentials). Its verdict is read from the CLI's session record, never from its
  prose, and posted as **one PR comment** whose first line is the marker
  `<!-- codex-cli-review head=<sha> base=<branch> merge-base=<sha> model=… effort=…
  … digest=… -->`; a verdict the repository's secret scan reports (a credential's
  format, or a credential name assigned a value) is withheld. A clean verdict is
  labeled by the script, only while the PR still has the head, base and merge base it
  reviewed.
- **Do not post `@codex review`** — nor write the handle anywhere in a PR's body or
  comments, even in a code span: the hosted Codex reviewer (`chatgpt-codex-connector`)
  answers any mention, with a second review, on a model nobody chose, that no script
  reads and the gate ignores (or, with no cloud environment, a request to create one).
  The review script's comment puts a zero-width space after every `@`, so a verdict
  that quotes the handle summons nothing. Whether to disconnect the hosted reviewer is Mike's call
  (its dashboard, `chatgpt.com/codex/cloud/settings/code-review`, where auto-review is
  OFF).
- **Codex is ADVISORY — not authoritative.** Treat its findings as input; Claude /
  the LLM arbitrates what is actually correct (consider, then accept *or reject*).
  ⚠️ Codex sometimes reasons from this repo's *prior* configuration (e.g. asserting a
  review-trigger state that no longer holds) — verify any claim about repo/review state
  against current reality before acting on it.
- **Kody** (`kody-ai`): auto-review is **OFF** (app.kodus.io "enable automatic code
  review" toggle off). It reviews only on **`@kody start-review`**; when a PR opens it
  posts a "Code Review Skipped" check. When summoned it runs in request-changes mode, so
  a Kody `CHANGES_REQUESTED` holds the merge. Its scope is **semantic risk CI cannot
  prove** — the four v2 categories (bug, security, performance, business logic) at
  `high` severity and above, plus the dashboard Kody Rules; it adds no generated PR
  summary.
- **Waiting on the review from an agent harness:** a review at `max` runs for about
  twenty minutes, and the script launches it detached, so it outlives the call that
  started it. Wait in bounded **foreground** calls under the harness's tool timeout:
  `app/scripts/request_codex_review.sh <PR#> 540`, then, on exit 3,
  `app/scripts/request_codex_review.sh <PR#> 540 --resume` until it ends. Every call after
  the first waits on the same review; `--resume` never starts one, and a plain run starts
  another only when the last attempt left no verdict. Exits: **0** clean (posted,
  labeled), **2** findings (posted), **3** still running (nothing posted), **1** anything
  else — a refusal by the CLI prints the CLI's own lines.
- **A usage-limit refusal goes to Mike.** The script prints the account's two usage
  windows (5-hour and weekly) before it launches and after the run. The first time the
  CLI refuses on its usage limit, stop and tell Mike: Kody (`@kody start-review`) is the
  fallback he can call, never a silent one, and `@codex review` is never the fallback.
- **Codex Review Gate** (required check, `.github/workflows/codex-gate.yml`), two tiers:
  a PR that changes Python files is **RED** until the **`codex-considered`** label is
  applied; a PR with no Python files passes unless a Codex verdict comment (the marker
  above) is on it and not yet considered. A new commit or a change of base clears the
  label. Clear it: a clean verdict is labeled by the review script; on findings, fix each
  or answer it in a short PR-side "Codex consideration" note (accept/reject + why), then
  `app/scripts/apply_codex_considered.sh <PR#> 600 <reviewed-head-sha> <reviewed-base>`
  — the review script prints it filled in, and the applier refuses any other head or base
  (race-safe: a gate run still queued from the last push strips a bare
  `gh pr edit --add-label`; the script drains in-flight runs and confirms the gate goes
  green).
- **Required checks on `main`:** **CI Gate** (mechanical — tests/types/lint/cypher/
  route-audit) **and Codex Review Gate**. `main` keeps admin-bypass.
- To change a reviewer's auto-behavior, flip its **dashboard** toggle (the hosted
  Codex reviewer: the settings URL above — "Personal auto review preferences" / the
  per-repo "Auto code review", both OFF; Kody: app.kodus.io "enable automatic code
  review"). Kodus ignores the
  committed `kodus-config.yml` entirely unless the repository setting
  `kodusConfigFileOverridesWebPreferences` is ON in app.kodus.io; only then is the
  file (read from `main`) merged over the dashboard values. Keep the dashboard toggle
  and the file's `automatedReviewActive: false` in agreement. See
  `.github/workflows/README.md` for the full reviewer map.
