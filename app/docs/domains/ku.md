---
title: KU (Knowledge Unit) Domain
created: 2025-12-04
updated: 2026-12-31
status: current
category: domains
tags:
- ku
- knowledge
- curriculum-domain
- domain
- adr-030
related_skills:
- curriculum-domains
---

# KU (Knowledge Unit) Domain

**Type:** Curriculum Domain (1 of 4)
**UID:** `ku.{ns}.{slug}`, authored in the content vault — flat; hierarchy lives in ORGANIZES relationships
**Entity Label:** `Ku`
**Topology:** Point (atomic content)

## Purpose

**Skill:** [@curriculum-domains](../../.claude/skills/curriculum-domains/SKILL.md)

Knowledge Units are atomic pieces of knowledge content. They represent the fundamental building blocks that other curriculum patterns aggregate.

## UID Format

One spelling, opaque — never sniff the kind of entity from the prefix (ADR-013):

```
ku.{ns}.{slug}          # authored in the content vault — stored verbatim (dot form)
```

The generated `ku_{slug}_{random}` form is retired (ADR-013 amendment, 2026-10-16): a Ku is
authored only in the vault (ADR-091 S8), and an `@ku(ku_…)` reference links nothing and is
reported in the run summary's `tag_warnings`.

**Example:** `ku.sel.empathy`

The middle segment of an authored uid is a human-readable grouping hint, machine-opaque; hierarchy is in `ORGANIZES` edges, never in the string. **See:** `/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md` § Separator Grammar.

## Service Architecture (ADR-030)

`KuService` has exactly four sub-services (read them off its `__init__`, not off this
table — a table drifts, the constructor cannot), plus the backend it keeps for reverse
traversal:

| Slot | Class | Purpose |
|-------------|-------|---------|
| `.core` | `KuCoreService` | CRUD |
| `.search` | `KuSearchService` | Search, alias search, NOUS topic vocabulary |
| `.relationships` | `UnifiedRelationshipService` | Graph relationship operations |
| `.intelligence` | `KuIntelligenceService` | Usage summary, per-user substance, dual-track mastery |
| `.backend` | `KuBackend` | Graph queries, learning state (Studying → Understood), mastery (Ku-native). Contract: `KuOperations` in `core/ports/curriculum_protocols.py` |

**Initialization:** Via `create_curriculum_sub_services()` factory.
**graph_intel:** REQUIRED (fail-fast validation)

**Architectural principle:** Ku never depends on PsService. Learning state (Studying → Understood) and mastery are Ku-native capabilities on `KuBackend`.

```python
from core.services.ku_service import KuService

# In services_bootstrap/_learning_services.py
atomic_ku_service = KuService(
    backend=atomic_ku_backend,
    graph_intel=graph_intelligence,  # REQUIRED
    event_bus=event_bus,
)

# Facade delegations and sub-services
await ku_service.get_ku(ku_uid)  # a Ku is authored in the content vault (ADR-091 S8)
await ku_service.search.search(query)
await ku_service.intelligence.get_usage_summary(ku_uid)
await ku_service.mark_as_studying(user_uid, ku_uid)
await ku_service.mark_as_understood(user_uid, ku_uid)
await ku_service.get_path_steps(ku_uid)
```

## Key Files

| Component | Location |
|-----------|----------|
| Facade | `/core/services/ku_service.py` |
| Core Service | `/core/services/ku/ku_core_service.py` |
| Search Service | `/core/services/ku/ku_search_service.py` |
| Intelligence Service | `/core/services/ku/ku_intelligence_service.py` |
| Backend | `/adapters/persistence/neo4j/backends/curriculum_backends.py` (`KuBackend`) |
| Model | `/core/models/ku/ku.py` |
| Routes | `/adapters/inbound/ku_routes.py` + `/adapters/inbound/ku_ui.py` (learning-state POSTs); pages in `/adapters/inbound/learning_loop_routes.py` (`/explore/ku/{uid}`), `/adapters/inbound/explore_ui.py` (`/explore/library`, the catalog) and `/adapters/inbound/library_ui.py` (`/library/ku`, bookmarks) |
| Relationship Config | `KU_CONFIG` in `/core/models/relationship_registry.py` |

