---
title: Relationships Architecture
updated: 2026-12-28
status: current
category: architecture
version: 2.0.0
tags: [architecture, relationships, unified-service, infrastructure, lateral-relationships]
related: [UNIFIED_RELATIONSHIP_SERVICE.md, ADR-028]
related_skills: [vis-network]
---

# Relationships Architecture

## Related Skills

For implementation guidance, see:
- [@vis-network](../../.claude/skills/vis-network/SKILL.md)

## Two Layers

SKUEL's relationship system operates at two levels:

| Layer | Where | Purpose |
|-------|-------|---------|
| **Service layer** | `UnifiedRelationshipService` | Config-driven CRUD, planning, intelligence, life-path |
| **Backend layer** | Domain backends + `_RelationshipCrudMixin` / `_RelationshipQueryMixin` | Low-level Cypher execution |

Domain-specific relationship Cypher belongs on the **domain backend**. Cross-domain aggregation belongs in **services**.

---

## UnifiedRelationshipService

**Location:** `core/services/relationships/unified_relationship_service.py`

All 13 entity-owning domains (Finance excluded — standalone bookkeeping) expose relationships via `self.relationships` on their facade service. Each instance is constructed with a backend + a `DomainRelationshipConfig` from the registry.

```python
from core.models.relationship_registry import TASKS_CONFIG
from core.services.relationships import UnifiedRelationshipService

service = UnifiedRelationshipService(
    backend=tasks_backend,   # REQUIRED — domain protocol backend
    config=TASKS_CONFIG,     # REQUIRED — from relationship_registry
    graph_intel=graph_intel, # Optional — enables intent-based queries
)

# Usage (via domain facade)
knowledge = await tasks_service.relationships.get_related_uids("knowledge", task_uid)
context   = await tasks_service.relationships.get_cross_domain_context_typed(task_uid)
```

### Mixin Architecture

`UnifiedRelationshipService` is assembled from three focused mixins:

```
UnifiedRelationshipService[Ops, Model]
    ├── IntelligenceMixin          (~400 lines) — cross-domain context, semantic queries
    ├── OrderedRelationshipsMixin  — curriculum ordering + hierarchy
    ├── BatchOperationsMixin       — N+1 elimination (one batched keyed read)
    └── BaseService[Ops, Model]    — CRUD, search, config
```

### Key Methods by Mixin

**Shell (generic CRUD):**
- `get_related_uids(relationship_key, entity_uid)` → `Result[list[str]]`
- `has_relationship(relationship_key, entity_uid)` → `Result[bool]` (PLANNED: no production caller yet)

