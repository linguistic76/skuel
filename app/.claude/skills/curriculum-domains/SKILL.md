---
name: curriculum-domains
description: >-
  Curriculum domain patterns for Ku, PathStep (PS), LearningPath (LP), Exercise,
  and emergent MOC organization. Use when working on shared World Layer content,
  content-vault-authored curriculum, curriculum composition edges, or adaptive
  learning path structure.
---

# Curriculum Domains Skill

> Use when building features for PathStep (PS), KU (atomic knowledge units), LP (Learning Paths), Exercise, or MOC (Maps of Content).

## When to Use This Skill

- Adding new features to any Curriculum Domain
- Understanding how Ku, PS, LP, Exercise differ from Activity Domains
- Implementing service methods for curriculum content
- Working with shared (non-user-owned) content
- Building learning path validation or adaptive sequencing
- Working with Ku organization (non-linear navigation, MOC-style)

## The 4 Curriculum Entity Types

> **PathStep IS knowledge. Exercise is APPLIED knowledge.** These four types form a
> hierarchy — not a flat peer group.

| Domain | UID Format | Topology | Role | Service |
|--------|-----------|----------|------|---------|
| **Ku** | `ku.{ns}.{slug}` (one form; the generated `ku_…` form is retired) | Atom | Atomic knowledge unit (concept, state, principle, practice) | `KuService` |
| **PS (PathStep)** | `ps.{namespace}.{slug}` authored | Unit | THE curriculum content entity — composed knowledge built on Kus | `PsService` |
| **LP (LearningPath)** | `lp.{namespace}.{slug}` authored | Path | Organisational structure — sequences PathSteps | `LpService` |
| **Exercise** | `ex.{ns}.{slug}` authored (content vault only, ADR-091 S4) | Instruction | Applied knowledge — instruction template anchored below PathStep | `ExerciseService` |

Authored UIDs are stored verbatim in dot form, `{prefix}.{slug}` or `{prefix}.{ns}.{slug}` from `[a-z0-9._-]`; a uid outside the grammar — a colon-spelled one included — fails ingestion's uid check (`core/utils/uid_grammar.py`). A Ku has one spelling, `ku.{ns}.{slug}` (ADR-013 amendment 2026-10-16) — never infer an entity's kind from its UID string (ADR-013, SKUEL034); read the label, `entity_type` or an edge.

Exercise is **subordinate** to PathStep, not a peer structural pattern. `EntityType.EXERCISE.is_applied_knowledge()` → `True`; `EntityType.EXERCISE.is_curriculum_structure()` → `False`.

**Composition:** `(PathStep)-[:USES_KU]->(Ku)` — PathSteps compose atomic Kus into coherent learning content (authored as `uses_kus:` frontmatter).
`(PathStep)-[:HAS_EXERCISE]->(Exercise)` — PathSteps anchor applied-knowledge instruction templates.
`(PathStep)-[:TRAINS_KU]->(Ku)` — PathSteps declare Kus as learning objectives (`trains_ku_uids:`).

**Note on "lesson":** there is no `Lesson` entity — PathStep IS the curriculum content entity. The string `"lesson"` is accepted by the ingestion detector (`TYPE_MAPPING` in `detector.py`) but is NOT in `_ENTITY_TYPE_ALIASES` — `EntityType.from_string("lesson")` returns `None`. Use `"ps"` or `"path_step"` (`"path-step"` also parses; `"pathstep"` does not) for DSL parsing; `"lesson"` is ingestion-only.

## World Layer vs User Layer

Curriculum entities are **World Layer** nodes — they exist independently of any user:

| Layer | Nodes |
|-------|-------|
| **World (shared, stable)** | Ku, PathStep, LearningPath, Exercise, Resource |
| **User (contextual, dynamic)** | UserEntry, EntryReport, and all Activity Domains |