**Architectural principle:** Ku is the atom, PathStep is the molecule. Ku never depends on PsService. Learning state (Studying → Understood) and mastery are Ku-native capabilities on `KuBackend`.

## Model Fields (Ku-Specific)

Ku extends Entity directly (not Curriculum). Read the field set off `dataclasses.fields(Ku)` — the Ku-specific fields beyond the Entity base are:

| Field | Type | Description |
|-------|------|-------------|
| `aliases` | `tuple[str, ...]` | Alternative names for search/cross-referencing |
| `sel_category` | `SELCategory?` | SEL competency: self_awareness, self_management, social_awareness, relationship_skills, responsible_decision_making |
| `complexity` | `KuComplexity?` | basic / medium / advanced as the file authored it; `None` when it authored none (no stand-in level — PathStep, LearningPath and Exercise read the same way) |
| `nous` | `tuple[str, ...]` | NOUS topic membership (stories, body, self-awareness, ...) — the category vocabulary; `nous` IS the category |
| `nous_subtopic` | `tuple[str, ...]` | Sub-topic within a NOUS topic (flat; feeds the `/search` sub-topic dropdown via `nous_subtopic_pairs`) |
| `publication_state` | `PublicationState` | Authored in frontmatter; `PUBLISHED` when absent. A `draft` is withheld from learner-facing reads (`build_publication_clause`) |

There is no `namespace`, `ku_category` or `source` field — grouping lives in `nous` topics.

## Relationships

`KU_CONFIG` (`core/models/relationship_registry.py`) is the authority; its
`prerequisite_relationship_names` and `enables_relationship_names` are **empty** — the
`REQUIRES_KNOWLEDGE` / `ENABLES_KNOWLEDGE` vocabulary is PathStep's (`PS_CONFIG`), not Ku's.
What a Ku carries:

| Relationship | Direction | Other end | Source |
|--------------|-----------|--------|-------------|
| `USES_KU` | Incoming | PathStep (`Entity`) | `KU_CONFIG` — composition: a step uses this Ku |
| `TRAINS_KU` | Incoming | PathStep (`Entity`) | `KU_CONFIG` — learning objective |
| `CITES_RESOURCE` | Outgoing | Resource | `KU_CONFIG` |
| `ORGANIZES` | Both | any Entity | Read-side only in `KU_CONFIG` (its `bidirectional_relationships` entry, Ku → Ku, is not an ingestible field — `generate_ingestion_relationship_config(EntityType.KU)` yields `resource_uids` alone). A Ku **authors** ORGANIZES through `moc: true` body links (the MOC edge pass, any `:Entity` target); `organizes:` frontmatter is a PathStep field. See [moc.md](moc.md) |
| `IN_PROGRESS`, `MASTERED` | Incoming | User | learning state (`mark_as_studying` / `mark_as_understood`) — the write lands on a published Ku only; any other uid is the Ku not found |
| `PINNED` | Incoming | User | bookmark (`/library/ku`; `POST /api/user/pins` pins a published Ku or PathStep, or an entity the caller owns — anything else is a 404 alike for a uid that names nothing) |
| `PREREQUISITE_FOR`, `LATERAL_ENABLES`, `SIMILAR_TO`, `COMPLEMENTARY_TO`, `ALTERNATIVE_TO`, … | Both | Ku | the lateral family (`/api/ku/{uid}/lateral/*`; `_LATERAL_TYPES` in `core/models/relationship_names.py`) |
| `APPLIES_KNOWLEDGE {inferred, confidence}` | Incoming | UserEntry | `EntryGroundingService` (vector grounding) and explicit `@ku()` refs (ADR-069) — the grounded-journal channel of substance |

The other activity → knowledge edges (`REQUIRES_KNOWLEDGE`, `APPLIES_KNOWLEDGE` from Tasks and
Events, `REINFORCES_KNOWLEDGE` from Habits, `GROUNDED_IN_KNOWLEDGE` from Principles) are declared
on the activity configs against `Entity`, so a Ku can be their target; they are not Ku's own
vocabulary. Ingestion config derives from the registry — see ADR-026.

## Intelligence Methods

`KuIntelligenceService` (reached as `ku_service.intelligence`; the facade delegates all three):