The keyed readers (these two and `batch_get_related_uids`) resolve the key through `resolve_keyed_read` (`core/services/relationships/_keyed_read.py`): the definition's edge type, direction, tier (`filter_property`) and far end's kind (`target_label`, unless it is `Entity`) all reach the backend. A shared-neighbour definition (`related_*`) is refused — its one-hop read would return the shared neighbours, not the peers it names.
- `create_relationship(relationship_key, from_uid, to_uid, properties, *, far_end)` → `Result[bool]` — **the single cross-domain link write path.** Admits the far end, then writes through `backend.write_guarded_links` (whose statement re-asserts the admission) with the registry `spec` for `relationship_key`, orients direction via `_guarded_write`, and **fails closed** on an unknown key. Facade `link_{domain}_to_{key}` methods call this with their explicit key. (Root-fixed PR #197: historically it dispatched to a dynamic `link_{domain}_to_{key}` backend method that existed for only two habit cases — that dispatch is gone.) See [UNIFIED_RELATIONSHIP_SERVICE.md](../patterns/UNIFIED_RELATIONSHIP_SERVICE.md).
- `write_link(relationship_key, from_uid, to_uid, properties, *, far_end)` → `Result[bool]` — the same write as `create_relationship`, answering whether it CREATED the edge (no edge of the type joined the pair before; a promoted inferred link was not created). The knowledge link doors (`link_task_to_knowledge`, `link_habit_to_knowledge`) credit substance from it and still answer `True`
- `replace_relationships(entity_uid, {relationship_key: [uids]}, *, far_ends)` → `Result[dict[str, frozenset[str]]]` — each key's links become exactly the uids given, in one transaction: a refused far end leaves the old links in place. Returns, per key, the far ends the replace created a link to (no edge of the type already joined them); the Tasks update credits its new knowledge links from it
- `delete_relationship(relationship_key, from_uid, to_uid)` → `Result[bool]`

> The `link_to_knowledge` / `link_to_goal` / `link_to_principle` candidate-list wrappers were **removed** — they guessed the key from a hand-maintained list and silently `Result.fail`-ed on a coverage gap or picked the wrong edge when a domain had several to the same target. Facades call `create_relationship` with the explicit key instead; coverage is guarded by `tests/unit/test_cross_domain_link_keys.py`.

**BatchOperationsMixin** — eliminates N+1 queries:
- `batch_get_related_uids(relationship_key, entity_uids)` → `Result[dict[str, list[str]]]`

**OrderedRelationshipsMixin** — curriculum hierarchy:
- `reorder_relationships(relationship_key, entity_uid, new_order)` → `Result[bool]`
- `create_relationship_with_properties(...)` → `Result[bool]`
- `get_hierarchical_children(relationship_key, entity_uid, depth)` → `Result[list[dict]]`

**IntelligenceMixin** — graph intelligence:
- `get_cross_domain_context(entity_uid, depth, min_confidence)` → `Result[dict]`
- `get_cross_domain_context_typed(entity_uid, depth, min_confidence)` → `Result[dict]`
- `create_semantic_relationship(...)` → `Result[bool]`
- `find_by_semantic_filter(target_uid, user_uid, min_confidence, semantic_types, direction)` → `Result[list[Model]]` — the viewer's entities only


---

## DomainRelationshipConfig

**Location:** `core/models/relationship_registry.py`

`DomainRelationshipConfig` is the single source of truth for a domain's relationship definitions. One config per domain, instantiated at module load.

```python
@dataclass(frozen=True)
class DomainRelationshipConfig:
    domain: Domain
    entity_label: NeoLabel
    model_class: type
    relationships: tuple[UnifiedRelationshipDefinition, ...] = ()
    prerequisite_relationship_names: tuple[RelationshipName, ...] = ()
    enables_relationship_names: tuple[RelationshipName, ...] = ()
    bidirectional_relationships: tuple[RelationshipName, ...] = ()
    semantic_types: tuple[SemanticRelationshipType, ...] = ()
    scoring_weights: dict[str, float] = ...
    default_context_intent: QueryIntent = QueryIntent.HIERARCHICAL
    intent_mappings: dict[str, QueryIntent] = ...
    is_shared_content: bool = False  # True for KU, PS, LP
```

**Named configs:** `TASKS_CONFIG`, `GOALS_CONFIG`, `HABITS_CONFIG`, `EVENTS_CONFIG`, `CHOICES_CONFIG`, `PRINCIPLES_CONFIG`, `KU_CONFIG`, `PS_CONFIG`, `LP_CONFIG`

---

## RelationshipName Enum

**Location:** `core/models/relationship_names.py`

The enum is the source of truth for typed relationship names, and the generated
[GRAPH_CONTRACT.yaml](../reference/GRAPH_CONTRACT.yaml) carries every member, with the traits
and contract each one has — that file, not this one, answers any membership or count question.
SKUEL rule SKUEL013 requires using `RelationshipName` enum values — no string literals in
relationship Cypher. Cypher query strings use f-string interpolation:
`f"[:{RelationshipName.X.value}]"`.

**Key groupings — an orientation aid, not the full set.** Each row names a few members of a
domain family. The families overlap (`ULTIMATE_PATH` is both an ownership and a life-path edge)
and are a reading convenience, not a partition the code knows about: the classifications the
code branches on are the trait predicates on the enum (`is_knowledge_relationship`,
`is_blocking_relationship`, `is_lateral_relationship`, …). They classify 60 of the 167 members
between them and are not a cover: the generated contract carries a `traits` key only for a
relationship at least one predicate matches, so 107 entries have none.

| Group | Examples |
|-------|---------|
| Knowledge | `REQUIRES_KNOWLEDGE`, `APPLIES_KNOWLEDGE`, `REINFORCES_KNOWLEDGE`, `ENABLES_KNOWLEDGE` |
| Task | `HAS_SUBTASK`, `SUBTASK_OF`, `DEPENDS_ON`, `BLOCKS`, `BLOCKED_BY`, `CONTRIBUTES_TO_GOAL` (task → goal, shared with events) |
| Goal | `HAS_SUBGOAL`, `SUBGOAL_OF`, `SUPPORTS_GOAL` (into the goal, from a Habit, a Principle or a PathStep), `CONTRIBUTES_TO_GOAL` (into the goal, from a Task or an Event), `CELEBRATES_GOAL` (event → goal, never counted), `AFFECTS_GOAL` (choice → goal), `ALIGNED_WITH_PATH` |
| Habit | `HAS_SUBHABIT`, `SUBHABIT_OF`, `REQUIRES_PREREQUISITE_HABIT`, `ENABLES_HABIT`, `EMBODIES_PRINCIPLE`, `UNLOCKED_ACHIEVEMENT`, `EARNED_BADGE` |
| Event | `HAS_SUBEVENT`, `SUBEVENT_OF`, `CONFLICTS_WITH`, `FUNDS_EVENT`, `ATTENDS`, `DEMONSTRATES_PRINCIPLE` (event → principle), `REINFORCES_HABIT` (into the habit, from a Task or an Event) |
| Principle | `HAS_SUBPRINCIPLE`, `SUBPRINCIPLE_OF`, `SUPPORTS_PRINCIPLE`, `SUPPORTS_GOAL` (principle → goal), `INFORMS_CHOICE` (principle → choice), `CONFLICTS_WITH_PRINCIPLE` (principle ↔ principle; and into the principle from a Choice that went against it), `REFLECTS_ON`, `REVEALS_CONFLICT` |
| Choice | `HAS_SUBCHOICE`, `SUBCHOICE_OF`, `INFORMED_BY_KNOWLEDGE`, `AFFECTS_GOAL`, `IMPACTS_HABIT`, `INFORMS_CHOICE` (into the choice, from a Principle, a Habit or a PathStep), `CONFLICTS_WITH_PRINCIPLE` (choice → a principle it went against; one choice and principle hold this or `INFORMS_CHOICE`, never both) |
| User / Ownership | `OWNS` (THE universal ownership edge, ADR-086), `MEMBER_OF`, `SHARES_WITH`, `SHARED_WITH_GROUP`, `ULTIMATE_PATH` (user → their one life path) and `FOCUSES_ON` (user → the one task and the one goal they focus on), each merged only by the statement that moves it |
| Curriculum | `ORGANIZES`, `REQUIRES_PREREQUISITE`, `HAS_NARROWER`, `HAS_BROADER` |
| Life Path | `SERVES_LIFE_PATH`, `ULTIMATE_PATH`, `ALIGNMENT_SNAPSHOT` |
| Exercise / Group | `FULFILLS_EXERCISE`, `ASSIGNED_TO` |
| Resource | `CITES_RESOURCE` — `(PathStep/Ku)-[:CITES_RESOURCE {context}]->(Resource)` |
| Content / Processing | `REPORT_FOR`, `TRANSCRIBED_FOR` |
| Lateral | the `lateral` trait in the generated `GRAPH_CONTRACT.yaml` (`_LATERAL_TYPES` in `core/models/relationship_names.py`); `PREREQUISITE_FOR` ↔ `REQUIRES_PREREQUISITE`, `BLOCKS` ↔ `BLOCKED_BY` — `DEPENDS_ON` is the separate Task scheduling edge, not a lateral type |

---

## Domain Coverage

| Category | Domains | `self.relationships` | Notes |
|----------|---------|----------------------|-------|
| **Activity (6)** | Tasks, Goals, Habits, Events, Choices, Principles | ✅ | Config-driven via registry |
| **Curriculum (3)** | KU, PS, LP | ✅ | `is_shared_content=True`; ordered relationships for hierarchy |
| **UserEntry** | UserEntry | ✅ | SHARES_WITH owned by the entity-agnostic `SharingBackend` (ADR-042) |
| **Life Path** | LifePath | ✅ | ULTIMATE_PATH + SERVES_LIFE_PATH + ALIGNMENT_SNAPSHOT |
| **Finance** | Finance | ❌ | Standalone bookkeeping — no relationship service |

---

## Domain Backends: Domain-Specific Relationship Cypher

Complex relationship Cypher that is domain-specific belongs on the domain backend, not in services.

**Rule:** domain-specific relationship Cypher → domain backend. Cross-domain aggregation → service.

| Backend | Domain-Specific Relationship Methods |
|---------|--------------------------------------|
| `TasksBackend` | Hierarchy via `_HierarchyMixin` (subtask ops) |
| `GoalsBackend` | Hierarchy via `_HierarchyMixin` (subgoal ops) |
| `PsBackend`, `UserEntryBackend` | `ORGANIZES` reads via `_OrganizesMixin`: `get_organized_children()`, `find_organizers()`, `list_root_organizers()`, `is_organizer()` (ingestion is the edge's one writer, ADR-091) |
| `SharingBackend` (entity-agnostic, ADR-042) | `create_share()`, `delete_share()`, `update_visibility()`, `query_ownership_and_status()`, `query_shared_with_me()` (the Shared-with-you union, gated by `build_audience_fragment`), `query_shared_by_me()` (Your wall), `query_co_members()`, `create_group_share()`, `delete_group_share()`, `create_group_submission()` |
| `LpBackend` | `get_paths_containing_ku()`, `record_enrollment_progress()` |
| `ExerciseBackend` | `get_required_knowledge()`, `get_exercises_for_curriculum()` (reads only — no app door writes `REQUIRES_KNOWLEDGE`, ADR-091 S4) |

**Note:** Cross-domain relationship creation (task→knowledge, goal→habit, goal→principle, etc.) is handled by `UnifiedRelationshipService`, not domain backends. Service facades delegate to `self.relationships` (UnifiedRelationshipService).

---

## Backend Relationship Mixins

`UniversalNeo4jBackend` composes two relationship mixins at the persistence layer:

### `_RelationshipCrudMixin` (`adapters/persistence/neo4j/_relationship_crud_mixin.py`)

Creation, deletion, validation:

- `create_relationship(from_uid, to_uid, relationship_type, properties)` → `Result[bool]`
- `delete_relationship(from_uid, to_uid, relationship_type, *, from_label=None, to_label=None)` → `Result[bool]` — a label, when given, is the kind that end must be; an edge whose end is of another kind is kept
- `delete_relationships_batch(relationships_list)` → `Result[int]`
- `create_relationships_batch(relationships_list)` → `Result[int]`
- `write_guarded_links(anchor_uid, writes, *, anchor_owners)` → `Result[GuardedLinkOutcome]` — the link doors' write: under the anchor's and far ends' write locks each statement re-asserts the link-edge guard's rule (and that the anchor is still owned by exactly `anchor_owners`, the owners the admission read) as it merges (and, for a replace, deletes) the anchor's edges, all in one transaction. `GuardedLinkOutcome.created` names, per write in the order given, the far ends whose edge it created, read under the anchor's lock
- `has_relationship(from_uid, to_uid, relationship_type)` → `Result[bool]`
- `count_related(uid, relationship_type, direction, properties, target_label)` → `Result[int]` — sees every edge (arithmetic); the anchor is bound by uid under `:Entity`, `:User`, `:Group` and the backend's own label (`build_uid_anchor` — index seeks), as `get_related_uids` binds it
- `batch_get_related_uids(entity_uids, relationship_type, direction, properties, target_label)` → `Result[dict[str, list[str]]]` — anchors on the backend's own label; walled like `get_related_uids`

### `_RelationshipQueryMixin` (`adapters/persistence/neo4j/_relationship_query_mixin.py`)

Core queries, edge metadata, fluent `relate()` entry point:

- `get_related_entities(uid, relationship_type, direction, limit)` → `Result[list[T]]`
- `get_related_uids(uid, relationship_type, direction, limit, properties, include_withheld, target_label)` → `Result[list[str]]`
- `get_relationship_metadata(uid, relationship_type, direction)` → `Result[list[dict]]`
- `update_relationship_properties(from_uid, to_uid, relationship_type, properties)` → `Result[bool]`
- `get_relationships_batch(uids, relationship_type, direction)` → `Result[dict[str, list[T]]]`
- `count_relationships_batch(uids, relationship_type, direction)` → `Result[dict[str, int]]`
- `get_edge_metadata(uid, relationship_type, direction, target_uid)` → `Result[EdgeMetadata]`
- `update_edge_metadata(from_uid, to_uid, relationship_type, metadata)` → `Result[bool]`
- `relate(backend, source_uid)` → the typed fluent builder in `core/services/relationship_builder.py` — the ONE caller of `add_relationship` in `core/`

### `_RelationshipOrderedMixin` (`adapters/persistence/neo4j/_relationship_ordered_mixin.py`)

Ordered writes, hierarchical traversals and lateral-getter convenience wrappers:

- `reorder_relationships(..., target_uid_sequence, sequence_property)` → `Result[int]`
- `create_relationship_with_properties(entity_uid, target_uid, relationship_type, direction, edge_properties)` → `Result[bool]`
- `get_hierarchical_children_single(...)` / `get_hierarchical_children_two_level(...)` / `get_hierarchical_children_deep(...)` → `Result[list[dict]]`
- Convenience wrappers: `get_depends_on()`, `get_blocks()` — forward to `get_related_entities` via MRO

---

## Lateral Relationships

Lateral relationships capture semantics that hierarchies cannot: dependencies between siblings, alternatives, synergistic pairings, and semantic connections across branches. They are core architecture — graph databases excel at relationships precisely because a tree structure cannot express "A must complete before B", "A and B are alternatives", or "A and B complement each other".

**Location:** `core/services/lateral_relationships/lateral_relationship_service.py`
**Backend:** `adapters/persistence/neo4j/backends/collab_backends.py` → `LateralRelationshipBackend` (15 Cypher methods)
**Protocol:** `core/ports/service_protocols.py` → `LateralRelationshipBackendOperations`

### LateralRelationshipService API

**All 8 public methods.** The `own?` column is the `user_uid` / `domain_service` pair — the ownership hook that replaced the per-domain wrappers (below). This list is exhaustive on purpose: a partial enumeration is how a caller ends up on an unverified method.

| Method (trailing `user_uid=None, domain_service=None` where `own?` is ✅) | own? | Returns |
|---|:--:|---|
| `create_lateral_relationship(source_uid, target_uid, relationship_type, metadata=None, validate=True, auto_inverse=True, …)` | ✅ | `Result[bool]` |
| `delete_lateral_relationship(source_uid, target_uid, relationship_type, delete_inverse=True, …)` | ✅ | `Result[bool]` |
| `get_lateral_relationships(entity_uid, relationship_types=None, direction="outgoing", include_metadata=True, …)` | ✅ | `Result[list[LateralRelationshipItem]]` |
| `get_siblings(entity_uid, include_explicit_only=False, …)` | ✅ | `Result[list[DerivedSiblingItem] \| list[LateralRelationshipItem]]` |
| `get_blocking_chain(entity_uid, …)` — the backend's chain is 1-10 hops | ✅ | `Result[BlockingChainResult]` |
| `get_alternatives_with_comparison(entity_uid, …)` | ✅ | `Result[list[AlternativeComparisonItem]]` |
| `get_relationship_graph(entity_uid, depth=2, relationship_types=None, …)` | ✅ | `Result[RelationshipGraphData]` |
| `get_cousins(entity_uid, degree=1)` | ❌ | `Result[list[dict[str, Any]]]` |

- `validate=True`: checks both entities exist, applies the type's same-parent / same-depth rule, and detects circular dependencies (`BLOCKS`/`PREREQUISITE_FOR`); a duplicate needs no check — the write is a `MERGE`, so re-asserting an edge updates it
- `auto_inverse=True` / `delete_inverse=True`: also writes/removes the inverse edge when the type is asymmetric
- `direction`: `"incoming"` / `"outgoing"` / `"both"`
- Returns are `TypedDict`s from `core/ports/query_types.py` **except** `get_siblings` / `get_cousins`, which still return raw `dict`s

> [!IMPORTANT]
> **A call with `domain_service=None` is held to curriculum.** `None` is the shared-content path (curriculum KU/PS/LP): the anchor of a ✅ read, and both endpoints of a write, must be a Ku, PathStep or LearningPath by `entity_type`, and any other kind — another user's private entity included — is refused by the same branch, with the same not-found, as a uid that does not exist. So omitting the verifier never lets a read or a write reach a user-owned entity, and a curriculum route's answer never says whether a uid its caller cannot open is in the graph. Publication is not consulted: the caller named the anchor, so a draft comes back. Who may make a curriculum write is the route's decision — see [Ownership Coverage](#ownership-coverage).
>
> **With a verifier, the read's ownership check needs a user.** Verification runs when `user_uid` is supplied; a verifier with no user runs no check. For a user-owned domain, always pass both.
>
> Every read routes its check through one private helper, `_verify_entity_access(entity_uid, user_uid, domain_service)`; a verified write calls it per endpoint, and an unverified write goes through `_verify_write_endpoints`. Add a read method and call it; do not re-inline the guard.
>
> `get_cousins` is the one remaining ❌: it accepts neither parameter, so it cannot enforce ownership even when a caller wants to. No route exposes it and it has no caller anywhere in the tree; it is staged (`_LATERAL_COUSINS` in `scripts/detect_bloat.py`) — wire the pair in before you give it a caller.

### Lateral Relationship Type Taxonomy

**Dependency relationships** (asymmetric — inverse created automatically):

| Type | Inverse | Use Case |
|------|---------|---------|
| `BLOCKS` | `BLOCKED_BY` | Task A must complete before Task B |
| `PREREQUISITE_FOR` | `REQUIRES_PREREQUISITE` | KU A required before KU B |
| `ENABLES` | `ENABLED_BY` | Completing A unlocks B |

**Semantic relationships** (symmetric):

| Type | Use Case |
|------|---------|
| `ALTERNATIVE_TO` | Mutually exclusive options (Career Path A vs B) |
| `COMPLEMENTARY_TO` | Synergistic pairing (Meditation + Exercise habits) |
| `RELATED_TO` | General association between related entities |
| `SIMILAR_TO` | Two learning paths covering similar content |
| `CONFLICTS_WITH` | Mutually exclusive choices |

**Structural relationships** (symmetric — derived from hierarchy, made explicit for performance):

| Type | Use Case |
|------|---------|
| `SIBLING` | Two entities sharing the same parent |
| `COUSIN` | Same depth, shared grandparent |

**Associative relationships:**

| Type | Direction | Use Case |
|------|-----------|---------|
| `RECOMMENDED_WITH` | Symmetric | Collaborative filtering — users who completed A also completed B |
| `STACKS_WITH` | Directional | Habit chaining — do habit A after habit B |

**Phase 5 deployed types** (fully tested across 9 domains — Tasks, Goals, Habits, Events, Choices, Principles, KU, PS, LP):
`BLOCKS/BLOCKED_BY`, `PREREQUISITE_FOR/REQUIRES_PREREQUISITE`, `ALTERNATIVE_TO`, `COMPLEMENTARY_TO`, `SIBLING`, `RELATED_TO` (`DEPENDS_ON` was never the lateral inverse — it is the Task scheduling edge)

Which lateral types have an HTTP **writer** is decided by the routes, not by a list here:
`LateralRouteFactory` serves `blocks` / `prerequisites` / `alternatives` / `complementary` on
every wired domain, and `adapters/inbound/lateral_routes.py` adds the domain-specific `stacks`
(Habits), `conflicts` (Events/Choices/Principles) and `enables` (KU) writers. `SIBLING` is
read-only — `GET .../lateral/siblings` derives it from the hierarchy. `SIMILAR_TO`, `COUSIN`,
`RECOMMENDED_WITH` and the kinship pair `AUNT_UNCLE` / `NIECE_NEPHEW` are available to services
with no HTTP writer.

⚠ `LATERAL_ENABLES` and `LATERAL_ENABLED_BY` are the only two members whose Python name differs
from the edge value they write (`ENABLES`, `ENABLED_BY`) — the value is what appears in Cypher
and in the tables above. A check keyed on `.name` reads the wire name as unknown; match on
`.value`.

### Per-Domain Wiring — One Service, No Wrappers

**There are no per-domain lateral services.** The 9 wrappers (`GoalsLateralService`, `TasksLateralService`, …) were deleted in `e8818dc26` ("Unify lateral relationships"), eliminating ~3,400 lines of boilerplate. Their two real jobs moved into shared machinery:

| Wrapper job | Now lives in |
|-------------|--------------|
| Relationship metadata (symmetry, inverses, constraints) | `RelationshipName` + `LateralRelationshipSpec` registry — `core/models/relationship_registry.py` (`get_lateral_spec`) |
| Ownership verification | `OwnershipVerifier` protocol (`core/ports/service_protocols.py`) — one `verify_ownership` method, satisfied structurally by all 6 Activity facades |

`LateralRelationshipService` stays domain-agnostic and takes an entity uid. `LateralRouteFactory` holds the domain's verifier and passes it per call, so the core service never learns about domains:

```python
# adapters/inbound/lateral_routes.py — the whole per-domain surface
_LATERAL_DOMAINS: list[tuple[str, str, str | None]] = [
    ("tasks", "Task", "tasks"),          # 3rd item = ownership-verifier attr
    ...
    ("ku", "Knowledge Unit", None),      # curriculum: no owner — reads only
]

factory = LateralRouteFactory(
    domain=domain,
    lateral_service=orchestrator.lateral_service,  # the one LateralRelationshipService
    entity_name=entity_name,
    domain_service=domain_service,                 # OwnershipVerifier | None
)
```

The composition root exposes exactly one lateral field — `services.lateral_orchestrator`, the routes' only handle on the service; there are no `services.{domain}_lateral` fields.

**Never reintroduce a `{domain}_lateral_service.py` wrapper** — that is the pattern One Path Forward removed.

**Adding a domain takes two edits, not one.** The `_LATERAL_DOMAINS` entry registers the routes; the third tuple item is only a *lookup key* into `LateralRelationshipsOrchestrator._domain_services`, which is a fixed map built from explicit constructor parameters:

```python
# core/orchestrator/lateral_relationships_orchestrator.py
self._domain_services: dict[str, OwnershipVerifier] = {
    "tasks": tasks_service, "goals": goals_service, "habits": habits_service,
    "events": events_service, "choices": choices_service, "principles": principles_service,
}
```

`get_domain_service()` is a plain `.get(domain)`, so a slug absent from that map returns `None` **silently** — and `None` means "shared/curriculum, no ownership check". For a **user-owned** domain you must also add the service to the orchestrator's constructor and map, and wire it in the composition root. Registering the route entry alone would put the new domain on the curriculum path (reads only, and they refuse any non-curriculum anchor) — its own entities could not be read or linked at all.

### Ownership Coverage

`LateralRouteFactory` threads `domain_service` on **every route it registers**. Every domain gets the nine reads: each `get_lateral_relationships`-backed read (`blocking`, `blocked`, `prerequisites`, `alternatives`, `complementary`, `siblings`) and the three enhanced-UX reads (`chain`, `alternatives/compare`, `graph`). Only a domain with a verifier also gets the four creates, the delete and the `manage` list, whose writes take the verifier as a required argument (ADR-091 S8).

The last three were the gap: each called `require_authenticated_user(request)` and **discarded the return value**, because the service methods behind them accepted no verifier, so any authenticated user could read another user's blocking chain, alternatives, or relationship graph by entity UID. Closed by adding the `user_uid` / `domain_service` pair to those three service methods and threading it from the factory. Regression cover: `tests/integration/routes/test_lateral_route_ownership.py` (foreign entity → 404, owner → 200, curriculum anchor → 200, non-curriculum anchor on a curriculum route → 404) and `TestOwnershipGate` in `tests/unit/test_lateral_graph_queries.py`.

Two properties the fix preserves, both asserted:

- **`domain_service is None` stays open for reads — on a curriculum anchor.** Curriculum KU/PS/LP are shared content (`_LATERAL_DOMAINS` passes `None`), so every user keeps reading them, a draft included — and the anchor named in the URL must itself be a Ku, PathStep or LearningPath: a ku / ps / lp route anchored on any other uid (a stranger's private task, say) answers the same 404 as a missing one, so it neither lists that entity's neighbours nor says whether it exists. The anchor gate keeps a private anchor's neighbourhood out of a curriculum route's answer; the audience filter below keeps any stranger's entity out of what a held anchor reaches. A missing curriculum anchor is 404 on every read, the graph route included. The graph route's second job, the knowledge-dependency view (`?types=REQUIRES_KNOWLEDGE,ENABLES_KNOWLEDGE`), is served the same way; no page sends it today. Regression cover: `tests/integration/routes/test_curriculum_lateral_read_anchor.py`.
- **Not-found, never forbidden.** A foreign entity returns 404 with the same error code and message as one that does not exist, so a UID cannot be probed for existence.

**Curriculum lateral edges are authored in the content vault** (ADR-091 S8), as Edge YAML files. A ku / ps / lp factory registers no write route and no `manage` list, and the Ku `enables` route is a read only. The service's two writers take `user_uid` and an `OwnershipVerifier` as required keyword arguments and check both endpoints through it, so no write path runs without an ownership check; an endpoint the caller does not own answers the same 404 as a missing one. Regression cover: `tests/integration/routes/test_curriculum_lateral_authoring_retired.py` (each curriculum write path 404/405 with the graph unchanged; the vault writes the edges; an Activity write still lands).

What a held anchor reaches is filtered too. The graph, the blocking chain and the alternatives comparison each keep a path only when every node on it past the anchor is one the caller may see (`build_path_audience_clause`, ADR-085 G4): the caller's own entity through any ownership spelling, or published shared content. A `User` node never passes, nor does another user's entity, so a Ku that blocks a stranger's task does not draw that task, and a path that runs through a stranger's journal entry is withheld whole — the graph's edge list would otherwise name the intermediate by uid. A draft is withheld as a far node; the anchor itself answers even as a draft, because the caller named it. A share link is not ownership here: an entry shared with the caller is read through its own audience doors, not through a traversal. The graph's `?types=` still accepts any `RelationshipName`, so the knowledge-dependency view is curriculum plus the caller's own. A blocker's `blocks_count` counts only the blocked nodes the caller may see. With no user, only published shared content is reached. Regression cover: `tests/integration/routes/test_lateral_traversal_audience.py`.

### Key Cypher Patterns

**Transitive blocking chain** (`LateralRelationshipBackend.get_blocking_chain`) — every node past the anchor passes the audience clause:
```cypher
MATCH path = (blocker)-[:BLOCKS*1..10]->(entity:Entity {uid: $uid})
WHERE all(path_node IN nodes(path)[..-1] WHERE path_node:Entity AND <far-node clause>)
RETURN blocker.uid, blocker.title, length(path) AS depth
ORDER BY depth DESC
```

**Alternatives with comparison** (`LateralRelationshipBackend.get_alternatives_comparison`):
```cypher
MATCH (entity:Entity {uid: $uid})-[rel:ALTERNATIVE_TO]-(alternative)
WHERE all(path_node IN [alternative] WHERE path_node:Entity AND <far-node clause>)
RETURN alternative.uid, alternative.title, alternative.description
```

`build_path_audience_clause` builds the `WHERE`; the far-node clause is `build_far_node_clause` with `[$user_uid]` as the owner list.

**Complementary recommendations:**
```cypher
MATCH (habit {uid: $habit_uid})-[:COMPLEMENTARY_TO]-(complementary)
WHERE NOT (user:User)-[:OWNS]->(complementary)
RETURN complementary.uid, complementary.title
ORDER BY complementary.synergy_score DESC
```

### Performance: Explicit vs. Derived

| Scenario | Approach | Reason |
|----------|----------|--------|
| Query siblings once | Derive from hierarchy | No storage overhead |
| Query siblings 100+/day | Create explicit `SIBLING` | Faster lookup |
| Blocking relationship | Always explicit | Carries semantic meaning |
| Semantic similarity | Always explicit | Cannot derive from hierarchy |
| First-time cousin query | Derive from hierarchy | Avoid premature optimisation |

**Rule:** Start with derived queries. Add explicit relationships when (a) query is performance-critical, (b) relationship has semantic meaning beyond structure, or (c) it enables domain features (habit stacking, alternatives).

### UI Components

| Component | File | Purpose |
|-----------|------|---------|
| `BlockingChainView` | `ui/patterns/relationships/blocking_chain.py` | Vertical flow chart with depth-based layout |
| `AlternativesComparisonGrid` | `ui/patterns/relationships/alternatives_grid.py` | Side-by-side comparison table |
| `RelationshipGraphView` | `ui/patterns/relationships/relationship_graph.py` | Interactive Vis.js force-directed graph |
| `AddRelationshipModal` | `ui/patterns/relationships/add_modal.py` | Authoring modal (add lateral edges) |
| `LateralManageContainer` / `render_lateral_manage_fragment` | `ui/patterns/relationships/manage_list.py` | Flat, deletable edge list (authoring) |
| `EntityRelationshipsSection` | `ui/patterns/relationships/__init__.py` | Drop-in section for any entity detail page (`authoring=True` opts into add/delete) |

### API Endpoints (per domain)

- `GET /api/{domain}/{uid}/lateral/chain` — Blocking chain (HTML fragment)
- `GET /api/{domain}/{uid}/lateral/alternatives/compare` — Comparison (HTML fragment)
- `GET /api/{domain}/{uid}/lateral/graph` — Vis.js format (nodes + edges, JSON)
- `GET /api/{domain}/{uid}/lateral/manage` — Flat deletable edge list (HTML fragment; Activity domains only)
- `POST /api/{domain}/{uid}/lateral/{blocks,prerequisites,alternatives,complementary}` — Create (emits `HX-Trigger: relationships-changed`; Activity domains only)
- `DELETE /api/{domain}/{uid}/lateral/{type}/{target_uid}` — Delete (emits `HX-Trigger: relationships-changed`; Activity domains only)

**Authoring** (add/delete UI) is live on all **6 Activity** detail pages (Tasks/Goals/Habits/Events/Choices/Principles) via `EntityRelationshipsSection(authoring=True)`, gated by `PICKER_TYPES`. Curriculum KU/PS/LP have no authoring UI (not in `PICKER_TYPES`) and no write routes: their lateral edges are authored in the content vault. The `DEPENDS_ON` scheduling edge has its own task-scoped Dependencies section (`GET|POST /tasks/{uid}/dependencies*`), kept distinct from `BLOCKS` (see the task-relationships-authoring plan, R1). See [LATERAL_RELATIONSHIPS_VISUALIZATION.md](../patterns/LATERAL_RELATIONSHIPS_VISUALIZATION.md) § Authoring.

---

## See Also

- [UNIFIED_RELATIONSHIP_SERVICE.md](../patterns/UNIFIED_RELATIONSHIP_SERVICE.md) — complete service documentation
- [LATERAL_RELATIONSHIPS_VISUALIZATION.md](../patterns/LATERAL_RELATIONSHIPS_VISUALIZATION.md) — Phase 5 vis.js integration
- [ADR-028](../decisions/ADR-028-ku-moc-unified-relationship-migration.md) — KU & MOC migration rationale