The interaction edge between layers is where SKUEL's power emerges:
```cypher
(:User)-[:OWNS]->(:UserEntry)-[:FULFILLS_EXERCISE {revision}]->(:Exercise)<-[:HAS_EXERCISE]-(:PathStep)
```

See: `docs/architecture/ONTOLOGY_ARCHITECTURE.md`

## Key Difference from Activity Domains

**Curriculum content is SHARED, not user-owned:**

```python
# Activity Domains — create_activity_domain_config sets
DomainConfig(user_ownership_relationship=RelationshipName.OWNS, ...)

# Curriculum Domains — create_curriculum_domain_config defaults it to None (shared content)
DomainConfig(user_ownership_relationship=None, ...)
```

This means:
- Ku, PathStep and LearningPath carry no per-user ownership check: a published one is readable by every user. A `draft` `publication_state` (on `Ku` and every `Curriculum` subtype) is withheld from learner-facing reads (`build_publication_clause`)
- They have no CRUD API. They enter only through content-vault ingestion (the admin "Sync content vault" door); a `@context(ku|ps|lp)` line in an entry creates nothing and says so in the run's `creation_errors`, and lateral edges between curriculum items are Edge YAML files (ADR-091 S8). The `/api/path-steps/*` routes only read: attaching a step to a path, its content, tags, semantic relationships and ORGANIZES edges are authored in the content vault (ADR-091 S8)
- Exercise follows the same rule: no CRUD API, authored only in the content vault (ADR-091 S4); `ExerciseService` declares `user_ownership_relationship=None`, so its audience is PUBLIC
- User progress is tracked via separate user → content edges (VIEWED, IN_PROGRESS, MASTERED, …)

## Architecture Overview

```
*Operations protocol        <- Backend contract (KuOperations, PsOperations, LpOperations)
        |
UniversalNeo4jBackend[T]     <- ONE instance per domain (no wrappers)
  + domain mixins            <- PsBackend (5 mixins), LpBackend (3 mixins), KuBackend (flat)
        |
        v
    {Domain}Service          <- Facade with explicit delegation methods
        |
        v
    Sub-services             <- core, search, intelligence, mastery, etc.
```

⚠ `KuOperations` / `PsOperations` / `LpOperations` are **backend** protocols despite the
route-facing suffix (`PsOperations` and `LpOperations` extend `CurriculumOperations[T]`,
`KuOperations` extends `BackendOperations["Ku"]` directly). Each is satisfied by its
`*Backend` adapter, not by the facade.

**Backend mixin decomposition:** `PsBackend` = `_OrganizesMixin`, `_LearningStateMixin`,
`_SemanticMixin`, `_KnowledgeContextMixin`, `_AdaptiveMixin`; `LpBackend` = `_LpStepMixin`,
`_LpProgressMixin`, `_LpIntelligenceMixin`; `KuBackend` is flat (atomic domain).

**Search service typing:** `PsSearchService` and `LpSearchService` are
`BaseService["PsOperations", PathStep]` / `BaseService["LpOperations", LearningPath]`, which gives
them the domain-specific backend methods.

## Service Sub-packages

| Domain | Sub-services | Location |
|--------|-------------|----------|
| **Ku** | `core`, `search`, `relationships`, `intelligence` | `core/services/ku/` |
| **PS** | `core`, `search`, `graph`, `semantic`, `practice`, `mastery`, `relationships`, `intelligence`, `adaptive`, `application_discovery`, `context_service`, `organization`, `progress`, `ai` | `core/services/ps/` |
| **LP** | `core`, `search`, `relationships`, `intelligence`, `progress`, `ai` | `core/services/lp/` |

`ai` is `None` when `INTELLIGENCE_TIER=core`; Ku has no `ai` slot. Read the slots off each facade's `__init__`.

## Model Locations

