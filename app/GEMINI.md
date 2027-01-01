# SKUEL — Antigravity Workspace Guide

Concise orientation and routing index for working in `app/` (kept well under the
24 KB rule limit). `../.agents/rules.json` registers it, so it loads whether a
session starts in `app/` or at the repository root. Commands run from `app/`, and
a path that starts with `/` is relative to `app/`.

Detailed per-subsystem givens live in `/CLAUDE.md`, the plain-English system map
in `/docs/architecture/CORE_ARCHITECTURE_MAP.md`, the generated graph schema in
`/docs/reference/GRAPH_CONTRACT.yaml`, and PR/Codex review mechanics in
`../AGENTS.md`.

The SKUEL skills under `app/.claude/skills/` are registered via
`../.agents/skills.json` and load on demand — activate the relevant skill before
making non-trivial changes in its area.

---

## Live Systems — Only Mike Can Allow These

The development laptop's `.env` is the live setup: it points at the graph SKUEL
runs on (AuraDB) and selects the FULL tier, with real provider keys. Ask Mike
before any of these, every time:

- **A write to the live graph.** Reading it is fine. Composing the app is a
  write: `./dev serve`, or any script that calls `compose_services`, syncs the
  indexes and deletes expired sessions and tokens at boot. A probe that only
  reads builds the driver and the one service it needs. `./dev` commands that
  sync, backfill, reconcile or prune write to it too.
- **A call to OpenAI, Anthropic or Deepgram.** `pytest` composes the test app at
  the CORE tier, with no provider client, whatever `.env` says. The `--live-ai`
  option composes it at FULL with the real keys, and a test can then send text
  to a provider: never pass it without asking (`/TESTING.md` § The Test App's
  Tier).
- **A write to a real vault, a sign-in, or a deploy.**

---

## Core Values & Stance

- **SKUEL Values (`/docs/design-principles/VALUES.md`):** SKUEL is built on
  FastHTML, HTMX, Alpine.js, HTML, Tailwind CSS, Neo4j, and Python. Start from
  each library's own documentation, follow its intended usage, stay out of its
  way, and add no unnecessary abstraction or layer.
- **One Path Forward:** Keep no backward-compatibility shims, deprecation
  wrappers, or parallel code paths. Delete abandoned code immediately and update
  all call sites. Register deliberately staged-but-unwired work in
  `scripts/detect_bloat.py` (`PLANNED_*`).
- **Code Responsibility:** Fix genuine bugs, staleness, or DRY violations you
  encounter in files you touch, without expanding into unrequested redesigns.
- **Analog + Digital Runtime:** The Analog layer (graph, CRUD, ingestion,
  keyword search, analytics, `UserContext`) is complete at `$0`
  (`INTELLIGENCE_TIER=core`). The Digital layer adds embeddings, vector search,
  LLM feedback, and Askesis (`INTELLIGENCE_TIER=full`). Dependencies fail fast
  at bootstrap (Neo4j always required; OpenAI/Deepgram FULL-tier only).
- **Present Tense, No History:** Comments and docstrings state what the code
  does now. History, PR numbers, and dates belong in commit messages, ADRs
  (`/docs/decisions/`), and `/docs/roadmap/done/`.
- **Preferred Document Format:** Serve downloadable user content as Markdown
  (`.md`). PDF is reserved for finance invoices.

---

## Architecture at a Glance

- **25 `EntityType` values** (`core/models/enums/entity_enums.py`):
  - **Activity (6):** `Task`, `Goal`, `Habit`, `Event`, `Choice`, `Principle`
  - **Activity Templates (6):** `TaskTemplate`, `GoalTemplate`, `HabitTemplate`, `EventTemplate`, `ChoiceTemplate`, `PrincipleTemplate`
  - **Curriculum (4):** `Ku`, `PathStep`, `LearningPath`, `Exercise`
  - **Forms (2):** `FormTemplate`, `FormSubmission`
  - **Learning Loop (4):** `UserEntry`, `EntryReport`, `ActivityReport`, `Interaction`
  - **Other (3):** `RevisedExercise`, `LifePath`, `Resource`
- **4 `NonEntityDomain` values:** `FINANCE`, `GROUP`, `CALENDAR`, `LEARNING`.
- **5 Cross-Cutting Systems:** `UserContext` (`core/services/user/unified_user_context.py`), Search (`SearchRouter`), Calendar, Askesis, Messaging.
- **Request & Persistence Flow:**
  - HTTP → FastHTML route (`adapters/inbound/`) → Pydantic edge validation (`core/models/{domain}/{domain}_request.py`) → Domain Service facade (`core/services/`) → `core/ports/` protocol → `UniversalNeo4jBackend[T]` (`adapters/persistence/neo4j/backends/`) → Neo4j (`:Entity` + domain `NeoLabel`).
  - Composition root: `services_bootstrap/`. UI rendering: `ui/` (route→UI TypedDicts live in `ui/page_contexts.py`, not `core/ports/`).

---

## Non-Negotiable Invariants

These are mechanically enforced by `./dev quality` and unit tests:

