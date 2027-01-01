# SKUEL — Claude Code Project Instructions

Quick-reference for working in this codebase: terse givens, each pointing (`**See:**`) to the authoritative doc for detail. Sections are grouped under themed banners below. Editorial rule: keep sections short — prose and examples live in the linked docs, not here (see [Documentation Architecture](#documentation-architecture)).

## Working Conventions & Development Philosophy

- We use uv for package management and for running files.
- **Preferred document format: Markdown (`.md`).** Downloadable content (exercises, worksheets, reports) is served as `.md` so users can open, edit, and respond in any text editor or Obsidian. PDF is reserved for finance (invoices). Never introduce a new binary document format when `.md` will do.

### SKUEL Values

**Core Principle:** "SKUEL is made possible by the technologies it is built on — support them and stay out of their way"

Values reflect SKUEL's character and rank above every principle below: when a principle and a value disagree, the value decides. They are applied pragmatically, not idealistically — SKUEL has to work, and the values direct how each change is made.

- **The technologies:** FastHTML, HTMX, Alpine.js, HTML, Tailwind CSS, Neo4j, Python. What SKUEL can do is their work, not the result of ingenuity in SKUEL's own engineering.
- **The values:** humility; listen to the library (its documentation and conventions direct how SKUEL is developed); stay out of the way; support them working together; no undue complexity (no abstraction that is not necessary); open source.
- **Before adding something, ask:** does the library already do this; is this how it is meant to be used, by its own documentation; does this stand between a developer and the library; would the code be clearer without it.
- **Held by reading, asking and removing:** a change to how SKUEL uses a technology starts from that technology's documentation; a change that adds an abstraction, a layer or a new kind of thing answers the four questions where it is proposed; code that sits over a core technology states, where it is defined, what the library does not do that it does, and is removed when it cannot; a change that leaves SKUEL smaller and still working counts as much as one that adds; a new lint rule, test or census is machinery too and is asked the same four questions.
- **How each technology is meant to be used** is on the page, quoted from its own documentation with what that asks of SKUEL.

**See:** `/docs/design-principles/VALUES.md`

### Code Responsibility Philosophy

**If you see a problem, fix it.** Don't look the other way. Take responsibility to make the code better.

When working in a file or area of the codebase, address problems you encounter — wrong comments, stale docs, security issues, DRY violations, naming inconsistencies. SKUEL does not reward passive observation of bad code.

**This is not a license for scope creep.** Fix what is genuinely wrong. Don't redesign systems you were not asked to touch. The distinction: a bug you notice while working nearby should be fixed; a large refactor you think would be nice requires a deliberate decision.

### One Path Forward - Core Development Philosophy

**SKUEL does NOT maintain backward compatibility.** When a better pattern emerges, the old pattern is removed entirely. No legacy wrappers, no deprecation periods, no alternative paths. Update all call sites immediately. Dead code is deleted, not archived.

**Abandoned ≠ staged:** deliberately staged-but-unwired work is NOT dead code — register it in the bloat detector's PLANNED tier (`PLANNED_EVENTS`/`PLANNED_METHODS`/`PLANNED_TEMPLATES`/`PLANNED_EMBEDDING_MAPS` in `scripts/detect_bloat.py`) as a visible completion backlog. One Path Forward deletes the abandoned, never the staged.

**Design Philosophy:** Type errors are teachers, showing us where components don't flow together properly. When errors appear, investigate the fundamental design first rather than working around with quick fixes.

**See:** `/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md`

### Analog-to-Digital Development Model

**Core Principle:** "Plain English in, working code out"

Explicit human-AI partnership: the human provides intent in plain language, the AI provides architectural judgment and pattern consistency. The Activity DSL (`@context(task)`, `@when()`, `@priority()`) is its purest expression — near-natural language parsed into typed structures. Plain-English domain descriptions and ADRs are the authoritative specification; the code is the translation, not the source of truth.

**See:** `/docs/dsl/DSL_SPECIFICATION.md`

### Analog + Digital Runtime Architecture

**Core Principle:** "The Analog layer is not a degraded version of the Digital layer — it is the foundation"

SKUEL separates runtime into two layers. The **Analog layer** (graph structure, CRUD, ingestion, keyword search, analytics, user context) is complete on its own — fully functional at $0 with no API keys. The **Digital layer** (embeddings, vector search, LLM feedback, Askesis) enhances the Analog layer with machine understanding. Toggle with `INTELLIGENCE_TIER=core|full` in `.env`.

**See:** `/docs/architecture/ANALOG_DIGITAL_ARCHITECTURE.md`, `/docs/architecture/GRACEFUL_DEGRADATION_ARCHITECTURE.md`

### Fail-Fast Dependency Philosophy

**Core Principle:** "All dependencies are REQUIRED - no graceful degradation"

**Required at bootstrap:** Neo4j (always). OpenAI and Deepgram are FULL-tier only — not read in CORE mode. **Only 2 valid `None` cases:** True circular dependencies, unimplemented features (explicit TODOs).

### Knowledge Substance Philosophy

**Core Principle:** "Applied knowledge, not pure theory"

SKUEL measures knowledge by how it's LIVED. Substance accrues from lived activity across Habits, UserEntry (grounded knowledge notes and activity notes — explicit `@ku()` refs via EXTRACT_ACTIVITIES ADR-069 + vector grounding via `EntryGroundingService` on both, never a `private: true` note; two writers, one `KnowledgeReflectedInEntry` event), Choices, Principles, Events, and Tasks (the owner's links + vector grounding via `TaskGroundingService` once FULL embeds the task — one pass with entries, `KnowledgeGroundingService`; one `KnowledgeAppliedInTask` event) — each with a per-contribution weight and a per-domain cap. Total capped at 1.0.

**See:** `/docs/architecture/knowledge_substance_philosophy.md`

## Domain Model & Content

### Entity and Ku

**Core Principle:** "Entity is the universal base. Ku is one type of Entity."

`Entity` is the base frozen dataclass for all 25 domain types. The `entity_type` field discriminates which kind of entity it is.

- **PathStep** (`EntityType.PATH_STEP`, extends `Curriculum`) — THE curriculum content entity. Composes Kus into learning content and sits within LearningPaths. Services in `core/services/ps/`. Facade: `PsService` in `core/services/ps_service.py`.
- **Ku** (`EntityType.KU`, extends `Entity`) — atomic knowledge unit. Lightweight ontology/reference node. Services in `core/services/ku/`.
- **Exercise** (`EntityType.EXERCISE`, extends `Curriculum`) — the instruction template that closes the learning loop. Curriculum only (ADR-091 S2, S4): authored and edited only in the content vault, owned by no user, naming its teacher (`(Exercise)-[:REVIEWED_BY]->(User)`); `CURRICULUM` is its one scope and its read audience is PUBLIC. A learner submits once in progress on a PathStep that lists it. Service (reads only): `ExerciseService` in `core/services/exercises/exercise_service.py`.
- **Composition:** `(PathStep)-[:USES_KU]->(Ku)` — PathSteps compose atomic Kus into coherent learning content. `(PathStep)-[:HAS_EXERCISE]->(Exercise)` — written by the vault sync from the step's `exercise_uids`.
- **Learning loop (4 phases):** Exercise → UserEntry → EntryReport → RevisedExercise → UserEntry → ... The PathStep detail page (`/explore/ps/{uid}`) surfaces the loop — HTMX-loads exercises (with status), entries, and feedback via `/learning-loop/ps/{ps_uid}/*` fragments.
- **Knowledge principle:** PathStep IS knowledge. Exercise is APPLIED knowledge — subordinate to PathStep, not a peer. The membership is the `HAS_EXERCISE` edge, written by the vault sync from the step's `exercise_uids` — not a scoring/enrichment field. `EntityType.EXERCISE.is_applied_knowledge()` → `True`; `EntityType.LEARNING_PATH.is_curriculum_structure()` → `True`. **See:** `/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md`

### SKUEL's 25 EntityTypes + 5 Cross-Cutting Systems

**Core Principle:** "Everything flows toward the life path"

**Two lenses (ADR-055):** Subsystems (7 subsystems × 3 sections; encoded in Python by `Subsystem` + `EntityType.subsystem()`/`subsystems()` in `core/models/enums/entity_enums.py`) vs. 3-Layer (Curriculum → Action → Feedback). The **5 Cross-Cutting Systems** (UserContext, Search, Calendar, Askesis, Messaging) are infrastructure orthogonal to both lenses.

**The 25 EntityType values** cluster as: Activity (6: Task, Goal, Habit, Event, Choice, Principle — plus **Journals** conceptually as the 7th Activity Domain: Periodic Notes on `UserEntry`, zero-persistence Audio/File Transcription to `je_out/` via `ProcessingMode`, and the optional `/journals` AI reflection workshop, ephemeral until saved to `:ConversationSession`), Activity Templates (6: TaskTemplate, GoalTemplate, HabitTemplate, EventTemplate, ChoiceTemplate, PrincipleTemplate — PS-owned, spawn instances on engagement), Curriculum (4: Ku, PathStep, LearningPath, Exercise), Forms (2: FormTemplate, FormSubmission), Learning loop (4: UserEntry, EntryReport, ActivityReport, Interaction), Other (3: RevisedExercise, LifePath, Resource).

**Not EntityTypes:** MOC is emergent (any Entity with ORGANIZES edges). Group lives in `NonEntityDomain` (ADR-053). Finance is a Firefly III sidecar (ADR-052), admin-only.

**Service architecture:** `UniversalNeo4jBackend[T]` → `{Domain}Service` facade → sub-services. `.core` / `.search` / `.intelligence` / `.ai` are the *common* slots, not the whole set — `PsService` has 14, `HabitsService` 13, `AnalyticsService` none of the four. Read the facade's `__init__`; calling a sub-service from a caller is the documented API, with two narrow exceptions. **See:** `/docs/architecture/SERVICE_TOPOLOGY.md § When a caller may reach a sub-service`

**See:** `/docs/architecture/CORE_ARCHITECTURE_MAP.md` (plain-English 5-pillar entry map), `/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md` (full table, traits, UID formats), `/docs/architecture/SEVEN_SUBSYSTEMS.md`, `/docs/architecture/THREE_LAYER_LENS.md`, `/docs/architecture/JOURNALS_DOMAIN_ARCHITECTURE.md`, `/docs/architecture/ASKESIS_PEDAGOGICAL_ARCHITECTURE.md`, `/docs/patterns/SERVICE_CONSOLIDATION_PATTERNS.md`

### Curriculum Grouping Patterns

| Pattern | UID (authored = stored) | Topology | Metaphor |
|---------|-----------|----------|----------|
| Ku | `ku.{ns}.{slug}` | Atom | A single concept/fact |
| PS | `ps.{namespace}.{slug}` | Content Unit | THE curriculum content entity (composes Kus) |
| LP | `lp.{namespace}.{slug}` | Path | An ordered sequence of path steps |

**Dot authoring (ratified 2026-08-14):** content-vault files author UIDs in dot form directly (`ku.{ns}.{slug}`) — authored = stored, verbatim; a personal-vault file authors no `uid:` (ADR-070 Decision 11). The colon spelling is retired and its input alias DELETED (the former `normalize_uid` shim) — a colon-spelled entity uid fails validation loudly.

**UID grammar (ratified 2026-08-14, amended 2026-10-18):** every node uid is `[a-z0-9._-]` — authored `{prefix}.{slug}` or `{prefix}.{ns}.{slug}` (middle segment = human-readable grouping hint, machine-opaque), generated `{prefix}_{16 hex}` (random: `UIDGenerator.generate_random_uid`; derived from the parts that identify the node: `uid_grammar.hashed_uid`); `-` joins words; `:` is in no node uid (the `edge:` tracker sentinel is a tracker key, not a uid); family lives ONLY in edges (`ORGANIZES` etc.), never in UID strings. One module, `core/utils/uid_grammar.py`, used by ingestion's `validate_uid_format` (every type, UserEntry included) and `UIDGenerator`; shapes still minted outside it are named in `UID_EXEMPTIONS` (invoices only — a user uid is generated too, the username only its `title`), and a live one fails the census all the same; `./dev uid-census` reads the live graph against it and exits 1 on any uid outside the grammar or held by two nodes; the graph's `uid_grammar_2026_10` `:MigrationRecord` is written only when it passes (`scripts/migrations/uid_grammar_2026_10.py`), and the graph-health poller reads the same breaches every 5 min (`skuel_uids_*` gauges, production ERROR log); after each integration test the same read fails the test on a uid it wrote outside the grammar (`tests/integration/_graph_census.py`, which also fails it on a node no read can read — a value its type refuses, a required property absent — marker `stores_unreadable_value`, and on a stored key that is neither a field nor registered node state — marker `stores_undeclared_key`; user seeds are `seed_user_uid(name)`, `tests/helpers/seed_uids.py`), and `tests/unit/test_integration_seed_uids.py` reads every uid literal in `tests/integration` statically, catching what that read cannot see (a uid only it can see is marked `outside_uid_grammar(…, static_only=True)`). **See:** `/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md § Separator Grammar`, `/docs/decisions/ADR-013-ku-uid-flat-identity.md § Amendment (2026-10-18)`.

**Two Paths to Knowledge:** PS Path (structured, linear) and ORGANIZES Path (unstructured, graph, learner-directed). MOC is emergent identity — any Entity with ORGANIZES relationships. Authoring surface: `moc: true` frontmatter on any ingestible file → body links become `ORGANIZES {order}` edges (dangling links: silent in personal vaults, warned in content vault). **See:** `/docs/patterns/UNIFIED_INGESTION_GUIDE.md` § MOC files.

**Ku UID is flat & opaque** — hierarchy lives in `(parent)-[:ORGANIZES {order}]->(child)` edges (multiple parents allowed), not in the UID. One form, authored `ku.{ns}.{slug}` in the content vault; the generated `ku_{slug}_{random}` form is retired (ADR-013 amendment 2026-10-16) and a `@ku(ku_…)` reference links nothing and is reported. **Never sniff type from the prefix** — the rule governs every type: determine entity kind by label/`entity_type`/edge.

**See:** `/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md`, `/docs/decisions/ADR-013-ku-uid-flat-identity.md`

### Content Origin Tiers

| Tier | ContentOrigin | EntityTypes | Description |
|------|--------------|---------|-------------|
| A | `CURATED` | Resource, FormTemplate (2) | Admin-curated content |
| B | `CURRICULUM` | Ku, PathStep, LearningPath, Exercise + the 6 Activity Templates (10) | Curriculum structure |
| C | `USER_CREATED` | the 6 Activities, UserEntry, LifePath, FormSubmission, Interaction, RevisedExercise (11) | User-generated |
| D | `REPORT` | ActivityReport, EntryReport (2) | Analysis/reports |

`ContentScope` controls access, `ContentOrigin` classifies purpose. Derived from `EntityType`.
**`RevisedExercise` is tier C, not B** — it is teacher-authored and `user_uid`-bearing, so its
origin is user-created even though its function is curricular. The rows above enumerate all 25
types (2+10+11+2) so they check themselves; `EntityType.<T>.content_origin()` is the authority.

### Content Sharing

**Core Principle:** "The share links are the one record of who sees what"

**Visibility (ADR-088 §4):** `Visibility` is `{PRIVATE, PUBLIC}` — published or not. Who else may open an entity is recorded only by its links (`SHARES_WITH`, `SHARED_WITH_GROUP`); no read consults the property, and PUBLIC (portfolio, TEACHER-gated at every door) has no reader yet. A spawned PS-engagement instance is PRIVATE whatever its template says.

**Two verbs (ADR-088):** **Submit** = a feedback request — `SUBMITTED_TO_GROUP`, read only by the group's owning teachers, or `SUBMITTED_TO_TEACHER` to the exercise's teacher — the one its vault file names (`(Exercise)-[:REVIEWED_BY]->(User)`, ADR-091 S3) — read only by that teacher (both through `asks_teacher`, the review queue and every teacher-side reader; a direct request opens the exchange, never the student page), written only on `pipeline=TEACHER_REVIEW`; **Share** = manual sharing (`SHARES_WITH`) and group sharing (`SHARED_WITH_GROUP`, every member and owner). The two readers are never crossed. Every FormSubmission group target is a feedback request.

**Service:** `from core.services.sharing import UnifiedSharingService` — entity-agnostic; live: `share()`, `share_with_group()`, `submit_to_group()` (returns `created`), `unshare()` / `unshare_from_group()`, `get_shared_with_me()`, `get_shared_by_me()` (*Your wall* — the owner's access list), the per-group reads. On a UserEntry, Share / Stop sharing are `POST /api/user-entries/{uid}/share` / `/unshare` (`EntrySharingService`, the same checks and writers as audience-at-submit). There is no access check: a link grants what its reader reads, and an EntryReport is an owner read (`EntryReportService.get_for_user`, ADR-088 §3). Only `set_visibility()` has no door — PLANNED, waiting on the PUBLIC reader: `/docs/roadmap/sharing-http-door.md`.

**Teacher Review:** `TeacherReviewService` — `get_review_queue()`, `submit_report()`, `request_revision()`, `approve_report()`

**Graph:** `(user)-[:SHARES_WITH {shared_at, role, share_version}]->(entity)`, `(entity)-[:SHARED_WITH_GROUP {shared_at, share_version}]->(group)`, `(entry)-[:SUBMITTED_TO_GROUP {submitted_at}]->(group)`, `(entry)-[:SUBMITTED_TO_TEACHER {submitted_at}]->(teacher:User)`

**See:** `/docs/patterns/SHARING_PATTERNS.md`, `/docs/decisions/ADR-088-submit-and-share.md`, `/docs/decisions/ADR-038-content-sharing-model.md`, `/docs/decisions/ADR-040-teacher-exercise-workflow.md`

### Naming Conventions

- **Files:** Names must reflect function. Rename randomly-generated plan file names immediately.
- **Parameters:** Underscore prefix (`_filters`, `_ctx`) marks a placeholder for future implementation.
- **Entities / edges / variants:** EntityType = noun, Relationship = verb, Variant = enum field. **See:** `/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md § Naming Convention`.
- **Emission rule:** aliases (`ps`, `lp`) are input-only — `from_string()` resolves them at the boundary; every machine channel (payloads, stamps, option values) speaks canonical enum values. Route segments (`/explore/ps/`) are naming, not entity_type values. **See:** `/docs/architecture/ENUM_ARCHITECTURE.md § Canonical Values vs Aliases`.

## Type System & Enums

### Type System

**Core Principle:** "Pydantic at the edges, pure Python at the core; a type error from MyPy reveals a real design problem"

**One model, one reader (ADR-092, supersedes ADR-035):** Pydantic validates a request at the edge; a frozen dataclass is a stored thing's one model (`User`, `Group` and `Askesis` too, outside `Entity`); the Neo4j mapper (`adapters/persistence/neo4j/neo4j_mapper.py`) is the one reader and writer between a model and a node, so `core/` never receives a node's property map. A create builds the model from the request; an update is a patch, the request's `*UpdateIntent` (ADR-066) or, where it has none, `RawChanges`. Add no DTO: `InvoiceDTO` is the one left (D7).

**Domain-First Model Hierarchy:**
```
Entity (11 fields: uid, entity_type, title, description, status, tags, ...; a node's vector is node state, no model holds it; a body, a summary, a word count, who wrote a thing and what it was made from are fields of the types that hold one)
+-- UserOwnedEntity(Entity) — Task, Goal, Habit, Event, Choice, Principle, LifePath, ActivityReport, UserEntry, EntryReport
+-- Ku(Entity) — atomic knowledge unit (nous, aliases, sel_category, complexity; former namespace/ku_category/source fully removed 2026-07-06)
+-- Curriculum(Entity) +12 fields → PathStep (+ the substance counters), LearningPath, Exercise
+-- Resource(Entity) +8 fields (Curated content)
```
**Model invariants (`tests/unit/models/test_model_clarity_invariants.py`):** All 28 `Entity` classes declare `@dataclass(frozen=True, kw_only=True)`. Each of the 25 concrete leaves declares `entity_type=EntityType.<TYPE>` once in its class header (`Entity.__init_subclass__` derives the default field, populates `ENTITY_TYPE_CLASS_MAP`, and drives `EntityType` ownership — `core/models/entity_type_declaration.py`). A leaf refuses any other type at construction (`ValueError` from `Entity.__post_init__`), and nothing assigns `entity_type` afterwards (`tests/unit/models/test_entity_type_integrity.py`). `Entity.visibility` defaults to `Visibility.PUBLIC` and `UserOwnedEntity.visibility` overrides it to `Visibility.PRIVATE`. `created_at` and `updated_at` are stamped when a model is constructed for a create and required on a read: a stored node without one is refused (`STAMPED_AT_CREATE_META`), so a raw-Cypher seed names both. Non-stored model fields declare `FieldStorage` metadata (`core/models/field_storage.py`), enforced per class by `Neo4jGenericMapper`.

**Key enums:** `EntityType` (25 values), `EntityStatus` (14 values) — `entity_enums.py`. **Neo4j Multi-Label:** `:Entity` (universal) + domain label (`:Task`, `:Goal`, etc.). Backend uses `base_label=NeoLabel.ENTITY`.

**Enum-Enforced Boundaries:** `UserRole`, `ExerciseScope`, `SubmissionModality`, `EntityStatus`, `FeedbackCategory`, `MasteryImpact`, `Pipeline`, `ReportSource`, `Visibility`, `EnrichmentMode` — zero raw string comparisons.

**Search Protocol Generics:** All 6 `DomainSearchOperations` extensions parameterized with domain model type (`Goal`, `Event`, etc.), not `Entity`.

**Type aliases** (`core/models/type_hints.py`): `Neo4jProperties`, `FilterParams`, `RelationshipMetadata`. **Protocol return TypedDicts** (`core/ports/query_types.py`): all domain stats, system health, intelligence outputs. **Every route handler declares its narrowest return** — `FT`, `HtmlDocument`, `FtResponse`, a `Response` class, `Result[T]` under `boundary_handler`, or a union of them FT first — each name a runtime import (FastHTML evaluates it at registration); none, `Any` or `Result[Any]` fails `tests/unit/adapters/test_route_handler_returns.py`.

**FastHTML boundary** (no `py.typed`): `RouteDecorator`/`FastHTMLApp`/`Request` protocols for signatures; `FT` is a real type through the local stubs in `typings/` (mypy `mypy_path`, Pyright `stubPath`; held to the installed FastHTML by `tests/unit/test_fasthtml_stubs.py`) — every tag returns `FT` (and `FtResponse` is typed), so an annotation names `FT`, never a tag (`-> Div` is a mypy error), and a full page is `HtmlDocument` (`Html()`'s doctype + `html` pair); `Result[FT]` for fragment returns; `*c: Any, **kwargs: Any` inside FT factories = `# boundary: fasthtml-elements`; ASGI plumbing takes Starlette's own types (`Scope`/`Receive`/`Send`, `ASGIApp`) — no tag.

**`Any` policy:** A = eliminate, B = use specific type (e.g. `Neo4jProperties`), C = permanent boundary (`# boundary:` comment). The rule: "`Any` must mean *genuinely heterogeneous*."

**See:** `docs/architecture/TYPE_SAFETY_DESIGN_PHILOSOPHY.md`, `docs/patterns/TYPE_SAFETY_OVERVIEW.md`, `docs/patterns/ANY_USAGE_POLICY.md`, `/docs/architecture/MODEL_ARCHITECTURE.md`, `/docs/decisions/ADR-092-one-model-one-reader.md`, `/docs/roadmap/done/dto-tier-retirement.md` (the arc's record), `/docs/patterns/MYPY_TYPE_SAFETY_PATTERNS.md`

### Dynamic Enum Pattern

**Core Principle:** "Enums define behavior, services consume it"

Presentation logic lives inside enum methods (e.g. `Priority.get_color()`, `EntityStatus.is_terminal()`, `ContextHealthScore.get_numeric()`). Magic numbers live in `/core/constants.py`. Consolidated enums in `/core/models/enums/` — one file per domain; core discriminators in `entity_enums.py`.

**See:** `/docs/architecture/ENUM_ARCHITECTURE.md`, `/docs/architecture/PRIORITY_CONFIDENCE_ARCHITECTURE.md`

### Activity DSL & Domain Enums

`EntityType` (25 values) covers multi-label `:Entity` Neo4j nodes; `NonEntityDomain` (FINANCE, GROUP, CALENDAR, LEARNING) covers the 4 non-Entity domains. Both expose `from_string()` with alias support (e.g. `"knowledge"` → `EntityType.KU`) — aliases are input-only (see [Naming Conventions](#naming-conventions) § Emission rule).

**See:** `/docs/dsl/DSL_SPECIFICATION.md`, `/docs/dsl/DSL_USAGE_GUIDE.md`

## Services, Backends & Events

### Protocol-Based Architecture

**Core Principle:** "Right type at the right boundary — concrete for facades, protocol for thin services"

**Protocol Location:** `core/ports/`. Two layers with distinct suffixes:
- **`*BackendOperations`** — type `self.backend` inside services
- **`*Operations`** — route-facing API that thin services expose

The table below is about **how a route refers to the service** — not about what the service types `self.backend` against:

| Tier | Services | Type a route uses | Why |
|------|----------|-----------|-----|
| **Facade** | Tasks, Goals, Habits, Events, Choices, Principles, KU, PS, LP | Concrete class | Facade IS the contract (~50 delegation methods) |
| **Thin/ISP** | Groups, UserEntry, Sharing, etc. | ISP protocol | Routes use a narrow slice; protocol makes it explicit |

**A facade being concrete to its callers does not license a concrete `self.backend`.** Both tiers type `self.backend` against a `core/ports` protocol — and SKUEL023 now also rejects `Any` / no annotation there, which cost exactly as much type safety as a concrete adapter did. It enforces both **unconditionally** — the facade allowlist that once parked KU/PS/LP and then UserService/UserContextBuilder/InsightStore was emptied and deleted in July 2026. There is no exempt path in `core/`.

**Trap:** same root word at both layers — verify the layer before retyping `self.backend` against an `*Operations` protocol; if service-layer and backend-layer method names diverge, you need a `*BackendOperations` protocol. ⚠️ **The suffix is not the layer.** The curriculum trio `KuOperations` / `PsOperations` / `LpOperations` are BACKEND protocols despite the route-facing suffix — `PsOperations` and `LpOperations` extend `CurriculumOperations[T]` → `BackendOperations[T]`, `KuOperations` extends `BackendOperations["Ku"]` directly, and all three are satisfied by their `*Backend` adapter and by no service. Every domain backend is held to its protocol by a mypy pin at the foot of its cluster file and `tests/unit/adapters/test_backend_protocol_conformance.py`; `UniversalNeo4jBackend` has no `__getattr__`, so a declared member with no implementation fails both. Renaming the trio is an open question, ruled *state the layer, don't rename* (2026-08-20). ⚠️ **A handle that appears to hold a facade proves nothing — probe it.** An `Any`-typed deps container laundered five unsatisfiable annotations in `EntityExtractor` for months, and the "dual-layer `PsOperations`" doctrine built on one of them blocked a factory param for a month.

**See:** `/docs/patterns/protocol_architecture.md`, `/docs/patterns/BACKEND_OPERATIONS_ISP.md`

### Generic Programming Patterns

**Core Principle:** "One generic backend serves all 25 entity types"

Generic backend `UniversalNeo4jBackend[T]` (T constrained by `DomainModelProtocol`); generic service base `BaseService[Op, T]` (Op=protocol, T=domain model); generic type aliases in `core/models/type_hints.py` — `Validator[T]`, `EntityFilter[T]`, `Scorer[T]`.

**See:** `docs/patterns/TYPE_SAFETY_OVERVIEW.md`, `/docs/patterns/query_architecture.md`

### BaseService Architecture

**5 Mixins:** CRUD, Search, Relationships, TimeQuery, Context.

**6 Activity Domains:** Tasks, Goals, Habits, Events, Choices, Principles. All use facade pattern with explicit `async def` delegation methods. Factory: `create_common_sub_services()` (builds the common slots — `intelligence` only where the domain's config names a class — and passes through `knowledge_intelligence`, which every facade's constructor requires). Active sub-services: `.core`, `.search`, `.ai` (optional, FULL tier). **Shared:** `ActivityKnowledgeIntelligenceService` (`core/services/knowledge/`) — 4 delegation methods via `KnowledgeIntelligenceDelegationMixin`, inherited by all 6 facades (staged: no caller yet, `PLANNED_METHODS`).

**Harmony without over-generalization:** All 6 domains share the same 7 common sub-services (`core`, `search`, `relationships`, `intelligence`, `event_handler`, `learning`, `knowledge_intelligence`) — no domain opts out. Domain-specific sub-services (Habits `completions`, Events `habits`, Principles `alignment`) preserve uniqueness inside it.

**Decomposition rule:** line counts guide, coherence determines. >350 lines (intelligence) / >700 lines (facade) are advisory signals that trigger a merit check — extract only on 4+ coherent methods whose extraction genuinely improves the host; "over the threshold but coherent" is a valid, documented end state (see the doc's Deliberately Long registry). **Floor:** inline back when a mixin is <250 lines, single-consumer, and mostly delegates to one dependency — don't extract just to satisfy a line count. **See:** `/docs/patterns/SERVICE_DECOMPOSITION_RULE.md`

**Essential Docs:** `/docs/guides/BASESERVICE_QUICK_START.md`, `/docs/reference/SUB_SERVICE_CATALOG.md`, `/docs/reference/BASESERVICE_METHOD_INDEX.md`, `/docs/architecture/SERVICE_TOPOLOGY.md`

### 100% Dynamic Backend Pattern

**Core Principle:** "The plant grows on the lattice"

**4 layers:** `*Operations` protocol → `*Backend` subclass → `{Domain}Service` facade → sub-services.

Domain backends live in clustered files under `adapters/persistence/neo4j/backends/` (activity, curriculum, exercise, user_entry, sharing, forms, collab, misc) and standalone files for cross-cutting backends. Import from the cluster file directly.

**Rules:** Domain-specific Cypher belongs on the domain backend; cross-domain aggregation stays in services; services call `self.backend.method_name()` (never inline `execute_query()`). `cascade=True` for Activity Domains.

**Whole-set reads:** `find_by`, `find_by_date_range`, `get_user_entities`, `list_by_user` and `list` return a page of 100 unless the caller writes a limit. A service that counts, averages or ranks a whole set reads it through `find_all_by` (`core/services/whole_set_read.py` — `QueryLimit.MAXIMUM` rows, a warning logged when a read fills the cap); `tests/unit/services/test_whole_set_read.py` holds the census of bare page reads and fails on a new one. A whole-set count is a grouped Cypher `count()`; `find_all_by` is for when the rows are needed.

**The mapper's writers store nothing a read would refuse:** `to_neo4j_node(entity, entity_class)` (a model) and `to_neo4j_patch(changes, entity_class)` (a patch) read each serialized field by the read's own rule, against the class the node is read as, and raise `UnstorableValueError` before any statement runs — a key naming no field of that class too (`UnknownFieldError`) (a backend write answers SYSTEM, naming the field); an enum is stored as its member's value; the vault door refuses the one file, against its field. Raw-Cypher SETs are outside it — feed them typed values; a property only a backend's Cypher writes and reads is **node state**, registered beside its class's fields as `NODE_STATE` (`core/models/node_state.py`), and the stored-value census names every stored key that is neither a field nor node state. **See:** `/docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md`

**`UniversalNeo4jBackend` is the hexagonal boundary** — Neo4j is a committed architectural choice (ADR-044), not a swappable adapter.

**See:** `/docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md` (full backend inventory + mixin layout)

### Infrastructure Helpers

**Location:** `/core/services/infrastructure/`

| Helper | Purpose |
|--------|---------|
| `PrerequisiteChecker` | `check_prerequisites()` → `PrerequisiteResult` (score, is_ready, missing_knowledge, blocking_reasons); `build_learning_requirements()` → `LearningRequirements`. **See:** `/docs/patterns/PREREQUISITE_CHECKER_PATTERN.md` |
| `LearningAlignmentBridge` | LP integration for any domain |
| `SemanticRelationshipLinker` | Semantic relationship ops |

### Async/Sync Design Pattern

**Rule:** async for I/O (database, service calls), sync for computation and data conversion. If you need `await` inside the function, make it `async def`. Otherwise use `def`.

### Event-Driven Architecture

**Core Principle:** "Events over dependencies"

**Event Naming:** `{domain}.{action}` (e.g., `task.completed`, `goal.achieved`). **Location:** `/core/events/`

**Auto-timestamp:** `BaseEvent.occurred_at` defaults to now as aware UTC (`now_utc`) via `kw_only` field — don't pass it for an event about something happening now. Pass it to carry a source occurrence forward when a handler publishes a *derived* event about the same moment (`PsPracticeService` → `KnowledgePracticed`), and for tests or event replay.

**Publish:** `await publish_event(self.event_bus, TaskCompleted(task_uid=uid, user_uid=user_uid), self.logger)` — import from `core.events` (there is no `core.events.utils`).

**Declaring an event:** `event_type: ClassVar[str] = "{domain}.{action}"` on the class — never a `@property`. It is a fact about the class, which is what lets `EVENT_REGISTRY` be **derived** by comprehension instead of hand-maintained; `BaseEvent.__init_subclass__` rejects a subclass that does not declare its own. A new event module must be imported in `core/events/__init__.py` — a comprehension cannot see what nobody imports, and `tests/unit/test_event_registry_derivation.py` fails if it is not. `list_event_types()` is the live catalog; there is no `ALL_EVENTS` (deleted 2026-08-17, zero consumers).

**See:** `/docs/patterns/event_driven_architecture.md`

## Data, Persistence & Search

### Neo4j Infrastructure

**Core Principle:** "One Path Forward - AuraDB Free is THE graph; local Docker Neo4j is an opt-in sandbox"

**Daily graph (cutover 2026-08-15):** **AuraDB Free** instance `d2d160c4` (US West, `neo4j+s://d2d160c4.databases.neo4j.io`), reached from the locally-run app. ⚠️ Aura usernames = the INSTANCE ID, not `neo4j` — `NEO4J_USERNAME` in `.env` is the live value, the Aura console the authority; wrong username presents as Unauthorized, and Free refuses all user-admin Cypher (see AURADB_MIGRATION_GUIDE § 6.1). >72h idle → paused → manual console resume (`connect_with_retry` covers waking only). **Local Docker `skuel-neo4j`** (`bolt://localhost:7687`, `infrastructure/docker-compose.yml`) = STOPPED opt-in sandbox. Plugin: APOC (meta only). APOC scoped to `apoc.meta.*` — domain services use pure Cypher (SKUEL001). Embeddings via OpenAI `text-embedding-3-small` @1024 dims (Python-side, no Neo4j plugin; provider chokepoint `create_embedding_client()` — ADR-068). Committed end-state: Qwen chat + BGE-M3 embeddings (ADR-083 — dims frozen at `EmbeddingGeometry.DIMENSION`; no new OpenAI-required assumptions outside the two provider factories).

**Which server answers where:** the live graph (AuraDB, which upgrades itself), the integration containers and the stopped sandbox (both start the compose pin), and the driver — one table, `/docs/decisions/ADR-067-dependency-upgrade-policy.md` § 3a; `./dev neo4j-identity` asks the configured graph which server it is (read-only).

**Production (parked):** public hosting at skuel.app stays parked. When unparked: one droplet running `skuel-app` + Caddy (auto-TLS) via `docker-compose.production.yml`, talking to the same AuraDB Free instance over `neo4j+s://` (boot refuses plaintext schemes in production). Deploy via `./dev deploy` (rsync + build + `/health/ready` gate). The former intermediate stage (App Platform + Neo4j droplet) was skipped — see `NEO4J_SETUP_MIGRATION_SUMMARY.md`.

**Code is environment-agnostic** — only `.env` configuration changes between local and production.

**The driver wrapper (`TimedDriver`, wired at compose — single chokepoint, no call-site edits) does three things.** (1) Per-query server-side timeout: every query through the shared driver carries a server-side per-tx ceiling (`NEO4J_TRANSACTION_TIMEOUT`, default 120s; `0`=unbounded). Bulk ingestion wraps to 600s; startup DDL stays untimed (`Neo4jSchemaManager(raw_driver)` carve-out). Override per op with `neo4j_query_timeout(s)` / `unbounded_neo4j_query_timeout()`. (2) An auto-commit statement the server ended with exactly `DeadlockDetected` committed nothing, so `TimedSession.run` sends it again (≤4 sends, jittered doubling pause, one log line each) and reads every result whole first; an explicit transaction is never sent again (ADR-087, amendment 2026-12-05). (3) Every session is opened on the database the server named at connect — no setting; `Neo4jConnection.connect` reads the name from its probe's summary, a caller's own `database` wins — which the driver's documentation recommends and which spares the first read after a quiet spell a new connection (`NEO4J_QUERY_TIMEOUT.md` § The database a session is opened on).

**Instants are aware UTC; the data-version guard (ADR-089):** a process runs in its host's zone (UTC in CI, the laptop's own locally) and that zone decides nothing: a stamp is `now_utc()`, a naive stored value reads as UTC (`as_utc`), "today" is `today_in(zone)` / `today_in_current_zone()` — ruff `DTZ` and SKUEL038 refuse a read of the process's clock everywhere but `tests/` and the one-shot `scripts/migrations/`. Outside the tests only `Neo4jConnection` constructs a driver, and its `connect()` (async) refuses a graph holding data unless each `:MigrationRecord` in `DATA_MIGRATIONS` — `utc_instants_2026_10`, `uid_grammar_2026_10` — is `applied` (an empty graph is stamped with both); a script that writes a record opens with `requires=` the ones before it. A clear-the-graph fixture or script keeps those nodes. The one construction site is held by `tests/unit/test_graph_driver_construction_sites.py`, the guard (`adapters/persistence/neo4j/data_version_guard.py`) by `tests/integration/test_graph_data_version_guard.py`. **See:** `/docs/decisions/ADR-089-instants-utc-days-in-a-zone.md`.

**Schema-change monitoring (opt-in, default OFF):** `SchemaChangeDetector` fingerprints the live schema, logs drift and keeps a migration history — that is its whole job: the cache-invalidating handler died with `query_builders/` (#1081) and the consumer-less handler seam was deleted 2026-08-29. On-demand via `Neo4jAdapter.check_schema_changes()`; or wire a background poll at startup with `NEO4J_SCHEMA_MONITORING=true` (+ `NEO4J_SCHEMA_MONITORING_INTERVAL`, default 900s, validated ≥1). Tier-independent (not `INTELLIGENCE_TIER`-gated) — off by default adds no always-on worker to CORE (the tier's guarantee is AI-scoped — the 5-min graph-health poller (`update_graph_health_metrics`, `scripts/dev/bootstrap.py`) is a CORE Analog worker; see `GRACEFUL_DEGRADATION_ARCHITECTURE.md`). **See:** neo4j-cypher-patterns skill § 7.

**Server tuning (memory, Cypher language — sandbox/self-host only; AuraDB manages its own):** all server config is `NEO4J_*` env vars on the `neo4j` service in the base compose `../infrastructure/docker-compose.yml` (repo root; the app `docker-compose.yml` extends it, overriding only deltas). The Java Vector API (SIMD) the vector indexes want is the server's own: it enables it from 2026.08.0, and compose sets no flag for it (boot and `scripts/create_vector_indexes.py` both sync `EmbeddingGeometry.INDEX_LABELS` — one constant, not two lists).

**AuraDB three-horizon strategy (ADR-080):** AuraDB Free is live (cutover 2026-08-15); Neo4j Graph Data Science (GDS/AuraDS) deliberately deferred (density-gated; a Digital-layer enhancer, not part of the $0 core — GDS = pre-built graph algorithms, don't hand-roll). **Horizon 0 (shipped):** telemetry retention — `./dev telemetry-retention [--days N] [--dry-run]`, one-shot batched prune of unbounded-growth system telemetry (AuthEvent/SearchEvent/Interaction/stale VIEWED; saved `:ConversationSession` discussions EXCLUDED) keeps the graph under the Free node cap; the sign-in history `/admin/analytics` reads survives the AuthEvent prune on the presence record, `(:User)-[:PRESENT_IN]->(:Month {key})` (written by `SessionBackend` at sign-in and on a session's first request of a UTC day, which counts the edge's `days` active); startup connect-retry — `connect_with_retry` chokepoint in `Neo4jConnection.connect` tolerates a paused/waking instance. `AURA-TEMPORARY:` marks self-host-only knobs — sandbox-only since the cutover, kept in compose for it. **Horizon 1:** author edge-first + the knowledge-health gauge (see Analytics below). Retention/connect-retry add no daemon to CORE (its guarantee is AI-scoped — "no AI background workers", not "no workers") (one-shot, not a loop).

**See:** `/docs/patterns/NEO4J_SERVER_TUNING.md`, `/docs/patterns/NEO4J_QUERY_TIMEOUT.md`, `/docs/decisions/ADR-064-neo4j-per-query-timeout.md`, `/docs/decisions/ADR-080-auradb-three-horizon-strategy.md`, `/docs/deployment/DO_MIGRATION_GUIDE.md`, `/docs/deployment/AURADB_MIGRATION_GUIDE.md`, `/docs/decisions/ADR-068-openai-embeddings-now-bge-later.md`

### Data Flow Architecture

```
Content to Storage:
Markdown → UnifiedIngestionService → KnowledgeUnit → GraphNode → Neo4j

Request Processing:
HTTP → FastHTML Route → Pydantic → Service → Domain → Repository → Neo4j
```

### Status-Guarded Writes (ADR-087)

**Core Principle:** "A status transition is decided BY the write, never before it"

Every status-bearing write in `core/services/` goes through `backend.update_with_status_guard(uid, updates, guard)` — one primitive on `_CrudMixin`, declared on `CrudOperations[T]`. The statement takes the node's write-lock BEFORE reading the prior status, applies the guard's prior-conditional patches, and **returns the prior**; services derive every verdict (`is_completion_transition` / `is_reopen_transition`) from that returned prior.

- **A patch derived from state around the node** (a goal's linked-task tally) uses `_recompute_with_status_guard`: the same statement, run after a read taken under the node's lock in one transaction. Never count first and guard-write after. **A patch derived from the node itself** (append to a list held on it, bump a counter) is `backend.rewrite_under_lock(uid, plan)`: the plan reads the locked entity and names only its own fields. Never read, append, then write the whole entity back.
- **A statement that writes more than the node reads the status under the same lock itself.** The teacher review writers (report, revision request, approval) set an entry's status while creating a report or revision: each composes `lock_entry` at its first write and reads the status from the entry matched again after it, never a `WHERE status IN …` on an unlocked match. The lock sits at the first write, not the top: held longer, it deadlocks more often with the student's share, unshare and delete of the entry (ADR-087, amendment 2026-12-04); the student's statement a deadlock ends is sent again (amendment 2026-12-05).
- **Build the guard, don't hand-write one:** `status_transition_guard(EntityType.X, changes, zone=current_zone())` in `core/services/completion_stamp.py` packages the legality check + stamp/clear conditions (a Task/Goal stamp is today in that zone). `validate_status_target()` is the legality half alone — for Principle, which has no completion field and is deliberately NOT on the guard (its gate is target-only, so no race exists).
- **A raw writer is not exempt.** A write that sets a status outside its domain chokepoint still goes through the primitive — either with `status_transition_guard` (so a completed entity's stamp is cleared, not stranded) or a `refuse_if_prior_in` terminal set. Blind `backend.update({"status": ...})` is the bug this ADR removes.
- ⚠ **Leaving `CrudOperationsMixin.update` takes `_validate_update` off the path** — call the domain hook explicitly, gated on the fields that hook actually reads. A rule with no caller fails silently and looks like it passed.
- ⚠ **A same-day re-date is invisible to a same-day test** (Task/Goal stamp today in the user's zone): backdate the stored stamp in the graph between the two writes.

**See:** `/docs/decisions/ADR-087-status-guarded-conditional-writes.md`

### Search & Query Architecture

**Core Principle:** "SearchRouter is THE single path for all external search access"

**One query builder + a Cypher function package:** `UnifiedQueryBuilder` (fluent facade over filter/limit/offset/order state — `query/unified_query_builder.py`; live callers reach it via `UniversalNeo4jBackend.query_builder`) and the `query/cypher/` package — **module-level `build_*` functions, not a class**. There is no `CypherGenerator` type: it was a design-notes proposal that was never built, and the name is not importable. Call the functions directly (`build_search_query(...)`, `build_semantic_context(...)`). The legacy `query_builders/` stack (`QueryBuilder` + optimizer/template-registry/validator/faceted/graph-context) was **deleted 2026-08-17** — constructed every boot, zero production invocations since 2026-05-12.

**Searchable Domains (SearchRouter):** 12 — Task, Goal, Habit, Event, Choice, Principle, Ku, PS, LP, Exercise, RevisedExercise, UserEntry. **Every owner-scoped domain (OWNER_ONLY, OWNER_OR_ADDRESSEE) REQUIRES `user_uid`** — `SearchRouter.search()` refuses unscoped (the clause emits no ownership predicate without a user, so an unscoped call would return every user's rows); only PUBLIC may be searched anonymously. UserEntry additionally is excluded from cross-domain sweeps and refused by name at `faceted_search`. Forms search via their own services (see SEARCH_ARCHITECTURE § Searchable Entity Types).

**Ownership scoping:** every strategy (text/tags/graph/faceted) is scoped by the domain's `SearchVisibility` declaration on DomainConfig — `OWNER_ONLY` (Activities, UserEntry), `OWNER_OR_ADDRESSEE` (RevisedExercise — the teacher who owns it or the student its `student_uid` names, ADR-085 §2), `PUBLIC` (PS/LP/KU/Exercise — curriculum, a draft unlisted by the publication gate). One Cypher composition point: `build_search_visibility_clause()`. **See:** SEARCH_ARCHITECTURE § Ownership Scoping.

**DomainConfig** is THE single source of truth for BaseService configuration: `model_class`, `search_fields`, `search_order_by`, `category_field`, `temporal_exclude_statuses`, `user_ownership_relationship`, `search_visibility`, `graph_enrichment_patterns`, etc.

**Factory functions:** `create_activity_domain_config()`, `create_curriculum_domain_config()`

**See:** `/docs/patterns/query_architecture.md`, `/docs/architecture/SEARCH_ARCHITECTURE.md`

### EntityTimestampMixin

Use for the Neo4j property-dict timestamp of a raw-dict update: `update_properties()` (aware UTC `updated_at`). Sole inheritor is `TranscriptionService` — grep `EntityTimestampMixin` to confirm before assuming wider adoption.

**See:** `/docs/patterns/entity_timestamp_mixin.md`

## Content Ingestion & Vault

### Unified Content Ingestion

**Core Principle:** "The hips of SKUEL — one of three foundational systems"

One-way pipeline: Markdown/YAML → Neo4j; most EntityTypes are file-ingestible.

- **Curriculum's one door (ADR-091):** the content-vault sync is the only writer of Ku, PathStep, LearningPath, Exercise and the six Activity Templates — the app authors none. An exercise file names its `teacher:`; a file's `publication_state` is the one publish switch. **See:** `/docs/decisions/ADR-091-one-door-for-curriculum.md`.
- **Human-initiated per event** (ADR-070 Decision 9 — no background watcher). Three doors: the personal-vault "Sync" button, the admin "Sync content vault" button (`POST /api/vault/sync/content`, the one directory-ingest path), and one-shot `./dev vault-sync` (`scripts/vault_bridge_sync.py`, in-process reconciler).
- **Deletions propagate** on incremental/smart runs (entity file deleted → entity deleted; Edge YAML deleted → relationship deleted; move/rename + mass-deletion guards — a renamed personal Activity file keeps its entity while its `title:` is unchanged, `(same title)`; a new file the sync could not store holds every deletion of a file gone from disk, and one at a tracked path that of the uid it names, or every one where it names none (a file walled where it is, consent withdrawn, or under a folder the `local_agent` wall does not open, is retracted as ever), one warning naming it, until it is stored or removed — ADR-070 amendments 2026-12-21, 2026-12-30). A target dropped from a registered frontmatter field loses its edge on the file's next ingest (both doors) — only edges the file itself authored are retracted, diffed from the `authored_edges` fingerprint on its tracker row. A 🆔 task line deleted from a *surviving* note retires its `EXTRACTED_FROM` edge on the file's re-ingest (extraction pre-pass; gone = 🆔 absent AND digest on no 🆔-less line — a stripped token is re-minted, not retired); **the task stays, stamped** (`retired_vault_id` — the one-sync grace): a 🆔 that reappears within one sync re-links, an OPEN task whose line stays gone is CANCELLED by the next sync's sweep, a terminal one is untouched (ADR-070 Decision 1, R4). **See:** `/docs/patterns/UNIFIED_INGESTION_GUIDE.md` § Line-level deletion.
- **Force re-ingest** (`force=True` engine flag / route `{"force": true}` / `./dev vault-sync --force`) re-processes unchanged files for re-chunk/migration campaigns but keeps the wall + deletion reconciliation (force ≠ full).
- **Preview** (`./dev vault-sync --preview [--vault content]`; personal: the "Preview sync" button / `POST /api/vault/preview`) is `VaultReconciler.preview` — the dry run of both halves (would-ingest / would-delete), nothing written. It applies the ingest gate's own no-type verdict (`is_non_entity_note`, the detector's predicate), so loose untyped notes are one `non_entity_notes` count, never phantom "new" files.
- **`UserEntryService.create_entry()` is the one convergence point** (ADR-054) — every door calls it **directly**, none through another. The two that get confused: the exercise **turn-in** (the Submit page `/submissions/submit` → `POST /api/user-entries/upload`, whose handler builds the request itself) never touches directory ingest; the **vault/YAML** door (`ingest_user_entry`, one caller — `UnifiedIngestionService.ingest_file()`) is on it. Other routes call `create_entry()` too — read `adapters/inbound/user_entry_api.py`, don't count from here. The vault is the source of truth for user data; `/submissions/sync` (Obsidian sync) is the primary personal-data path.

**Default Vault:** `/home/mike/0bsidian/0vault/` — configurable via `INGESTION_PATH` env var.

**Import:** `from core.services.ingestion import UnifiedIngestionService`

**API:** `POST /api/vault/sync` (personal), `POST /api/vault/sync/content` (admin), `POST /api/vault/preview` — the reconciler is the ONE ingestion system; there is no per-file or per-manifest HTTP door (ADR-070 Decision 9, amended 2026-09-22)

**See:** `/docs/patterns/UNIFIED_INGESTION_GUIDE.md` (legacy YAML rejection, explicit `type` field rule, UID prefix validation, UserEntry `pipeline`/`audience` fields), `/docs/architecture/CORE_SYSTEMS_ARCHITECTURE.md`

### Obsidian VaultBridge (ADR-070)

**Core Principle:** "Obsidian is the personal knowledge layer; SKUEL is the structured backbone"

Bidirectional sync between a user's personal Obsidian vault and SKUEL. Tasks written to Obsidian as `- [ ] task title 🆔 sk_<6>`; task checkbox state flows **both ways** — outbound, SKUEL writes `[x]` + `✅ date` on completion **and un-checks the line + strips the `✅ date` on a reopen** (byte-exact reverse, gated on a TRAILING `✅` token so it takes back only SKUEL's own write; ADR-070 RDQ-2 amended 2026-08-24); inbound, a vault-side check, uncheck or field edit (title, 📅, ⏳, priority, `#tags`) of a 🆔 line reaches the task on the note's ingest — the extraction identity branch reconciles the line **three-way against the base its edge holds** (`EXTRACTED_FROM.source_line`, the line as SKUEL last saw it; `core/services/dsl/line_reconciliation.py`), so a field the vault changed is applied and a field it left alone keeps SKUEL's value; the write goes through `update_task`, and the base advances only when it lands (and with SKUEL's own outbound writes, applied to the base as to the file) — a refused edit re-warns every sync until line and task agree (ADR-070 Decision 3). **Moves re-point:** a 🆔 line cut into another note keeps its task — the edge moves in one statement, base intact. **Deletion cancels:** a 🆔 gone for two consecutive syncs cancels an OPEN task and leaves a terminal one (the retiring write stamps the task for a one-sync grace; re-type the line before the next sync to keep it; a whole-note deletion — or a note moved into a walled folder — is the same after the same grace, which starts once no new file the sync could not store is in the vault); the end-of-sync sweep posts `CANCELLED` through the Tasks facade, clears the stamp only on ok, counts `VaultSyncStats.tasks_cancelled_by_deletion`, and **holds over any incomplete inbound pass** — a failed, unreadable or stale file, or a vault that read as empty or wiped (`inbound_pass_incomplete`). Both outbound writes are driven by the sync's **state predicate**, never by `TaskCompleted`/`TaskReopened` — a status transition is consumed by the write that produced it and has no retry. The `🆔 sk_<6>` suffix is the join key — never strip it.

- `VAULT_ROOT` — the PRIMARY personal vault (`/home/mike/0bsidian/skuel/`), distinct from `INGESTION_PATH` (content vault `0vault/`)
- **Per-user roots:** `VAULT_ROOT` is owner-bound (`SKUEL_PERSONAL_VAULT_OWNER`, defaults to the `SKUEL_DEFAULT_USER_UID` chain); any other user resolves to `{SKUEL_USER_VAULTS_ROOT}/{user_uid}/` or gets a clear not-found — no code path serves one user another user's vault (the journal `je_*` folders included: `JournalBatchService.folders_for`, none on `local_agent` — ADR-073 amendment 2026-12-12). A vault root belongs to one account: `VaultRegistry.resolve` serves no member directory that is a link and no root sharing a directory with another (`core/utils/vault_roots.py`; boot refuses `VAULT_ROOT` overlapping the family except exactly `{family}/{owner_uid}` — ADR-070 amendment 2026-12-12)
- `VaultBridgePort` / `FilesystemVaultAdapter` / `VaultReconciler` — hexagonal port/adapter/reconciler triple
- **A personal vault writes only its owner's graph** (ADR-070 Decision 11): it ingests the six Activity types, `life_path` and `user_entry` and refuses Edge, Group and curriculum files (ignored-with-reason); the content vault mirrors it, refusing every personal type with where the file belongs, and neither syncs `interaction` (recorded by the app); a uid-less personal file takes its own uid (derived from owner + path, kept through its tracker row); the node upsert never changes a node's owner (every vault); personal frontmatter targets pass the link-edge guard. Policy: `core/services/ingestion/vault_policy.py`
- First-run consent gate guards the FIRST sync end to end (read + write) — nothing is ingested before consent; vault-root containment guard prevents upload-entry contamination
- **Transport toggle:** `VAULT_TRANSPORT=filesystem|local_agent` (ADR-075, default filesystem) — `local_agent` reaches personal vaults through the user's connected `skuel-vault-agent` via a server-side staging mirror; content vault always stays filesystem

**See:** `/docs/decisions/ADR-070-bidirectional-vault-bridge.md` (Decisions 1–3: base, stamps, the three-way merge, the sweep), `/docs/roadmap/done/r4-vault-inbound-propagation.md` (the R4 record — constraints, rulings, residuals), `/docs/decisions/ADR-075-local-agent-vault-transport.md`

## Intelligence & User Context

### Unified User Architecture

**Core Principle:** "UserContext is THE single object for understanding a user's complete state"

One object, built by one concurrent round-trip — the MEGA-QUERY is one plan-cached statement per read family (`RICH_CONTEXT_STATEMENTS` in `user_context_queries.py`: tasks & goals, habits & events, habit adherence, principles & choices, principle support, principle choice outcomes, knowledge, curriculum, learner state, life-path knowledge), merged by `execute_mega_query` into one map, plus the statements beside it (`SUBMISSION_STATS_QUERY`, `ENTRY_KNOWLEDGE_APPLIED_QUERY`, `MASTERED_PATH_STEPS_QUERY`, current path steps, engagements, groups), all under one `asyncio.gather` — consumed by all intelligence services. Carries core identity from the `User` model (`user_uid`, `username`, `display_name`, `email`, `user_role`) — only fetch `User` directly when you need `user.preferences`. **A new read family is a new registry entry; a key on a row a statement already projects may join it while the plan-cache guard passes:** the server serves a statement from its plan cache only up to a size (past it, every execution re-plans at ~0.5–1 s) and the planner's cost is super-linear in size, so the cold build is set by the largest statement; `tests/integration/test_user_context_plan_cache.py` derives its parametrization from the registry and measures the edge rather than counting lines.

| Depth | Method | Use Case |
|-------|--------|----------|
| Standard | `build()` | API responses, ownership checks (the eight `RICH_ONLY_FIELDS` stay `None`) |
| Rich | `build_rich()` | Intelligence, daily planning — the hub methods accept only this depth |

**The hub methods:** `UserContextIntelligence` (`core/services/user/intelligence/`) binds one user's `RichUserContext` to the twelve domain services and answers nine cross-domain questions — the daily plan (5) is the flagship. Doors: the Insights cards (`GET /insights/hub/{question}` → 1, 4, 6, 7, 8, 9), the Ku page's "Where you can apply this" (3), `/api/context/next-action` (5); Askesis' eight wrappers are the staged second door, method 2 waits on the LP walk. **See:** `/docs/intelligence/USER_CONTEXT_INTELLIGENCE.md`, `/docs/roadmap/askesis-intelligence-doors.md`.

**ZPD Capstone:** `build_rich()` computes `context.zpd_assessment` (ZPDAssessment) as its final step — the pedagogical gravity well that synthesizes curriculum graph, behavioral signals, life path alignment, and compound evidence into recommended learning actions. FULL tier only. See: `core/services/zpd/zpd_service.py`.

**Canonical Location:** `/core/services/user/unified_user_context.py`

**See:** `/docs/architecture/UNIFIED_USER_ARCHITECTURE.md`

### Analytics Architecture

**Core Principle:** "Analytics aggregate, they don't create"

Analytics is a meta-service, not a domain. No Analytics nodes in Neo4j. READ-ONLY queries across all domains.

**Knowledge-health gauge (ADR-080 H1):** `KnowledgeHealthService` (`core/services/analytics/knowledge_health_service.py`) — a corpus-level `BaseAnalyticsService` (no AI, CORE-safe) over the knowledge subgraph (Ku/PathStep/LP/Exercise): degree distribution, orphan Kus, prerequisite-DAG depth/coverage, ORGANIZES/MOC coverage, a composite GDS-readiness score, authoring-guidance flags. Exposed via the `AnalyticsService` facade (`analyze_knowledge_subgraph_health`), admin `/admin/knowledge-health`, `./dev knowledge-health [--json]`, and 6 knowledge-scoped Prometheus gauges (fed by the existing 5-min graph-health poller). **A corpus/authoring gauge excludes user-generated data** (learner-state telemetry) and matches knowledge nodes by `entity_type`, not domain label. The report also carries an **embedding-coverage (retrievability) block** — per-label `embedding IS NULL` counts via `EmbeddingCoverageBackend`, deliberately corpus-wide incl. user-owned labels (retrievability ≠ authoring); remedy `./dev embed-backfill`. **See:** `/docs/tools/KNOWLEDGE_HEALTH.md`.

**See:** `/docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md`, `/docs/decisions/ADR-080-auradb-three-horizon-strategy.md`

### Intelligence Services Architecture

**Core Principle:** "Graph analytics separated from AI — app runs without LLM dependencies"

| Layer | Base Class | Dependencies |
|-------|------------|--------------|
| Analytics | `BaseAnalyticsService` | Graph + Python (NO AI) |
| AI | `BaseAIService` | LLM + Embeddings (optional) |

**Intelligence Tier Toggle (ADR-043):** `INTELLIGENCE_TIER=core` ($0, analytics only) vs `INTELLIGENCE_TIER=full` (default). All 6 Activity Domain + 2 Curriculum facades have `.ai` (optional, `None` when `INTELLIGENCE_TIER=core`).

**LLM/embedding SDK clients (ADR-063):** `openai`/`anthropic`/`huggingface_hub` clients live in `adapters/external/llm/` + `adapters/external/embeddings/`, behind `ChatCompletionPort` / `EmbeddingClientOperations`. `core/` is SDK-client-free (only `exception_types.py` imports SDK exception classes). Guarded by `tests/unit/test_llm_sdk_boundary.py` (fails closed on any new vendor import). Default model IDs live in `LLMDefaults` (`core/constants.py`) — reference `LLMDefaults` rather than duplicating raw vendor default strings across models, services, routes, or UI.

**No LLM-generated Cypher, and no GraphRAG framework in the product runtime.** SKUEL deliberately does not use `neo4j-graphrag` or `langchain-neo4j`'s `text2cypher` (both left the tree with the `langchain-*` removal, 2026-07-27). Intent is classified by embedding similarity — the LLM only generates the answer, and never writes a query. Retrieval is deterministic, reviewed, parameterized Cypher below `UniversalNeo4jBackend` (SKUEL001/SKUEL021 gate *where* Cypher may be authored; CYP003 gates parameterization). The decisive reason is multi-tenancy — generated Cypher has no enforced `user_uid` scoping, which is a data-leak *class*, not a tuning problem. The only shape we would consider for open-ended querying is **LLM tool-selection** (model picks a vetted tool + typed args; `user_uid` injected server-side) — a design sketch, not scheduled.

**See:** `/docs/intelligence/INTELLIGENCE_SERVICES_INDEX.md`, `/docs/decisions/ADR-043-intelligence-tier-toggle.md`, `/docs/decisions/ADR-063-llm-embeddings-sdk-ports.md`, `/docs/roadmap/askesis-tool-selection-queries.md` (why not text2cypher/GraphRAG + the tool-selection alternative)

### Embedding Text Extraction

**Location:** `/core/utils/embedding_text_builder.py` — `build_embedding_text(EntityType, dict) -> str`

**Supported:** the keys of `EMBEDDING_FIELD_MAPS` — the map IS the list; no prose count is authoritative. A map declares WHAT would be embedded, not that anything is: a type is embedded only through an event class in `EMBEDDING_EVENT_TYPES` (`core/events/embedding_publisher.py`). A map with no event class is *hollow* (nothing builds text for it) and must be registered in `PLANNED_EMBEDDING_MAPS` (`scripts/detect_bloat.py` derives the hollow set on every run; an unregistered one fails `--check`). PathStep + Ku ENTITY vectors = frontmatter fields only; body semantics = CHUNK embeddings (`chunks_body_content` ingestion configs — lesson bodies live on the :Content subtree, read back via `UniversalNeo4jBackend.get_content`).

**Write paths (ADR-074):** ingestion never embeds inline — all create/update paths + both ingest doors publish `*EmbeddingRequested` post-persist through `core/events/embedding_publisher.py` → background worker (FULL tier; ingestion's gate is `embeddings_enabled`, not the bus — it holds the real bus in BOTH tiers so its ADR-087 completion cascade stays Analog). One-shot script syncs (`./dev vault-sync`) subscribe the worker pre-sync and `drain()` post-sync — same event path, in-process. Backfill/staleness backstop: `scripts/generate_embeddings_batch.py [--stale|--audit]` (`--audit` = timestamp-free full-corpus hash sweep; default mode = `./dev embed-backfill`, fills embedding-NULL nodes only). Coverage gauge: per-label scan set + filters shared from `core/services/embeddings/retrievability.py`. Content-hash idempotency (ADR-074 §8): unchanged text never re-embeds — `embedding_text_hash` + `EmbeddingsService.verify_fresh_embeddings` skip BEFORE generation (worker + `--stale`); version outranks hash (a version bump always re-embeds). **See:** `/docs/decisions/ADR-074-post-persist-embedding-events.md`

## Web Layer: Auth, Routing, API & UI

### User Roles & Authentication

**Core Principle:** "Graph-native authentication - all auth data in Neo4j"

| Role | Level | Permissions |
|------|-------|-------------|
| REGISTERED | 0 | Free trial |
| MEMBER | 1 | Paid subscription |
| TEACHER | 2 | Member + reviews submitted work (the exercises that name them, the groups they own); authors no curriculum (ADR-091) |
| ADMIN | 3 | Teacher + user management |

Auth: `require_authenticated_user(request) -> UserUID` (from `adapters.inbound.auth`); role gates like `@require_admin(get_user_service)` take a named function, not a lambda (SKUEL012). A role-gated handler takes `request` first and declares the injected user as `current_user: Any = None` — `require_role` publishes the handler's signature without `current_user` (FastHTML never binds it from the request) and refuses any other spelling, or any other first parameter, at decoration.

**See:** `/docs/patterns/AUTH_PATTERNS.md`

### Ownership Verification

**Core Principle:** "Return 'not found' for entities the user doesn't own"

| Pattern | Domains | Create | Read | Ownership Check |
|---------|---------|--------|------|-----------------|
| **USER_OWNED** | Activities, UserEntry | User | Owner only | Yes (returns 404) |
| **SHARED** | KU, PS, LP, Exercise | Content-vault sync only | All users (a draft is unlisted) | No (public) |
| **ADMIN_ONLY** | Finance | Admin only | Admin only | No (admin-gated) |

**Owner, teacher, addressed to (ADR-091 S1):** three words, never mixed — `:OWNS` is a user's private content (curriculum has none); an exercise's teacher is its `REVIEWED_BY` edge; a revised exercise or report is addressed to the student whose submission it answers. **See:** `/docs/patterns/OWNERSHIP_VERIFICATION.md § Owner, teacher, addressed to`.

**Route helpers** (`from adapters.inbound.route_factories`):
- `verify_entity_ownership(service, uid, user_uid, domain)` — API routes. Returns error `Result` or `None`.
- `require_owned_entity(service, uid, user_uid, entity_name)` — UI routes. Returns `(entity, None)` or `(None, Response)`.

**Read enforcement (ADR-085):** two chokepoints only — `build_search_visibility_clause()` (search strategies under `search_visibility`; `get_visible_to_user` by-UID reads under the domain's `read_visibility`, default the search declaration — UserEntry opens for its share links' recipients, `OWNER_OR_AUDIENCE`, and searches owner-only, ADR-088 §5; a RevisedExercise opens and searches for its owner or its addressee, `OWNER_OR_ADDRESSEE`, ADR-085 §2) or route-mediated `verify_ownership`; bare `get()` is internal mechanics only (post-verification / system reads / PUBLIC domains); never add a third mechanism. The ownership edge is universal `:OWNS` with the `user_uid == :OWNS` owner invariant; Events attendance = staged `ATTENDS` design (ADR-086).

**See:** `/docs/patterns/OWNERSHIP_VERIFICATION.md`, `/docs/decisions/ADR-085-ownership-read-enforcement-contract.md`, `/docs/decisions/ADR-086-universal-owns-and-attends-attendance.md`

### Error Handling

**Core Principle:** "Use `Result[T]` internally, convert to HTTP at boundaries"

- Use `.is_error` (not `.is_err`) for failure checks
- Use `Result.fail(result)` to propagate errors across type boundaries (not `Result.fail(result.expect_error())`)
- Use `.expect_error()` only when you need to _read_ the error (logging, branching on category)
- Use `require_found(result, resource, uid)` for the fetch + not-found guard pattern in routes
- Use `Errors` factory for creating errors
- Seven error types: Validation, NotFound, Database, Integration, Business, System, Forbidden
- **Narrow exceptions:** Use specific types from `core/utils/exception_types.py` (`NEO4J_EXCEPTIONS`, `LLM_EXCEPTIONS`, `DATA_CONVERSION_EXCEPTIONS`, etc.) instead of bare `except Exception`. Annotate intentional broad catches with `# intentional-broad:`, `# safety-net:`, or `# skuel-lint: disable=SKUEL017` (SKUEL017). Convention: persistence layer uses `NEO4J_EXCEPTIONS`; API/UI boundaries use `# safety-net:` annotations. Multi-exception handlers follow Ruff's PEP 758 format (Python 3.14 and later: `except A, B:` when unbound, `except (A, B) as e:` when bound) without `# fmt: skip` overrides (`tests/unit/test_no_legacy_patterns.py`).
- **Inline suppression:** `# skuel-lint: disable=SKUELXXX -- <reason>` (line) or `# skuel-lint: disable-file=SKUELXXX -- <reason>` (file-level). Supported: exactly `SkuelLinter.SUPPRESSIBLE_RULES` in `scripts/lint_skuel.py` (enumerated in `linter_rules.md`). Every lint run audits suppressions; one that suppresses nothing is flagged as SKUEL026 — delete it.

**See:** `/docs/patterns/ERROR_HANDLING.md`

### API Input Validation

**Core Principle:** "Validate at boundaries, fail fast with clear errors"

- **Query Parameters (GET):** One rule for every number, flag, date and vocabulary word a route reads from the query string or a bound body field — missing or blank → the default; malformed or outside its domain bounds (`month=13`) → **400**; above its cap (a `limit`, a window, a depth) → the cap. Read through the `Result`-returning readers in `route_helpers.py` (`parse_int_param_strict`, `parse_float_param_strict`, `parse_bool_param_strict`, `parse_date_param_strict`, `parse_enum_param_strict` — blank is no choice, a word outside the enum a 400 — `parse_pagination_params`); an HTML route answers `refuse_malformed(error)`, a bare 400 (a form the learner types into is sent by htmx and answers the form again under its banner, at the refusal's status; no signed-in door answers a form's POST with a page — API_VALIDATION_PATTERNS § When to Use Each Pattern). No reader answers a default for a malformed value. Never a typed `bool` / `int` / `float` / `date` / enum handler parameter outside the path — FastHTML casts it before the handler (a 500 or a bare 404); a bound body field is `str` read by the same readers. Census: `tests/unit/adapters/test_request_input_census.py` (typed parameters, and a `try` that swaps an unreadable value for a default).
- **Request Bodies (POST):** Pydantic request models — `parse_body(request, Model)` at a door both API clients and HTMX forms reach (JSON or a form encoding by `Content-Type`, an empty body as `{}`, one validator; the CRUD factory's create/update, the admin account actions, the context integrations), `parse_json_body` / `parse_form_body` where only one caller kind exists. ⚠ Never `body: Model` in the signature: FastHTML coerces an auto-bound field by calling its annotation, before Pydantic — a `Literal` raises on any value sent, an enum / `int` / `bool` / `date` raises on a bad value — and a rejected model escapes before `@boundary_handler` runs; none of it reaches a 400, so use `parse_body`. htmx never JSON-encodes a body — an `hx_headers` Content-Type override does not change what it sends. A JSON body read by hand is `read_json_body(request)`, never `request.json()` — FastHTML merges the query string into that cache.
- **Request Model Location:** `core/models/{domain}/{domain}_request.py`
- **Error Codes:** both invalid query params and invalid JSON bodies → **400** (`ErrorCategory.VALIDATION`); 422 is `BUSINESS`, a rule violation, not a malformed input

**See:** `/docs/patterns/API_VALIDATION_PATTERNS.md`

### HTTP Status Codes

POST (Create) → 201, GET/PUT/DELETE → 200, POST (Action) → 200

### Route Factories

| Factory | Purpose |
|---------|---------|
| CRUDRouteFactory | Standard CRUD |
| CommonQueryRouteFactory | Query patterns |
| IntelligenceRouteFactory | Context + insights; analytics on user-owned domains only |
| create_activity_field_api_routes | Inline field updates incl. status (`POST /api/{domain}/{uid}/{field}`) |
| create_activity_hierarchy_api_routes / create_activity_link_api_routes | Activity hierarchy block; cross-domain link POSTs (owner verified at the route; the far end of every link admitted by the service that writes the edge) |
`CRUDRouteFactory` and `CommonQueryRouteFactory` take `scope=ContentScope.USER_OWNED` (default) or `ContentScope.SHARED` (public content — today only FormTemplate's CRUD, with `require_role=UserRole.ADMIN`; curriculum has no CRUD door, ADR-091); `CRUDRouteFactory`'s `role_gates_reads=False` allows role-gated mutations with open reads (Groups pattern). Scope and role are orthogonal — both ownership verification and role checks apply independently. The `create_activity_*` functions take neither: Activity-Domain-only, always authenticated, always ownership-verified.

**See:** `/docs/patterns/ROUTE_FACTORIES.md`

### Domain Route Configuration

**Core Principle:** "Configuration over code for route registration"

DomainRouteConfig eliminates route wiring boilerplate. All 6 Activity Domains use `create_activity_domain_route_config()` for config-driven CRUD / Query / Intelligence registration. Three wiring patterns exist — **A) DomainRouteConfig** (default), **B) Orchestrator** (explore/lateral/library), **C) Manual `@rt()`** (home, settings, submissions_hub). `ai_routes.py` uses its own `AIRouteSpec`.

**See:** `/docs/patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md` (full config fields, wiring decision guide, worked example)

### FastHTML Best Practices

- Query parameters for CRUD-factory reads (`/api/tasks/get?uid=...`); a path uid for a per-entity door, read or write (`GET /api/path-steps/{uid}/organizers`, `POST /api/tasks/{uid}/status`)
- POST for all mutations — enforced: a write registers `methods=["POST"]` (or its unsafe verb), so GET and HEAD answer 405 before any handler; `scripts/audit_route_security.py` (quality check 5) fails a `@csrf_protected` handler, an `/api/…/create|update|delete` path or a factory `rt(path)(handler)` write that names no `methods=` or a safe one
- Type hints for automatic parameter extraction
- **Critical:** Do NOT use `routes = []` / `routes.append()` with `@rt()`. The decorator registers immediately.

**See:** `/docs/patterns/FASTHTML_ROUTE_REGISTRATION.md`

### UI Component Pattern

**Core Principle:** "BasePage for consistency, AuthPage for unauthenticated flows"

| Layout | Use Case |
|--------|----------|
| `BasePage(STANDARD)` | Most pages (centered content, navbar) |
| `BasePage(CUSTOM)` | Full-width, page manages layout (SidebarPage) |
| `AuthPage()` | Unauthenticated pages (login, register, landing — no navbar/chrome) |

All three load CSS through `build_head()` (pre-compiled Tailwind + vendored JS). Never hand-assemble `<link>` tags or use `NotStr` for full HTML documents. Routes in `/adapters/inbound/*_routes.py`, UI in `/ui/`, static in `/static/`.

**Page Contexts:** route→UI TypedDicts live in `/ui/page_contexts.py` (e.g. `TodayPageContext`), typed with domain models (`list[Task]`, etc.). NOT in `core/ports/` — page contexts are UI concerns.

**See:**
- `/docs/ui/ROUTE_MAP.md` — per-page descriptions grouped by navigation section (Admin / Regular / Teaching / Study / Settings)
- `/docs/patterns/UI_COMPONENT_PATTERNS.md` — shared components (`PageHeader`, `CardGenerator`, `StatsGrid`, `ButtonLink`, badges, `AlpineModal`, etc.) + Key UI Files inventory
- `/docs/ui/COMPONENT_CATALOG.md` — component catalog

### Alpine.js Architecture

| Layer | Tool | Purpose |
|-------|------|---------|
| UI State | Alpine.js | Modals, toggles, filtering |
| Server Communication | HTMX | Form submissions, loading |
| Pure Presentation | FastHTML | HTML generation |

**Key Files:** `/static/js/skuel.js` (the **shared** Alpine.data() components — NOT the whole registry: page-local bundles under `static/js/` register their own, and `tests/unit/docs/test_alpine_docs_registry.py` derives the union from every registrar; never count them in prose), `/static/vendor/alpinejs/alpine.3.14.8.min.js`

⚠ **Upgrading Alpine/HTMX touches three things:** the version constant in `ui/theme.py`, the vendored file under `static/vendor/`, **and** the versioned filename in `static/service-worker.js`'s `PRECACHE_URLS` — plus a `CACHE_VERSION` bump. `install` calls `cache.addAll()`, which rejects wholesale on a single 404, so a missed precache entry breaks service-worker install for every PWA client. The first three are pinned to each other by `tests/unit/ui/test_vendored_asset_pins.py`; the `CACHE_VERSION` bump is still a discipline.

### PWA Mobile Strategy

**Core Principle:** "One format (HTML), installable everywhere — no app store dependency"

| Capability | Implementation |
|------------|---------------|
| Installability | Web app manifest (`/manifest.json`) |
| Offline support | Service worker (network-first HTML, cache-first static); its runtime cache follows the signed-in account — emptied at sign-out, at sign-in and when the sign-in page is shown, so a route that begins or ends a session is named in the worker |
| The page's own memory | `skuel.js` removes htmx's history snapshots at the same session doors, reloads a page the back/forward cache restores after one, and asks again for a page the browser builds from history for an entry last shown before one (so no typed form value is put back for the next account); Back inside a session is untouched |
| Offline indicator | `offlineIndicator` Alpine.js component + fixed bottom banner |
| Push notifications | Web Push API (future) |

**Key Files:** `static/manifest.json`, `static/service-worker.js`, `static/offline.html`, `ui/theme.py` (`pwa_headers()`)

**See:** `/docs/decisions/ADR-050-pwa-mobile-strategy.md`, `/docs/architecture/PWA_ARCHITECTURE.md § The runtime cache follows the account`, `§ The page's own memory follows the account`

### Lateral Relationships & Vis.js Graph Visualization

Available on all 9 domains (Tasks, Goals, Habits, Events, Choices, Principles, KU, PS, LP) — written only on the 6 Activity domains; a KU/PS/LP lateral is a content-vault edge, read-only in the app (ADR-091 S8).

**Three Components:** BlockingChainView (vertical flow), AlternativesComparisonGrid (side-by-side), RelationshipGraphView (Vis.js force-directed graph).

**Lateral relationship types:** the `RelationshipName` members in `_LATERAL_TYPES` (`core/models/relationship_names.py`; the `lateral` trait in the generated `GRAPH_CONTRACT.yaml`), inverses in `_LATERAL_INVERSES` — `PREREQUISITE_FOR` ↔ `REQUIRES_PREREQUISITE`; `DEPENDS_ON` is the separate Task scheduling edge, not a lateral type. The authoring UI exposes the subset its add-modal sub-forms POST to (`adapters/inbound/lateral_routes.py`).

**Usage:** `EntityRelationshipsSection(entity_uid=entity.uid, entity_type="tasks")` — add to any detail page.

**See:** `/docs/architecture/RELATIONSHIPS_ARCHITECTURE.md`, `/docs/patterns/LATERAL_RELATIONSHIPS_VISUALIZATION.md`

## Tooling, Quality & Process

### Code Quality & Formatting

**Formatting:** Ruff. `./dev format` to format, `./dev quality` for full checks (Ruff + MyPy + audit scripts).

**Dead-code detection (advisory):** `./dev bloat` — staged-but-unwired work belongs in `PLANNED_EVENTS`/`PLANNED_METHODS`/`PLANNED_TEMPLATES`/`PLANNED_EMBEDDING_MAPS` in `scripts/detect_bloat.py`, not the trash — each entry a `PlannedEntry(readiness, reason, since=…)` (`READY` = fully specified, no decision first; `DELAYED` = waits on a decision or an absent surface; `./dev bloat --ready` lists the READY slice) — but a **stale** registration is a WARNING and fails `--check`, as does a **dangling `blocked_by`** (an entry's optional pointer at the `deferred-work.md` heading holding its blocker — core text, never a restatement) and an **unregistered hollow embedding map** (a field map with no event class and no registration — the hollow set is derived, the registry annotates it). Stale means exactly one thing: the registered subject is GONE. *"Looks wired now"* never gates in any tier — every liveness engine here over-approximates by design, so a became-live signal is reported as masked, printed and never demanded. Scope = events/methods/templates/embedding field maps ONLY — a clean run is NOT evidence for fields, dataclasses, enum members, or config knobs (those are found by review; the field-map tier's phantom-field check is advisory forever). **See:** `/docs/tools/BLOAT_DETECTION.md`

**Docs-staleness check (automatic):** `scripts/post_commit_docs_check.py` (invoked by `../.agents/hooks.json` in Antigravity, `.claude/hooks/post-commit-docs.sh` in Claude Code, and `./dev docs-check [REV]` manually) fires after `git commit` and flags docs/skills that reference changed files for semantic staleness review. **See:** `/docs/tools/AUTOMATIC_DOCS_CHECK.md`

**SKUEL Linter Rules** — the rules most often hit, not the full registry (`RULE_DOCS` in `scripts/lint_skuel.py` is); full detail in `/docs/patterns/linter_rules.md`:

| Rule | Guards | Severity |
|------|--------|----------|
| SKUEL001 | No `apoc.*` above the boundary — `core/`, `adapters/inbound/`, `ui/`; below it, backends author pure Cypher — the runtime calls no APOC; whole-namespace match, `apoc.meta.*` included (docstring-aware; unsuppressable) | CRITICAL |
| SKUEL003 | `.is_error` not `.is_err` | ERROR |
| SKUEL007 | `Errors` factory (incl. `str(...)` wraps) — services + `adapters/inbound/`, `ui/` | WARNING |
| SKUEL011 | No `hasattr()` — Protocol/isinstance/getattr | ERROR |
| SKUEL012 | No lambda — named functions | ERROR |
| SKUEL013 | `RelationshipName` enum — services + `adapters/inbound/`, `ui/` | ERROR |
| SKUEL014 | `EntityType`/`NonEntityDomain` enum — services + `adapters/inbound/`, `ui/` | ERROR |
| SKUEL015 | No `print()` in production — runtime code logs through `logger.*()`; `print()` is for interactive CLIs | WARNING |
| SKUEL016 | No Poetry refs — SKUEL uses uv. Line-based, so comments and docstrings are in scope; naming the pattern in order to ban it is what `# skuel-lint: disable=SKUEL016` is for | WARNING |
| SKUEL017 | No bare `except Exception` — specific types from `exception_types.py` | ERROR |
| SKUEL019 | `get_credential()` not raw `os.getenv()` on credential names | ERROR |
| SKUEL020 | `request: Request` not `request: Any` in handlers (causes FastHTML 400) | ERROR |
| SKUEL021 | No raw Cypher above the boundary — `core/`, `adapters/inbound/`, `ui/`; all Cypher in `adapters/persistence/neo4j/` (docstring-aware). Composition root (`services_bootstrap/`) is deliberately out of scope — it may ping the driver it built | ERROR |
| SKUEL022 | No `adapters/` imports in `core/` — `core/` depends on a `core/ports` protocol and the adapter is injected (ADR-044); `TYPE_CHECKING`-only imports exempt | ERROR |
| SKUEL023 | `self.backend` in `core/` must name a `core/ports` protocol — not a concrete adapter class (direction), and not `Any`/unannotated (strength). Strength fires on classes that **assign** `self.backend` *and* on declaration-only class-body `backend: Any` (the mixin shape — dead declarations included, where the fix is deletion), *and* on a class that merely **inherits** `backend` from a `Base*[Any, ...]` or bare `Base*` parameterisation — annotating `__init__` does NOT fix that one, only parameterising the base does. Handles named anything other than `backend` stay uncovered **by ruling, not by omission** (Scope C, 2026-08-20 — measured: an AST trigger would fire on a constructor-inferred, already-checked handle) | ERROR |
| SKUEL024 | No `cls=` + `**kwargs` collision in FT helpers — fix: `cls=f"...{cls}".strip()` | ERROR |
| SKUEL025 | No deleted Activity `*UpdatePayload` — use `*UpdateIntent` or `*UpdateRequest.to_intent()` | ERROR |
| SKUEL026 | No suppression comments that suppress nothing (per-run audit) | WARNING |
| SKUEL027 | No runtime `adapters` imports in `ui/` — `ui/` renders what routes hand it, shared code moves inward; `TYPE_CHECKING`-only exempt (SKUEL022's ui/ sibling) | ERROR |
| SKUEL028 | `Result.fail(result)` to propagate — never `Result.fail(...expect_error())` | ERROR |
| SKUEL029 | No `async def` without `await` — async for I/O, sync for computation (suppress protocol/lifecycle-required async) | ERROR |
| SKUEL030 | Every label / edge / `entity_type` literal in `adapters/persistence/` Cypher must be a `NeoLabel` / `RelationshipName` / `EntityType` member — Neo4j matches zero rows on an unknown name instead of erroring (`.cypher` half is CYP011) | WARNING |
| SKUEL031 | No stale pip refs (`pip/pip3 install\|uninstall\|freeze`, `python -m pip`, incl. `uv pip install`) — uv is the one path (`uv add`/`uv sync`); SKUEL016's pip sibling — same line-based scope (docstrings included), suppress with `# skuel-lint: disable=SKUEL031` | WARNING |
| SKUEL032 | No runtime `ui` imports in `core/` — return a `core/ports/query_types` row, build the display type in `ui/` (ADR-058; SKUEL022's presentation-side twin) | ERROR |
| SKUEL033 | No docstring *opening* with a Cypher clause, or *hosting* a query (≥2 clause-leading lines), in `core/services`, `core/orchestrator`, `core/ports`, `core/models` — state intent + the guarantee, not the backend's query. Scope transcribed from SERVICE_DOCSTRING_STYLE.md's table (`core/utils/` excluded — its USAGE EXAMPLES are sanctioned) | WARNING |
| SKUEL034 | No substring test against a uid (`"tech" in knowledge_uid.lower()`) — entity kind comes from label / `entity_type` / edge, never UID spelling (ADR-013 never-sniff). A *collection* (`x in ku_uids`) is exempt, but that exemption does NOT survive serialization — `str(uids)` / `f"{uids}"` / `join(uids)` are flagged. `startswith` / `split` out of scope by ruling — the sanctioned sites are in CURRICULUM_GROUPING_PATTERNS § Separator Grammar | ERROR |
| SKUEL035 | `Request` in `adapters/inbound/` comes from `adapters.inbound.fasthtml_types` — never `fasthtml.common` / `fasthtml.core` / `starlette.requests` (the same class through one door; the re-export module itself is exempt) | ERROR |
| SKUEL036 | No `require_authenticated_user()` inside a `@require_admin` / `@require_teacher` / `@require_role` handler — the decorator authenticated and injected the caller: `UserUID(current_user.uid)` (AUTH_PATTERNS § Pattern 3; ungated handlers are Pattern 1 and untouched) | ERROR |
| SKUEL037 | `Errors.not_found` takes a resource NAME — not an f-string, a call, a built string, or a literal with "found" (nor "not found" in `identifier`); the diagnosis goes in `reason=` (`details` only), so every refusal branch answers a client identically — `core/`, `adapters/`, `ui/` | ERROR |

**MyPy:** `./dev quality` enforces **0 errors**. Key strictness:
- `arg-type` on all first-party trees (`core/`, `services_bootstrap/`, `adapters/`, `ui/`); `tests`/`scripts` exempt
- `assignment` enabled — catches trailing-comma tuple bugs and real type mismatches
- `disallow_untyped_defs` on `core.ports.*` and `core.utils.{result_simplified,error_boundary}` — not `core.services.*`
- Two backend cluster modules (`activity_backends`, `curriculum_backends`) suppress `misc` (an MRO conflict on `get_related_entities`; measured backlog 8)
- Every new `Any` needs `# boundary:` comment; narrow Neo4j property types with `int()`/`float()`/`str()` casts before arithmetic
- **Suppressions are audited** — `./dev health-mypy` (SKUEL026's mypy analogue) flags any `disable_error_code` entry measuring 0 errors, any module pattern earning 0 inside a multi-pattern block, and any override block mypy reports as `unused section(s)`. Verified per (block, code) pair and per pattern. ⚠ Probe a suppression by editing the config, never with `mypy --enable-error-code` — the CLI flag sits below per-module config sections in mypy's precedence and reads as a clean pass over a scope that disables the code. Weekly CI; deliberately NOT in `./dev health` (~80s). **See:** `/docs/tools/HEALTH_CHECKS.md § 5`, `docs/patterns/mypy_pragmatic_strategy.md § Probing Whether a Suppression Is Still Needed`

**See:** `/docs/patterns/linter_rules.md`, `docs/patterns/mypy_pragmatic_strategy.md`

### Dependency Versioning (Python + JS)

**Core Principle:** "The lock is the pin; a range names the major; a major arrives as its own PR"

- **What runs is `uv.lock`** (every package, exact, checksummed). A runtime line in `pyproject.toml` is a floor and a ceiling below the next major (`openai>=3.37.0,<4`); the floor is NOT raised when the lock moves, and the PR that takes a major lifts its ceiling. A line that departs from that says why beside it (a 0.x package capped at its middle number, no ceiling for date-numbered packages / `cryptography` / `weasyprint` / the two staged packages / the dev group). Add a runtime package with its ceiling (`uv add 'name>=X,<Y'`). `./dev deps` lists what is behind. Python: **3.15** is the line in use (`.python-version`, `requires-python = ">=3.15,<4.0"`); the patch release is the newest one everywhere and named nowhere — CI's `setup-python` steps set `check-latest: true`, a laptop moves with `uv self update` + `uv python upgrade 3.15`; a new line is one hand-written PR over every place ADR-067 § 2 lists.
- **Two intentional caps — lifting either is a migration:** `neo4j>=5.26.0,<6` (the driver moves inside its 5 line with the lock; driver version is *decoupled* from server version; the 6.x driver needs its own ADR, before Python 3.16 — ADR-044 + ADR-067 §3) and `deepgram-sdk<5.0.0` (5.x is a breaking rewrite; ends with a planned migration). A third ceiling waits for work: `huggingface-hub<2` moves with the first PR of the BGE embeddings cutover (ADR-083 Arc 3; the adapter is staged, ADR-067 § 3). **uv is named** at one exact release in every `setup-uv` step and both Dockerfiles (`tests/unit/test_uv_version_pin.py`; ADR-067 §2).
- **Neo4j server policy:** latest *published* monthly of the *calendar* line (`YYYY.MM`); pinned exactly in `../infrastructure/docker-compose.yml` (never a floating tag). Bump ~monthly (each monthly is hotfixed only until the next ships) — `./dev quality` fails once a newer monthly has waited past its grace (`scripts/neo4j_pin_check.py`, local only; `./dev deps` prints the same line); upgrades are forward/in-place, downgrades unsupported. 5.26 LTS is the no-treadmill alternative (ADR-067 §3a).
- ✅ **Renovate is LIVE** (Mend-hosted App, since 2026-08-05 — ADR-067 §5): PR-only, no auto-merge. In-range Python moves arrive as the weekly lock-maintenance PR; a major (and a new middle number of `python-fasthtml` / `httpx`, and the Python line) waits for a tick on the Dependency Dashboard issue (#947), then gets its own PR; `rebaseWhen: conflicted`, so a Renovate PR behind `main` needs its rebase box ticked before merge (ADR-067 §5a); run logs at the Mend portal, not the repo. **The monthly session (ADR-067 §4):** when the Neo4j pin check turns `./dev quality` red — merge the server bump, merge the lock PR if green, take at most one waiting major (a provider SDK major needs one real FULL-tier call first). **The waiting period (§5b):** `exclude-newer = "7 days"` in `pyproject.toml`, Renovate's `minimumReleaseAge` and `min-release-age=7` in `app/.npmrc` keep a release out of either lock for a week; a security fix goes through an `exclude-newer-package` line written in `pyproject.toml`, never the command-line flag (it turns `uv lock --check` red), or `min-release-age-exclude[]` lines in `.npmrc` (for the fix and what it requires: without them `npm update` moves a young fix back). CI's `py`/`js` path filters include the lockfiles (`uv.lock`, `package-lock.json`), so a Renovate PR runs the relevant `tests/unit/` + `tests/integration/` (Neo4j testcontainer) / vitest jobs.
- **CVE audits are ONE path (2026-08-07):** `scripts/audit_dependencies.sh` runs **osv-scanner over both lockfiles** (`uv.lock` + `package-lock.json`, **all severities**) — it is `./dev quality` check 8, `./dev audit-deps`, the **required** `dep_audit` CI job, and the daily `../.github/workflows/dependency-audit.yml`. Every finding is fixed or accepted in `app/osv-scanner.toml` with a `reason` + `ignoreUntil` expiry (ADR-067 §6e; pip-audit and direct `npm audit` invocations are retired — the binary pin + checksum live in `.github/actions/install-osv-scanner`). The script refuses to run under `UV_FROZEN`/`UV_LOCKED` (they silently gut its `uv lock --check` staleness gate).
- **JS/Node (ADR-067 §6):** on a JS advisory, `npm ls <pkg>` for the parent, then **check for a patched release inside the range already declared** before any bump or `overrides` (an `overrides` entry is a pin and outlives its advisory). **Node 24 (LTS Krypton)** since 2026-08-05 (migrated off EOL Node 20), on which jsdom `^31` and undici 8.x run. Node is pinned in **four places that must move together** — all `^24.15.0` (jsdom's floor on the 24 line, the same for jsdom 30 and 31): the two `setup-node` steps in `../.github/workflows/ci.yml` (`js_tests`, `css_freshness`), `engines.node` in `app/package.json`, and `app/.nvmrc` (`24`, the closest nvm can express). `app/.npmrc` sets `engine-strict=true` so `npm ci`/`npm install` **hard-fail** below the floor on any local path (not just nvm).
- Ruff and Black `target-version` are both `py315`. **TC002/TC003 are ignored permanently** (ruled 2026-08-28 — a TYPE_CHECKING move breaks any annotation evaluated at runtime, and FastHTML handler signatures are); **UP037 is live** (tree swept 2026-09-16 — a quoted annotation is now a lint error, and a `NameError` at bootstrap on a `TYPE_CHECKING`-only name is fixed with a runtime import, never by re-ignoring the rule). Rationale in ADR-067 § Deferred.

**See:** `/docs/decisions/ADR-067-dependency-upgrade-policy.md`

### PR Review Workflow

**Core Principle:** "Reviews are advisory and a flaky service can't deadlock a merge — but the gate is never cleared by a timer, only by a read verdict"

- **CI Gate** is the sole automatic *mechanical* gate, and no AI reviewer is a gate: **Codex** is the standard review (the laptop's script, every PR); **CodeRabbit** and **Kody** review only on request.
- **Codex** is ONE review per PR head, run from the laptop: `scripts/request_codex_review.sh <PR#>` — the Codex CLI under the account signed in at `CODEX_HOME` (default `~/.codex`), its top model at reasoning `high` (named once in the script), reviewing the PR's fetched head by number whatever the local checkout holds (a cloud session's PR the same way), detached, under a clean environment (absolute-only PATH, no user CLI config or rules), connected apps off and a read sandbox narrowed to the review's worktree (a private repository holding only what the head and base reach; no hook or user git config acts on the checkout). Run it AFTER the final push (the gate drops the label on synchronize and on a change of base). It **never labels without a verdict read from the CLI's session record**; it posts one comment per verdict (first line the marker `<!-- codex-cli-review head=… base=… merge-base=… … digest=… -->`; withheld when the repo's secret scan reports it) and labels only while the PR has the head, base and merge base it reviewed. Exit codes: 0 clean (posted + labeled) / 1 no verdict or a CLI refusal (read the output) / 2 findings (posted) / 3 still running. **On this laptop wait in bounded FOREGROUND calls** (`<PR#> 540`, under the 10-min tool cap) **and continue with `<PR#> 540 --resume`** — it waits on the same review and never starts one. **Never post `@codex review` or write the handle in a PR body or comment** (it requests nothing: the hosted reviewer is switched off for this repo since 2026-12-08, and an `@` handle notifies whoever holds it). The script prints the 5-hour and weekly usage windows.
- **CodeRabbit** (`.coderabbit.yaml`, repo root — the file is the whole configuration; automatic review off) and **Kody** review a PR when asked: a comment that is only `@coderabbitai full review` or `@kody start-review`, asked again after a later push. A CodeRabbit review takes about nine minutes and keeps one summary comment naming the head it covered; its green check means a review ended, not that it found nothing. Answer each finding of a review you asked for in the one **"Review consideration"** note, which names the reviewers that read the head. A CodeRabbit review still running thirty minutes after the PR took the head is not waited on; a summoned Kody's `CHANGES_REQUESTED` holds the merge.
- **When Codex has no verdict to give** (usage limit, out of credits — not an exit 1 that withheld or failed to post a verdict it did give: recover that one): after a refused sign-in, run again with `CODEX_HOME=<the signed-in home>` (`ls -d ~/.codex*`); if it has no room, ask CodeRabbit or Kody for a review of the final head — its read is the verdict — and report which reviewer read it. Stop for Mike only when NO reviewer has read the final head. Never `--admin`, never a hand-applied label.
- The required **`Codex Review Gate`** clears via the `codex-considered` label after a review of the head was considered (both names are historical: whichever reviewer read it) — a clean Codex verdict's comment carries the note and the script labels it; otherwise the consideration note (accept/reject + why) — *considered*, not necessarily agreed with. Apply it via `scripts/apply_codex_considered.sh <PR#> 600 <reviewed-head> <reviewed-base>` (the review script prints it filled in). It refuses any other head or base, and a head no reviewer has read (`scripts/review_evidence.sh`: a Codex verdict comment, CodeRabbit's summary covering the head with its check passed, or a summoned Kody's verdict). Never a bare `gh pr edit --add-label` (a gate run still queued from the last push race-strips a hand-applied label, #584; the script drains in-flight runs and confirms the gate goes green).
- **Merge policy (standing, 2026-07-25):** once CI Gate + Codex Review Gate are green AND a review of the final head (Codex's, or CodeRabbit's or Kody's when Codex gave none) was obtained and considered, merge autonomously — `./dev pre-merge <PR#>` checks all of it against the current head, then `gh pr merge <PR#> --squash --delete-branch` as a bare command (no pipes/compounds); no per-merge ask. Docs-only PRs: the gate auto-passes with no verdict and no label, so run the Codex review explicitly first and apply the label there too; `./dev pre-merge` fails until some reviewer has read the head and the label is set. Stacked PRs: rebase the child onto `main` BEFORE deleting the base branch — base deletion auto-closes stacked PRs unrecoverably (#806→#807). **See:** PR_WORKFLOW.md § Merge policy.
- **Stopping rule (standing, 2026-12-13, refined 2027-01-01):** once the PR's goal holds and is tested, after **Round 1** one bundled push is allowed for security issues, regressions, and genuine defects in the lines this PR changed; after **Round 2 (hard stop)** push **only** for a security issue, data loss, or a clear user-facing regression. Answer every finding on the merging head in the consideration note, file only deferred findings that clear the filing bar (user-reachable, data loss, security, or CI/dev reliability), and end the merge report with **Filed in to-do:** and **Deferred, not filed (PR comment only):** bullets. When a round is all wording or repeats, merge on the considered verdict. Report how significant the findings were, not how many. **See:** PR_WORKFLOW.md § When to stop.

- **A multi-PR arc** runs one PR per fresh context, from a tracked ledger in `docs/roadmap/` and a kickoff per PR: started by Mike each time, or by one orchestrator session that spawns a builder per row and holds every merge (his choice per arc). A find the PR does not fix is sorted by a fixed order and filed in the arc's one to-do file. **See:** `/docs/development/ARC_WORKFLOW.md`.

**See:** `/docs/development/PR_WORKFLOW.md`, `.github/workflows/README.md` (repo root), `AGENTS.md` (repo root)

### Observability & Monitoring

**Core Principle:** "Prometheus tracks system health, Neo4j tracks user behavior"

- **Prometheus UI**: http://localhost:9090
- **Grafana Dashboards**: http://localhost:3000
- **Metrics Endpoint**: http://localhost:8000/metrics

Metrics across 7 categories (HTTP, Database, Event Bus, Domains, Relationships, Queries, AI), 18 alerting rules, and 4 Grafana dashboards (System Health, Domain Activity, Graph Health, Event Bus). The stack is dev-only (`./dev up-monitoring`); production runs no Prometheus/Grafana — one surface (`/metrics`, PR #803), blocked publicly at Caddy, read on-droplet via `docker compose exec`. AuraDB cap guard in production is the in-app poller check (`check_aura_cap_headroom`, WARNING >80% / ERROR >95% of cap, thresholds in `AuraDBCaps` drift-pinned to the alert exprs); the uid grammar's is `check_uid_grammar` (ERROR while a uid is outside the grammar or held by two nodes); a stored node a read would refuse (a value its type refuses, a required property absent) is `check_stored_values`'s (ERROR while one is stored; `./dev stored-value-census` names each; the integration graph census fails the test that writes one); a stored key that is neither a field nor registered node state is `check_undeclared_keys`'s (WARNING while one is stored; the same CLI names each; the integration graph census fails the test that writes one). Emit-first: no metric definition without live emission in the same change.

**See:** `@prometheus-grafana` skill, `monitoring/README.md`

### Logging Patterns

| Context | Tool |
|---------|------|
| Production runtime | `logger.*()` |
| Interactive CLI | `print()` |

```python
from core.utils.logging import get_logger
logger = get_logger("skuel.services.tasks")
```

`main.py` calls `setup_logging()` once at startup: level from `config.application.log_level` (`LOG_LEVEL` env), renderer from `config.application.log_format` (JSON everywhere except the local/development splits, which use text). Output goes to stdout AND rotating files — `logs/skuel.log` (daily, 7 backups) + `logs/skuel_errors.log` (ERROR-only, 14 backups); `logs/` is cwd-relative (`/app/logs` in containers, repo root locally, gitignored). Request-scoped lines carry `request_id` automatically. Never call `setup_logging()` from scripts or tests.

**See:** `/docs/patterns/LOGGING_PATTERNS.md`

### Graph-Native Comment Standard

Use `# GRAPH-NATIVE:` prefix for comments about relationship data stored as Neo4j edges.

**See:** `/docs/patterns/GRAPH_NATIVE_PLACEHOLDERS.md`

### Docstring Philosophy

**Three layers:** docstrings describe implementation, patterns describe approach, architecture describes design.

- **Always write:** Public APIs, complex functions, service classes, protocols
- **Skip:** Obvious one-liners, simple private helpers
- **Cross-reference:** `See: /docs/patterns/PATTERN_NAME.md`
- **Present tense, no history:** a comment or docstring states what the code does now. What it used to do, which PR changed it and when belong to the commit message and the ADR or `done/` doc; a comment may point at the record, never retell it — `git log -S<name>` is the history mechanism.
- **Intent, not mechanism — in `core/services/`, `core/orchestrator/`, `core/ports/`, `core/models/`:** describe WHAT the operation means in domain language; reference the backend for HOW (`Backend: KuBackend.get_path_steps_using`). Cypher belongs in backend / `core/utils/` docstrings. SKUEL021 skips docstrings (correctly — prose can't execute), but **SKUEL033 enforces both a docstring that OPENS with a clause and one that HOSTS a query** across all four trees; naming a clause mid-sentence stays legal (a TypedDict documenting the `RETURN` alias its row mirrors is documenting the contract). The authority on scope is the linked doc's table, not this line. Note `MERGE` is an upsert — state the idempotency rather than flattening it to "Create".

**See:** `/docs/patterns/DOCSTRING_STANDARDS.md`, `/docs/patterns/SERVICE_DOCSTRING_STYLE.md`

### Skills & Documentation Cross-Reference

**Core Principle:** "The library's own documentation says how it is meant to be used; local docs and skills say how SKUEL uses it"

A change to how SKUEL uses a core technology starts from that technology's documentation (SKUEL Values). Work that follows an established SKUEL pattern starts from the local docs and skills. When the two disagree, the library's documentation decides how the technology is meant to be used: correct the local text, or record there why SKUEL differs.

See [CROSS_REFERENCE_INDEX.md](/docs/CROSS_REFERENCE_INDEX.md) for the complete skill-to-documentation mapping.

**Key skill categories:** Foundation (python, pydantic, ui-css, chartjs), Web Framework (fasthtml, domain-route-config, ui-browser), UX (accessibility-guide, skuel-ui, ui-error-handling), Database (neo4j-cypher-patterns), Infrastructure (docker, prometheus-grafana), Architecture (result-pattern, base-analytics-service, base-ai-service, prompt-templates, learning-loop, skuel-search-architecture, user-context-intelligence), Security (security), Testing (pytest), Meta (docs-skills-evolution).

### Documentation Architecture

**Single Source of Truth:** `/home/mike/skuel/app/docs/`
- `docs/decisions/` — Architecture Decision Records
- `docs/patterns/` — Implementation patterns
- `docs/architecture/` — System architecture
- `app/plans/` (**gitignored**, outside `docs/`) — the thinking surface: drafts, arc prompts, investigations, half-formed design. Zero ceremony; free to be wrong, free to delete. **Nothing tracked may cite it** — that prohibition IS the graduation trigger: the moment a docstring, test, CLAUDE.md, or a memory file needs to point at a document, it must be tracked, so it graduates. Same rule for `~/.claude/plans/` and the memory directory — both are outside the repo and invisible to CI, worktrees, and clones. Finished scratch moves to `app/plans/done/` — same gitignored tier, no ceremony. `plans/done/` and `docs/roadmap/done/` are **not** two archives of the same thing: the separator is citation, not doneness. A doc that graduates *moves* out of `plans/` entirely, so nothing is ever in both.
- `docs/roadmap/` — **live plans only** (open, deferred, staged — anything still waiting on a trigger); `docs/roadmap/done/` — completed/executed roadmap docs. A doc graduating out of `plans/` lands in whichever of the two matches its state; already-executed work goes **straight to `done/`**. **No third destination to weigh** — a settled, code-cited contract is a `done/` doc, not a `patterns/` doc. `done/` is a **citable archive, not a graveyard**: 20+ code sites cite `done/zpd-service-architecture.md`, `done/update-intents.md`, and `done/secrets-out-of-worktree.md` as design rationale. Move a doc to `done/` when nothing in it remains open, updating every inbound reference (several live in code comments, which the cross-reference validator does not check — `git grep` the basename). The live folder answers "what might still happen."
- `docs/INDEX.md` — Curated documentation index (hand-maintained, not a full listing — an absent entry does NOT mean an absent doc)
- **`docs/roadmap/deferred-work.md` is a MOC (ruled 2026-09-04):** one `##` per item — the heading is the anchor `blocked_by` pointers and `§` code citations resolve against, so its core text never changes without moving them — then one link to the item's **case file** (`docs/roadmap/<slug>.md`, same move-to-`done/` lifecycle) and one line. The body lives in the case file, with `trigger:` / `check:` / `status:` / `registered:` / `ruled:` as its frontmatter properties; the MOC never restates them (`deferred-work.base` renders them as a table in Obsidian; `grep -H -E '^(trigger|check|status):' docs/roadmap/*.md` elsewhere).
- **Link form (ruled 2026-09-04):** a docs→docs markdown link is written **relative to the citing file** (`../patterns/X.md`; a sibling is `X.md`) — the form Obsidian generates and the only one its rename propagation reaches (`docs/` opens as a vault). Everything else — a doc citing code, a skill or this file citing a doc — stays repo-root-absolute (`/docs/…`). `./dev docs-links` names strays; `--apply` rewrites the ones that resolve (dead targets stay with the sweep queue; generated indexes emit the form themselves). **See:** `/docs/tools/HEALTH_CHECKS.md`.

**CLAUDE.md Purpose:** Quick-reference with pointers to detailed docs. Sections should be 10-20 lines max with `**See:**` pointers. Prose and examples belong in the linked docs, not here.

**Content Vault:** `/home/mike/0bsidian/0vault/` — Obsidian vault for content authoring (Ku / PathStep / edge YAMLs, markdown). Default ingestion source; override with `INGESTION_PATH` env var. NOT technical documentation.

## Reference

### Quick Reference: Key Files

| Purpose | Location |
|---------|----------|
| Service composition | `/services_bootstrap/` (package: `compose.py` orchestration, `_container.py` Services dataclass) |
| Base service | `/core/services/base_service.py` |
| Base analytics | `/core/services/base_analytics_service.py` |
| Knowledge intelligence | `/core/services/knowledge/` |
| Knowledge-health gauge (ADR-080 H1) | `/core/services/analytics/knowledge_health_service.py` + backend in `/adapters/persistence/neo4j/backends/curriculum_backends.py`; `scripts/knowledge_health_report.py` (`./dev knowledge-health`) |
| Telemetry retention (ADR-080 H0) | `/adapters/persistence/neo4j/telemetry_retention_backend.py`; `scripts/telemetry_retention.py` (`./dev telemetry-retention`); startup connect-retry in `/adapters/persistence/neo4j/neo4j_connection.py` (`connect_with_retry`) |
| Domain enums | `/core/models/enums/` |
| Graph contract view | `/docs/reference/GRAPH_CONTRACT.yaml` — generated; after enum/registry changes run `uv run python scripts/generate_graph_contract.py` (drift-tested) |
| Protocols | `/core/ports/` |
| Generic backend | `/adapters/persistence/neo4j/universal_backend.py` |
| Event bus | `/adapters/infrastructure/event_bus.py` (protocols: `/core/ports/infrastructure_protocols.py`) |
| Exception types | `/core/utils/exception_types.py` |
| Error boundary | `/core/utils/error_boundary.py` |
| Result helpers | `/adapters/inbound/result_helpers.py` (`require_found`) |
| Route factories | `/adapters/inbound/route_factories/` |
| UserEntry services | `/core/services/user_entry/` (ADR-054 — unified stored user-authored content) |
| Journals services | `/core/services/journal/` (AI reflection workshop + zero-persistence `JournalBatchService`, ADR-073 / ADR-078 / ADR-081) |
| Page contexts | `/ui/page_contexts.py` |
| Deepgram config | `/config/deepgram.toml` |
| ADRs | `/docs/decisions/` |
| Patterns | `/docs/patterns/` |
| Architecture | `/docs/architecture/` |
| Troubleshooting | `/docs/TROUBLESHOOTING.md` |

### Troubleshooting

**Server Won't Start:** Port in use (`lsof -ti:8000 | xargs kill -9`), import errors (check `fasthtml.common`).

**Routes Return 404:** Check both API and UI routes registered in `bootstrap.py`. Distinguish 401 (auth) vs 404 (missing).

**Type Errors:** Never quote an annotation — UP037 is live and PEP 649 defers evaluation, so `Type | None` works for a `TYPE_CHECKING`-only name. A `NameError` from an `__annotate__` frame means something *read* the annotation: a `@rt()` handler needs a real import; a signature reader needs `annotation_format=Format.FORWARDREF`. **See:** `/docs/TROUBLESHOOTING.md § Forward References`.

**See:** `/docs/TROUBLESHOOTING.md`