| Method | Returns | Description |
|--------|---------|-------------|
| `get_usage_summary(ku_uid)` | `dict[str, int]` | Path steps using (`USES_KU`) / training (`TRAINS_KU`) this Ku, organized children |
| `calculate_user_substance(ku_uid, user_context)` | `KuUserSubstanceResult` | How much this user has applied the Ku across the six activity channels — needs a RICH context (`build_rich`); a standard context reads as a confident 0.0 |
| `assess_mastery_dual_track(user_uid, ku_uid, user_level, user_evidence, user_context)` | `DualTrackResult[MasteryLevel]` | Self-assessed vs system-derived mastery, the substance score as evidence |

## API Endpoints

Ku has **no CRUD API**. A Ku enters the graph only through content-vault ingestion
(`UnifiedIngestionService`, authored `ku.{ns}.{slug}`, ADR-091 S8); a `@context(ku)` line in an
entry creates nothing and is reported in the run's `creation_errors`, while an `@ku(uid)`
reference still links the entry to an existing Ku (ADR-069). It is read on its page. What is
registered:

### Learning state (`adapters/inbound/ku_ui.py`)
- `POST /api/ku/{uid}/mark-studying` — `(User)-[:IN_PROGRESS]->(Ku)`; atomically capped at 5 active studying Kus under `LOCK_LEARNER` (refuses already-mastered Kus, succeeds idempotently when already studying, publishes `KnowledgeStudyingStarted` on new transition)
- `POST /api/ku/{uid}/mark-understood` — `(User)-[:MASTERED]->(Ku)` (retires any `IN_PROGRESS` edge on the Ku and publishes `KnowledgeMastered` on new transition)