| Domain | Directory | Model |
|--------|-----------|-------|
| **Ku** | `core/models/ku/` | `ku.py` (extends Entity) |
| **PS** | `core/models/pathways/` | `path_step.py` (extends Curriculum) |
| **LP** | `core/models/pathways/` | `learning_path.py` (extends Curriculum) |
| **Exercise** | `core/models/exercises/` | `exercise.py` (extends Curriculum) |
| **Base** | `core/models/` | `curriculum.py` |

## Common Operations

### PathStep learning state
```python
# Record user view — user first, then the step (the Explore page does this on load)
await ps_service.mastery.record_view(user_uid, ps_uid)

# Mark in progress
await ps_service.mastery.mark_in_progress(user_uid, ps_uid)

# Get learning state for a user
state = await ps_service.mastery.get_learning_state(user_uid, ps_uid)
```

### Check path step readiness
```python
result = await ps_service.intelligence.is_ready(ps_uid, completed_step_uids)
```

### Validate learning path
```python
result = await lp_service.intelligence.validate_path_prerequisites(lp_uid)
```

### Organization (non-linear MOC navigation)
```python
# Behind the unauthenticated PathStep API: a PathStep subject (ps_core.get()) and
# shared-curriculum results only — a personal `moc: true` map is never read here.
# A PathStep's ORGANIZES edges are authored in the content vault (`organizes:`
# frontmatter or `moc: true` body links); the app writes none, and these read them.
await ps_service.get_organized_children(parent_ps_uid)
await ps_service.find_organizers(entity_uid)  # Multiple parents possible
```

### Ku domain classification (on the Ku, not a node)
A Ku's domain is an in-model property; there is no `:KnowledgeDomain` node.
Filter/facet on `nous` (L1 topic), `nous_subtopic`
(L2), and `sel_category` (SEL competency) — see `docs/patterns/NOUS_SUBTOPIC_FACET.md`.

## PS AI Sub-Service (FULL tier only)

The `.ai` sub-service is wired when `INTELLIGENCE_TIER=full`. Key methods:
- `suggest_step_applications(ps_uid)` — LLM categorized applications (tasks/habits/goals/real-world). Returns `StepApplicationsResult`.
- `suggest_learning_sequence(ps_uid, max_suggestions=5)` — prerequisite/next-step recommendations. Returns `StepLearningSequenceResult`.
- `search_by_semantic_query(query_text, limit, min_score)` — two-tier semantic/keyword search.
- `explain_step(ps_uid, target_level=...)` — 6 levels: beginner/intermediate/advanced/standard/brief/detailed.
- `suggest_practice_activities(ps_uid)` — JSON-based practice suggestions.

TypedDicts `StepApplicationsResult` and `StepLearningSequenceResult` are in `core/ports/query_types.py`.

## PathStep Reading & Learning State

PathSteps have no enrollment node or edge of their own: starting a step (`IN_PROGRESS`, which publishes `PathStepEnrolled`) is the enrollment. Learning state progresses:

```
NONE → VIEWED → IN_PROGRESS → MASTERED
```

| State | Trigger | Relationship |
|-------|---------|-------------|
| VIEWED | Automatic on page load (`ExploreOrchestrator`) | `(User)-[:VIEWED]->(PathStep)` |
| IN_PROGRESS | User clicks "Start" / progress `state=learning` — only once every published prerequisite in the step's chain is mastered (`PsPrerequisiteGate`), never on a mastered step, capped at 2 (`PsMasteryService.mark_in_progress`) | `(User)-[:IN_PROGRESS]->(PathStep)` |
| MASTERED | Derived — `PsMasteryService.handle_knowledge_mastered` writes it when the step's last Ku is mastered, through the Ku edge's writer `mark_mastered`; retires the step's IN_PROGRESS edge; then publishes `PathStepCompleted` | `(User)-[:MASTERED {mastered_at, mastery_score: 1.0, confidence, method: 'derived'}]->(PathStep)` |