- **Error Handling:** Services and backends return `Result[T]`. Check
  `.is_error` (never `.is_err`). Create errors with `Errors` (`Errors.not_found`
  takes a resource name only; put diagnosis in `reason=`). Propagate across type
  boundaries with `Result.fail(result)`. Use specific tuples from
  `core/utils/exception_types.py` instead of bare `except Exception` (or mark
  intentional catches with `# intentional-broad:` / `# safety-net:`). Routes use
  `@boundary_handler` and `require_found(result, resource, uid)`.
- **Types & Layer Boundaries:** Maintain 0 MyPy and 0 Pyright errors. Domain
  models are `@dataclass(frozen=True, kw_only=True)` read/written directly by
  `adapters/persistence/neo4j/neo4j_mapper.py` (no DTO tier).
  - `core/` never imports `adapters/` (SKUEL022) or `ui/` (SKUEL032) at runtime.
  - `ui/` never imports `adapters/` at runtime (SKUEL027).
  - `self.backend` in `core/` is typed against a `core/ports` protocol — never a
    concrete adapter or `Any` (SKUEL023).
  - Every new `Any` carries a `# boundary:` comment or is replaced with a
    concrete type (`Neo4jProperties`, `FT`, domain model, `TypedDict`).
  - Every route handler declares its narrowest runtime-imported return (`FT`,
    `HtmlDocument`, `FtResponse`, `Response`, or `Result[T]` under
    `@boundary_handler`), never `None`/`Any`/`Result[Any]`.
- **Neo4j & Cypher:** Pure parameterized Cypher lives strictly below
  `adapters/persistence/neo4j/` (no APOC above boundary — SKUEL001; no raw
  Cypher in `core/`/`adapters/inbound/`/`ui/` — SKUEL021; parameterized values —
  CYP003). Labels, edges, and `entity_type` literals must come from `NeoLabel`,
  `RelationshipName`, and `EntityType` (SKUEL030/CYP011).
  - Status writes go through `backend.update_with_status_guard(uid, updates,
    guard)` with `status_transition_guard(...)` (ADR-087) — never blind
    `backend.update({"status": ...})`.
  - Whole-set reads use `find_all_by` (`core/services/whole_set_read.py`), not
    bare paged `find_by` (default limit 100).
  - A stored instant is aware UTC (`now_utc()`); "today" is today in a zone
    (`today_in(zone)`). Never `datetime.now()` or `date.today()`: the process
    runs in its host's zone (ruff `DTZ`, SKUEL038).
- **Auth, Ownership & Routes:**
  - User-owned reads return **404** (not 403) when unowned, enforced only via
    `build_search_visibility_clause()` or route-level `verify_entity_ownership`
    / `require_owned_entity` (ADR-085).
  - Role gates (`@require_admin`, `@require_teacher`, `@require_role`) take
    named functions (no lambdas), take `request: Request` first (imported from
    `adapters.inbound.fasthtml_types`, SKUEL035), declare `current_user: Any =
    None`, and read `UserUID(current_user.uid)` (never
    `require_authenticated_user()` inside a role-gated handler, SKUEL036).
  - Mutations declare `methods=["POST"]` (or their unsafe verb). Never bind
    `body: Model` or typed query params (`int`/`bool`/`date`/enum) in FastHTML
    handler signatures — use `parse_body` / `parse_json_body` /
    `parse_form_body` and `parse_*_param_strict` from `route_helpers.py`.
  - Never use `routes.append()` with `@rt()` — the decorator registers directly.
- **Tooling & Style:** Use `uv` exclusively (`uv run`, `uv add`; never `pip` or
  `poetry`). No `hasattr()` (SKUEL011), no `lambda` (SKUEL012), no `print()` in
  runtime code (use `get_logger`, SKUEL015), `async def` only when awaiting I/O
  (SKUEL029).

---

## Fresh-Assistant Gotchas

1. **Protocol suffix trap:** `KuOperations`, `PsOperations`, and `LpOperations`
   are **backend** protocols despite the route-facing `*Operations` suffix.
   Verify the layer before typing `self.backend` or a route parameter.
2. **UID grammar & never-sniff:** Authored UIDs use dot form verbatim
   (`ku.{ns}.{slug}`, `ps.{ns}.{slug}`, `lp.{ns}.{slug}`, `ex.{ns}.{slug}`);
   generated UIDs use `{prefix}_{16 hex}`. Colon UIDs are retired. Never infer
   entity kind from a UID string (SKUEL034) — read label, `entity_type`, or edge.
3. **Curriculum is content-vault-only (ADR-091):** The app never authors `Ku`,
   `PathStep`, `LearningPath`, `Exercise`, or Activity Templates; all curriculum
   enters via content-vault sync. `PathStep` is the curriculum content unit
   (there is no `Lesson` entity); `Exercise` is subordinate applied knowledge.
4. **Journals & Finance:** Journals is the conceptual 7th Activity Domain with
   no `EntityType` (periodic notes are `UserEntry`, audio/file transcription
   writes flat to `je_out/` with zero DB persistence, AI workshop saves to
   `:ConversationSession`). Finance is an admin-only Firefly III sidecar (no
   `:Expense` label).