Both write onto a published Ku only (`KuBackend`'s MATCH admits the far end): a draft Ku, a PathStep, a Task or a uid that names nothing writes no edge and renders the same fragment, so no refusal confirms that a node exists.

### Intelligence (`adapters/inbound/ku_routes.py` — `IntelligenceRouteConfig`, `SHARED`)
- `GET /api/ku/context?uid=` — the Ku with its graph neighbourhood (`get_with_context`)
- `GET /api/ku/insights?uid=` — alias count, usage counts and `ORGANIZES` depth (`get_domain_insights`)

Any signed-in user may read any Ku through them, a draft included: the caller named the uid.

### Pages (`adapters/inbound/learning_loop_routes.py`, `library_ui.py`)
- `GET /explore/ku/{uid}` — the Ku page (shell; body via `GET /explore/ku/{uid}/content`, related via `GET /explore/ku/{uid}/related`, the reader's linked activities via `GET /explore/ku/{uid}/apply`)
- `POST /explore/ku/{uid}/mastery-checkin` — the dual-track mastery check-in (`assess_mastery_dual_track`, which reads `calculate_user_substance`)
- `GET /explore/library` — the full knowledge catalog (Ku + PathStep, search + bento grid)
- `GET /library/ku` — the signed-in user's bookmarked Kus (`PINNED`); anonymous callers get a sign-in empty state

### Lateral relationships (`adapters/inbound/lateral_routes.py`)
- `/api/ku/{uid}/lateral/*` — the lateral family the nine hierarchical domains share (the 6 Activity domains + Ku, PathStep, LearningPath — `_LATERAL_DOMAINS` in `lateral_routes.py`): `prerequisites`, `enables`, `blocks`, `alternatives`, `complementary`, `chain`, `graph`, …

### AI — none for Ku
No AI route carries a `knowledge` segment: the AI door (`AI_ROUTE_SPECS` in
`adapters/inbound/ai_routes.py`) serves the Activity domains, `path-steps` and `learning-paths`
only. `KuService` has no `.ai` slot.

### Search
Ku is a searchable domain of `SearchRouter` (visibility `PUBLIC`) — `/search`, `POST /api/search/unified`. There is no Ku-scoped search route.

Per-user substance for a Ku has no JSON door of its own; the PathStep analogue is
`GET /api/path-steps/my-context?uid=` (a query parameter, RICH context).

## UserContext fields

The knowledge statement of the MEGA-QUERY (`RICH_CONTEXT_STATEMENTS`) fills these on `UserContext`:

- `knowledge_mastery` — `dict[str, float]`, uid → score: how well, never whether. At rich depth each Ku in either set below (a `MASTERED` edge's `mastery_score`, an `IN_PROGRESS` edge's `progress`; a Ku holding both edges by its `MASTERED` edge); at standard depth the mastered Kus only (`mastery_confidence_scores` carries the confidence beside it)
- `mastered_knowledge_uids` — `set[str]`: the Kus the user holds a `MASTERED` edge to, whatever the edge's score, at both depths
- `in_progress_knowledge_uids` — `set[str]`: the Kus the user holds an `IN_PROGRESS` edge to and no `MASTERED` edge, at both depths; the two sets share no Ku (one definition: `core/models/pathways/knowledge_standing.py`; measured: [UserContext fields § One meaning of mastered](../roadmap/done/usercontext-fields.md))
- `recently_mastered_uids` — `set[str]`, the Kus of `mastered_knowledge_uids` whose `mastered_at` is at or after the start of the rich build's window (RICH build only; the standard build has no window and leaves it empty)
- `knowledge_units_rich` — `dict[str, RichKnowledgeUnitItem]`, full KU data with graph context (RICH build only)

## Substance Philosophy

Knowledge substance measures how knowledge is LIVED. The six channels and their weights live
in `core/services/knowledge/user_substance.py` and nowhere else (the table below mirrors it):

| Channel | Weight | Cap |
|------------------|--------|-----|
| Habits | 0.10 | 0.30 |
| Entries (UserEntry — grounded journals) | 0.07 | 0.20 |
| Choices | 0.07 | 0.15 |
| Principles | 0.07 | 0.15 |
| Events | 0.05 | 0.25 |
| Tasks | 0.05 | 0.25 |

**See:** `/docs/architecture/knowledge_substance_philosophy.md`

## BaseService Inheritance

Both `KuCoreService` and `KuSearchService` extend `BaseService`:

```python
class KuSearchService(BaseService["BackendOperations[Ku]", Ku]):
    _config = create_curriculum_domain_config(
        model_class=Ku,
        search_fields=("title", "description"),
        category_field="nous",  # NOUS topic membership (array — `has` semantics)
    )  # user_ownership_relationship=None: shared curriculum content
```

`KuCoreService` carries the same config; all its configuration lives there.

## Service Pattern

Prerequisite chains, hub scores and RDF-inspired semantics belong to **PathStep**, not Ku
(`PsGraphService` / `PsSemanticService`, reached through `PsService`); Ku keeps the four
slots above.

```python
# Via KuService facade - harmonious relationship access
ku_service = services.ku
resources = await ku_service.get_cited_resources("ku.tech.advanced-python")
# -> Result[list[CitedResource]]: each the Resource model and the edge's locator

# ORGANIZES edges are authored in the vault (`organizes:` / `moc: true`), not written here

# Via sub-services - intelligence operations
usage = await ku_service.intelligence.get_usage_summary("ku.tech.python")

# Prerequisite chains and semantics live on PathStep
prereq_chain = await services.ps.get_prerequisite_chain("ps.core.advanced-python")
semantic_neighborhood = await services.ps.get_semantic_neighborhood("ps.core.ml-basics")
```

## Relationship Config

KU uses `KU_CONFIG` from the relationship registry:

```python
from core.models.relationship_registry import KU_CONFIG

config = KU_CONFIG
# Defines: prerequisites, enables, broader, narrower, related, organizes
```

## Related ADRs

- [ADR-013: KU UID Flat Identity](../decisions/ADR-013-ku-uid-flat-identity.md)
- [ADR-023: Curriculum BaseService Migration](../decisions/ADR-023-curriculum-baseservice-migration.md)
- [ADR-024: BaseAnalyticsService Migration](../decisions/ADR-024-base-intelligence-service-migration.md)
- [ADR-028: KU & MOC Unified Relationship Migration](../decisions/ADR-028-ku-moc-unified-relationship-migration.md)
- [ADR-030: Curriculum Domain Unification](../decisions/ADR-030-curriculum-domain-unification.md)

## See Also

- [PS Domain](ps.md) - Path Steps aggregate KUs
- [LP Domain](lp.md) - Learning Paths sequence KUs
- [MOC Domain](moc.md) - MOCs navigate KUs
- [Curriculum Grouping Patterns](../architecture/CURRICULUM_GROUPING_PATTERNS.md)