Beside the progression: `MARKED_AS_READ` (progress `state=read`; Review again, `review=true`, takes it back) — both only on a step held `IN_PROGRESS`, so neither starts a step — and `BOOKMARKED` (`POST /explore/ps/{uid}/bookmark`). Engaging a step (`PsEngagementService.engage_pathstep`) asks the same prerequisite gate first (`/docs/roadmap/done/path-step-prerequisite-gate.md`).

Report approval masters **Kus**: `ReportMasteryService.propagate_mastery` marks the entry's linked `:Ku` uids `MASTERED {mastery_score}` (through `ps_service.mastery.mark_mastered`); `PsProgressService` then publishes `PathStepProgressUpdated` for the steps that use those Kus, and `PsMasteryService` masters any step whose every Ku is mastered. A step teaching no Ku has no derivable mastery and is a content defect — the knowledge-health gauge lists it (`/docs/roadmap/done/zero-ku-step-mastery.md`). Readers that report "Kus mastered" match `:Ku` — a step's edge is the same shape and must not be counted as knowledge.

**Key routes:**
- `GET /path-steps` — Browse all PathSteps; rows link to the reading page, with an "Enrolled" badge on the session user's IN_PROGRESS steps
- `GET /explore/ps/{uid}` — Full reading page (markdown + TOC + learning objectives + actions)
- `POST /explore/ps/{uid}/progress` — the page's progress control (`state=learning|read`); `POST /api/path-steps/{uid}/start` is the HTMX fragment action that marks IN_PROGRESS (answers the updated button, not JSON). Every learner-state write (these, `mark-read`, both bookmark doors, the page's VIEWED) lands on a **published PathStep** only — the backend statement admits its own far end, and any other uid is the step not found

**Contrast with Learning Paths:** LPs use **explicit enrollment** via `(User)-[:ENROLLED_IN]->(LearningPath)`.

## Note on MOC

MOC (Map of Content) is NOT a separate domain or EntityType. Any Entity with outgoing `ORGANIZES` relationships IS an organizer — a PathStep, a Ku, or a vault-authored UserEntry knowledge map (`moc: true`). The operations live on `PsService.organization` (`PsOrganizationService`) over the `_OrganizesMixin` backend — behind the unauthenticated PathStep API every read and the create take a PathStep subject (`ps_core.get()`) and return shared-curriculum entities only (`SHARED_CURRICULUM_TYPES`), so a personal `moc: true` map is never read through it; cross-entity edges come from vault ingestion and are read owner-verified on `/gradebook/{uid}`. `KuService` has no organization slot.

See: `core/services/ps/ps_organization_service.py` and `docs/domains/moc.md`

## Deep Dive Resources

**Architecture:**
- [ONTOLOGY_ARCHITECTURE.md](/docs/architecture/ONTOLOGY_ARCHITECTURE.md) - World/User layer design
- [CURRICULUM_GROUPING_PATTERNS.md](/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md) - KU/PS/LP grouping patterns
- [ADR-023](/docs/decisions/ADR-023-curriculum-baseservice-migration.md) - Curriculum BaseService migration
- [ENTITY_TYPE_ARCHITECTURE.md](/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md) - Complete domain architecture

**Patterns:**
- [OWNERSHIP_VERIFICATION.md](/docs/patterns/OWNERSHIP_VERIFICATION.md) - ContentScope.SHARED pattern

---

## Related Skills

- [activity-domains](../activity-domains/SKILL.md) - Contrast with user-owned domains
- [result-pattern](../result-pattern/SKILL.md) - All methods return `Result[T]`
- [neo4j-cypher-patterns](../neo4j-cypher-patterns/SKILL.md) - Graph queries
- [learning-loop](../learning-loop/SKILL.md) - Four-phase learning loop (Exercise → UserEntry → EntryReport → RevisedExercise)

## Related Documentation

- `/docs/architecture/ONTOLOGY_ARCHITECTURE.md` - World/User layer ontology
- `/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md` - Curriculum architecture
- `/docs/domains/moc.md` - MOC as emergent identity (ORGANIZES pattern)