5. **Submit vs Share (ADR-088):** `Submit` (`SUBMITTED_TO_GROUP`,
   `SUBMITTED_TO_TEACHER`) is a feedback request; `Share` (`SHARES_WITH`,
   `SHARED_WITH_GROUP`) grants visibility. Their readers never cross.
   `Visibility` is `{PRIVATE, PUBLIC}` only.
6. **Search & Query:** `SearchRouter` is the sole external search path;
   owner-scoped domains require `user_uid`. There is no `CypherGenerator` class
   — use `UnifiedQueryBuilder` and module-level functions in `query/cypher/`.
7. **Vendored JS & PWA:** Upgrading Alpine or HTMX touches `ui/theme.py`,
   `static/vendor/`, `static/service-worker.js` `PRECACHE_URLS`, and
   `CACHE_VERSION`.
8. **Tracked vs Scratch (`scripts/audit_untracked_refs.py`):** `app/plans/` is
   gitignored scratch space. **Nothing tracked may cite `plans/` or external
   assistant memory/artifact paths.** Graduate anything citable to
   `docs/roadmap/` (open) or `docs/roadmap/done/` (executed). Keep cross-session
   working notes in `app/plans/` or `docs/roadmap/` so every assistant sees them.
   A rule for one machine goes in `../.agents/rules/<name>.local.md`, which git
   ignores.

---

## Daily Commands (run from `app/`)

```bash
./dev quality                 # Full gate: Ruff, SKUEL lint, Cypher, audits, skills, bloat, OSV, ShellCheck, MyPy, Pyright
./dev quality --fast          # Skip MyPy + Pyright while iterating
./dev format                  # Ruff format
./dev lint                    # Ruff + SKUEL linter (--strict)
./dev health                  # Doc links, xrefs, dead modules, stale names, secrets (--list for roster)
./dev docs-check              # Flag docs and skills referencing files changed in HEAD (pass a ref for another commit)
./dev bloat                   # Dead-code & PLANNED_* audit
./dev css-prod                # Rebuild minified static/css/output.css (checked by CI CSS Freshness; not in ./dev quality)
./dev test-js                 # JS unit tests (vitest over static/js/)
uv run pytest tests/unit/     # Unit test tier (or target a specific file)
uv run pytest tests/integration/<file>.py  # One integration file (Neo4j testcontainers)
./dev pre-merge <PR#>         # Verify CI Gate + Codex Review Gate + reviewed head before gh pr merge
```

**Laptop rule:** Never run the unit and integration tiers simultaneously on the
development laptop, and leave the whole integration tier to CI.

**CSS freshness:** `./dev quality` does not rebuild Tailwind CSS. After changing
`static/css/input.css` or Tailwind classes in scanned UI/template trees, run
`./dev css-prod` (`npm run css:prod`) and commit any `static/css/output.css`
diff before pushing.

**Merge policy:** Once CI Gate and Codex Review Gate are green, a review of the
final head has been obtained and considered, `./dev pre-merge <PR#>` passes, and
no earlier merge's CI run is still running on `main`, merge autonomously with a
bare `gh pr merge <PR#> --squash --delete-branch` (no `--admin`, no per-merge
ask; see `../AGENTS.md` and `/docs/development/PR_WORKFLOW.md`). For stacked
PRs, rebase and retarget any child PR onto `main` before deleting the base
branch (or omit `--delete-branch` until the child is safe), since branch
deletion auto-closes open stacked PRs.

---

## Where to Look Next

| Task | Start Here |
|------|------------|
| System mental model | `/docs/architecture/CORE_ARCHITECTURE_MAP.md`, `/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md` |
| Detailed domain/subsystem givens | `/CLAUDE.md` (read the relevant section) |
| Graph labels, edges, traits | `/docs/reference/GRAPH_CONTRACT.yaml`, `neo4j-cypher-patterns` skill |
| Activity domains (6) / facades | `activity-domains` skill, `/docs/guides/BASESERVICE_QUICK_START.md` |
| Curriculum (Ku/PS/LP/Exercise) | `curriculum-domains` skill, `/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md` |
| Routes, FastHTML, UI, Alpine/HTMX | `fasthtml`, `domain-route-config`, `skuel-ui`, `ui-browser`, `ui-error-handling` skills |
| Error handling & typing | `result-pattern`, `python`, `pydantic` skills, `/docs/patterns/ERROR_HANDLING.md` |
| Auth, ownership, CSRF, security | `security` skill, `/docs/patterns/AUTH_PATTERNS.md`, `/docs/patterns/OWNERSHIP_VERIFICATION.md` |
| Ingestion & Obsidian VaultBridge | `/docs/patterns/UNIFIED_INGESTION_GUIDE.md`, `/docs/decisions/ADR-070-bidirectional-vault-bridge.md` |
| Tests | `pytest` skill, `/TESTING.md` |
| PR & multi-PR arc workflow | `../AGENTS.md`, `/docs/development/PR_WORKFLOW.md`, `/docs/development/ARC_WORKFLOW.md` |
