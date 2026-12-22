---
title: Knowledge Substance Philosophy
created: 2025-10-17
updated: 2026-12-22
status: active
audience: all
tags: [architecture, knowledge, substance, philosophy, learning, ku-activity-integration]
---

# Knowledge Substance Philosophy

## Core Principle: "Applied knowledge, not pure theory"

**SKUEL measures knowledge by how it's LIVED, not just learned.** Substance tracking embodies the philosophical foundation that knowledge only has value when applied in real life.

---

## The Ontological Hierarchy

```
Life Path (lp) - THE ONE ultimate convergence
    ↑ everything flows toward
Learning Paths (lp) - sequences toward life goals
    ↑ composed of
Path Steps (ps) - curated knowledge + practice bundles
    ↑ built from
Kus (atomic knowledge units, composed into PathSteps via USES_KU)
    ↕ BIDIRECTIONAL enrichment
Supporting Domains - tasks, events, habits, entries, choices, principles
```

**Philosophy:** Everything in SKUEL ultimately flows toward your life path — the ONE ultimate vision of who you want to become.

---

## Bidirectional Relationship: Ku/PathStep ↔ Supporting Domains

**Kus and PathSteps mutually enrich Supporting Domains.** Kus are atomic knowledge units; PathSteps compose Kus into learning content via `USES_KU`/`CONTAINS_KNOWLEDGE`/`TRAINS_KU` relationships. Substance scoring tracks how knowledge is applied across both levels.

### 1. Forward Direction (Knowledge → Supporting)
- Knowledge guides what tasks to create
- Knowledge informs which events to schedule
- Knowledge shapes which habits to build
- Knowledge influences decisions/choices

### 2. Reverse Direction (Supporting → Knowledge)
- Tasks give knowledge substance (practical application)
- Events provide practice opportunities (repetition)
- Habits integrate knowledge into lifestyle (automaticity)
- Entries demonstrate metacognition (reflection)
- Choices show decision-making capacity (judgment)

**Implementation:** Event-driven architecture enables this bidirectionality without coupling.

---

## Data Flow: Where Substance Lives

Substance data flows through two layers:

### Write Path (Event-Driven)

1. Every door that writes an owner's knowledge link publishes its domain's substance event (e.g., `KnowledgeBulkAppliedInTask`) for the links its write created, through one publisher (`publish_knowledge_credit`, `core/events/knowledge_credit_publisher.py`) — see [Who credits a link](#who-credits-a-link)
2. `_event_wiring.py` subscribes events to `PsService` handlers (aliased as `ku_service`)
3. `PsService.increment_substance_metric()` delegates to `KuBackend.increment_substance()`
4. `KuBackend` atomically updates the Ku node **and fans out to connected PathStep nodes** via `(ps:PathStep)-[:USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU]->(ku)`

```
Activity Event → PsService handler → KuBackend.increment_substance()
                                        ├── UPDATE Ku node (primary)
                                        └── UPDATE connected PathStep nodes (fan-out)
```

### Read Path (Model Construction)

When Ku or PathStep models are constructed from Neo4j (`from_neo4j_node()`), the generic mapper populates substance fields from node properties. The `Curriculum` base class methods (`substance_score()`, `is_well_practiced()`, etc.) then operate on real data.

### Storage Summary

| Node Type | Substance Data | Source |
|-----------|---------------|--------|
| **Ku** | Primary — event handlers write directly | `KuBackend.increment_substance()` |
| **PathStep** | Propagated — fan-out from connected Kus | Same Cypher query, traverses USES_KU/CONTAINS_KNOWLEDGE/TRAINS_KU |

**Grain is agnostic by ruling (2026-08-21):** the `knowledge_uid` a substance
event carries may name a Ku **or** a PathStep — the write lands on whatever it
names ("I practised this lesson" is a real fact), and only a named Ku fans out.
A uid naming any other node writes nothing: the counter is shared curriculum's, so
an event carrying a request-supplied uid cannot write onto a user's Task or exercise.
See `docs/roadmap/done/substance-write-grain.md` § The closure record.

---

## Confidence: Admin-Assessed Content Certainty

`Curriculum.confidence` tracks the admin's certainty about a piece of curriculum content — how reliable, well-sourced, and pedagogically sound it is.

| Level | Meaning |
|-------|---------|
| `UNCERTAIN` | Unverified, needs review |
| `LOW` | Some basis, but gaps or contradictions |
| `MEDIUM` | Reasonable basis, standard review |
| `HIGH` | Well-sourced, peer-reviewed |
| `CERTAIN` | Authoritative, fully verified |

**Distinct from substance:** Confidence is about *content quality* (admin assessment); substance is about *knowledge application* (user behavior). A PathStep can have HIGH confidence (well-written, accurate) but LOW substance (nobody has applied it yet).

**Wiring:** Stored on the Curriculum model (`confidence: Confidence | None`), read and written by the Neo4j mapper.

---

## Substance Scoring: Weighted Ontology

**Not all practice is equal.** SKUEL weights application types by ontological significance:

| Type | Weight per Instance | Max Contribution | Rationale |
|------|-------------------|------------------|-----------|
| **Habits** | 0.10 | 0.30 (3 habits) | Lifestyle integration = highest substance |
| **Entries (reflection)** | 0.07 | 0.20 (3 reflections) | Metacognition = deep understanding |
| **Choices** | 0.07 | 0.15 (2 decisions) | Decision-making = practical wisdom |
| **Principles** | 0.07 | 0.15 (2 principles) | Value embodiment = living by knowledge |
| **Events** | 0.05 | 0.25 (5 events) | Practice = embodiment |
| **Tasks** | 0.05 | 0.25 (5 tasks) | Application = real-world use |

**Total possible substance:** 1.0 (capped — 6 channels contribute up to 1.30 raw, min(1.0) applied)

### Substance Scale

| Score Range | Classification | Meaning |
|-------------|---------------|---------|
| **0.0-0.2** | Pure theory | Read about it, no application |
| **0.3-0.5** | Applied knowledge | Tried it, some practice |
| **0.6-0.7** | Well-practiced | Regular use, developing mastery |
| **0.8-1.0** | Lifestyle-integrated | Automatic, embodied, second nature |

### Model Methods

These methods live on `PathStep` and read from its substance fields, populated via Neo4j (a LearningPath or an Exercise is never credited and holds neither the fields nor the methods):

| Method | Returns | What It Tells You |
|--------|---------|-------------------|
| `substance_score()` | `float` (0.0-1.0) | Overall substance with time decay |
| `is_theoretical_only()` | `bool` | Score < 0.2 — no real application |
| `is_well_practiced()` | `bool` | Score >= 0.7 — deeply embedded |
| `needs_more_practice()` | `bool` | Below thresholds on tasks/events/habits |
| `get_substantiation_gaps()` | `list[str]` | Which channels are missing |
| `needs_review()` | `bool` | Once-practiced knowledge decayed below 0.5 |
| `days_until_review_needed()` | `int | None` | Predicted days until decay hits 0.5 |
| `get_substantiation_summary()` | `dict` | Full breakdown for UI display |

---

## Time Decay: Spaced Repetition

**Knowledge decays without practice.** SKUEL uses exponential decay to model forgetting:

### Decay Formula

```python
# Exponential decay with 30-day half-life
weight = e^(-days_since_use / 30)

# Minimum floor: 0.2 (20% retention even after long gap)
decay_weight = max(0.2, weight)
```

### Spaced Repetition Integration

- Predicts when substance will drop below 0.5 threshold
- Alerts user to review before forgetting
- Encourages regular practice (not cramming)

**Philosophy:** Knowledge that isn't used regularly isn't really known.

### Review Schedule

Based on substance score:
- **Score >= 0.8:** Review every 60 days (mastered)
- **Score 0.6-0.79:** Review every 30 days (well-practiced)
- **Score 0.4-0.59:** Review every 14 days (developing)
- **Score < 0.4:** Review every 7 days (needs practice)

---

## YAML Authoring: Substance Relationships

**All 6 substance channels can be declared in YAML** via `connections.*` fields. The ingestion engine reads the relationship registry's `yaml_field_path` and creates Neo4j edges automatically.

### Substance Connection Fields by Domain

| Domain | YAML Field | Relationship | Substance Channel |
|--------|-----------|-------------|-------------------|
| **Task** | `connections.applies_knowledge` | `APPLIES_KNOWLEDGE` | Tasks (0.05/task, max 0.25) |
| **Habit** | `connections.reinforces_knowledge` | `REINFORCES_KNOWLEDGE` | Habits (0.10/habit, max 0.30) |
| **Event** | `connections.applies_knowledge` | `APPLIES_KNOWLEDGE` | Events (0.05/event, max 0.25) |
| **Choice** | `connections.informed_by_knowledge` | `INFORMED_BY_KNOWLEDGE` | Choices (0.07/choice, max 0.15) |
| **Principle** | `connections.grounded_in_knowledge` | `GROUNDED_IN_KNOWLEDGE` | Principles (0.07/principle, max 0.15) |
| **UserEntry** | *(entry-driven, not YAML — see below)* | `APPLIES_KNOWLEDGE` | Entries (0.07/entry, max 0.20) |

The entries channel is scoped to **grounded knowledge notes and activity notes**
(Mike's rulings 2026-07-11 and, adding activity notes, 2026-10-16) and has TWO writers,
both publishing the same `KnowledgeReflectedInEntry` event: explicit `@ku()` references
in the `EXTRACT_ACTIVITIES` pipeline (ADR-069), and vector grounding
(`EntryGroundingService`) of the entries on the pipelines `Pipeline.knowledge_grounded`
names — `knowledge` and `extract_activities`, periodic notes included, never a
`private: true` entry. The handler is writer-agnostic — same event, same credit.

The tasks channel has two writers the same way: the owner's links — `applies_knowledge_uids`
at create and at an update, the link door, a vault file — and vector grounding (`TaskGroundingService`) once the FULL tier's
embedding worker stores the task's vector (the pass covers the owner's pending tasks, so one
whose pass did not land is retried) — both publish `KnowledgeAppliedInTask`. An update
credits only the links its write created. The inferred
edge carries `inferred: true` and its `confidence`; an owner's update that names it makes
it theirs without crediting it again, and a replace of the owner's links leaves it alone.
Grounding refuses a threshold below `KnowledgeLinkConfidence.FLOOR` (`core/constants.py`),
the rich context's `min_confidence`, so every inferred link it writes is one the context reads. In CORE nothing grounds a
task, so it carries only the knowledge its owner links.

### Examples

```yaml
# Choice — informed by knowledge (creates INFORMED_BY_KNOWLEDGE edge)
type: Choice
uid: choice.2-minutes-right-now
title: Do Two Minutes Right Now
connections:
  informed_by_knowledge:
    - ku.mindfulness.breath

# Principle — grounded in knowledge (creates GROUNDED_IN_KNOWLEDGE edge)
type: Principle
uid: principle.small-steps
name: Small Steps Beat Big Bursts
connections:
  grounded_in_knowledge:
    - ku.mindfulness.breath
    - ku.mindfulness.mind-wandering

# Task — applies knowledge (creates APPLIES_KNOWLEDGE edge)
type: Task
uid: task.log-first-5-sessions
title: Log First 5 Sessions
connections:
  applies_knowledge:
    - ku.mindfulness.breath

# Habit — reinforces knowledge (creates REINFORCES_KNOWLEDGE edge)
type: Habit
uid: habit.daily-2min-breath
title: Daily 2-Minute Breath
connections:
  reinforces_knowledge:
    - ku.mindfulness.breath
```

### How It Works

1. YAML author writes `connections.{field}: [uid1, uid2]`
2. `preparer.py` flattens `connections` dict to dotted notation
3. `generate_ingestion_relationship_config()` reads `yaml_field_path` from the relationship registry
4. `bulk_upsert_backend.py` (`build_relationship_template`) generates `MERGE (n)-[:REL_TYPE]->(target)` Cypher, which reports the edges it CREATED (`IngestionResult.created_targets`)
5. Edge created in Neo4j — substance tracking is now structural
6. The sync credits each knowledge link it created (`UnifiedIngestionService._credit_created_knowledge`, both ingest doors): a first ingest credits every link it writes, a target added to the file credits that Ku, and an unchanged or `--force` re-ingest credits nothing. A pair grounding inferred that the file names becomes the file's link, not credited again. An Event file's link is credited when the event is completed (below)

**See:** `/docs/guides/YAML_AUTHORING_GUIDE.md` § Knowledge Connections for the `connections` field reference.

---

## Event-Driven Substance Updates

**All substance changes flow through domain events:**

### Publishing Events

Single-item event when exactly 1 KU is connected; bulk event when 2+. Never publish both for the same connection. One function makes that choice for tasks, habits and choices:

```python
# core/events/knowledge_credit_publisher.py — single when 1 KU, bulk when 2+, each uid once
await publish_knowledge_credit(
    self.event_bus,
    KnowledgeCreditSource(entity_type=EntityType.TASK, uid=task.uid, user_uid=task.user_uid,
                          title=task.title, priority=task.priority or "medium"),
    created_knowledge_uids,  # what the write CREATED, never what was requested
    self.logger,
)
```

The domain publishers (`TasksCoreService.publish_knowledge_applied`,
`HabitsCoreService.publish_knowledge_built`, `ChoicesCoreService._publish_knowledge_substance`)
read their model and call it; vault ingestion calls it with the file's fields.

### Who credits a link

**Every door that writes an owner's knowledge link credits the links its write CREATED** —
no edge of the type joined the pair before. It never credits a link already there, an
inferred link the owner's write promoted (grounding credited it when it inferred it), or a
refused or dangling uid. The write decides what is new: a read of the prior set in a
separate statement before the write would race with grounding.

| Door | Edge | How the write reports what it created |
|------|------|------|
| Task create (`create_task`) | `APPLIES_KNOWLEDGE` | the uids `_write_link_edges` wrote |
| Task edit (`POST /api/tasks/update`) | `APPLIES_KNOWLEDGE` | `replace_relationships` → `{key: created}` |
| Task link door (`link_task_to_knowledge`; goal task generation's subject link) | `APPLIES_KNOWLEDGE` | `write_link` → created or not |
| Habit create (`create_habit`) | `REINFORCES_KNOWLEDGE` | the uids `_write_link_edges` wrote |
| Habit link door (`POST /api/habits/link-knowledge`) | `REINFORCES_KNOWLEDGE` | `write_link` |
| Choice create (`create_choice`) | `INFORMED_BY_KNOWLEDGE` | the uids `_write_link_edges` wrote |
| Vault sync of a task, habit or choice file's knowledge field | the three above | the relationship template's `ON CREATE` marker |
| Task / entry grounding | `APPLIES_KNOWLEDGE` (inferred) | `write_applies_knowledge`'s `ON CREATE` |

**An Event's link credits nothing when it is written.** The events channel's counter
(`times_practiced_in_events`) is incremented when an event is COMPLETED, once per Ku its
`APPLIES_KNOWLEDGE` edges name (`PsPracticeService.handle_event_completed`, the app's and the
vault's completions alike). Crediting the link as well would count one event twice, and a
scheduled event nobody attended as practice. Goals and principles have no counter channel.

### Subscribing to Events

```python
# PsService subscribes and updates substance atomically
# (aliased as ku_service in _event_wiring.py)
class PsService:
    async def handle_knowledge_applied_in_task(self, event):
        await self.increment_substance_metric(
            knowledge_uid=event.knowledge_uid,
            metric='times_applied_in_tasks',
            timestamp_field='last_applied_date',
            timestamp=event.occurred_at
        )
```

### KuBackend Fan-Out

```cypher
-- Atomically updates the named node AND, when it is a Ku, its composing PathSteps
MATCH (k:Entity {uid: $knowledge_uid})
SET k.times_applied_in_tasks = COALESCE(k.times_applied_in_tasks, 0) + 1,
    k.last_applied_date = datetime($timestamp),
    k._substance_cache_timestamp = NULL
WITH k
OPTIONAL MATCH (ps:PathStep)-[:USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU]->(k)
WITH k, collect(DISTINCT ps) AS steps
FOREACH (p IN steps |
    SET p.times_applied_in_tasks = COALESCE(p.times_applied_in_tasks, 0) + 1,
        p.last_applied_date = datetime($timestamp),
        p._substance_cache_timestamp = NULL)
RETURN k.times_applied_in_tasks as new_count
```

The `collect(DISTINCT ps)` + `FOREACH` shape matters: it guarantees the
`RETURN` emits whenever the primary write landed (a former
`WHERE ps IS NOT NULL` row-filter reported `ok(0)` for landed orphan-Ku and
PathStep-targeted writes), and it credits a composing PathStep once even when
two edge types connect the pair.

### Benefits

- **Zero coupling** between domains
- **Atomic Neo4j updates** (race-condition safe)
- **Fan-out propagation** — Ku substance automatically flows to composing PathSteps
- **Full audit trail** (every application tracked)
- **Flexible weighting** (adjust philosophy without code changes)

---

## Substance Events Catalog

**Location:** `/core/events/knowledge_substance_events.py`

Each channel has a **single-item** event (exactly 1 KU connection) and a **bulk** event (2+ KU connections). Publishers dispatch based on count — never double-publish both forms for the same connection. Subscribers for both forms are wired in `_event_wiring.py`.

| Channel | Single-item event | Bulk event |
|---------|-------------------|------------|
| Task | `KnowledgeAppliedInTask` | `KnowledgeBulkAppliedInTask` |
| Event | `KnowledgePracticedInEvent` | *(always single — one per practised Ku)* |
| Habit | `KnowledgeBuiltIntoHabit` | `KnowledgeBulkBuiltIntoHabit` |
| Choice | `KnowledgeInformedChoice` | `KnowledgeBulkInformedChoice` |
| UserEntry | `KnowledgeReflectedInEntry` | *(always single — published per APPLIES_KNOWLEDGE edge write)* |

### 1. KnowledgeAppliedInTask / KnowledgeBulkAppliedInTask
- **Increments:** `times_applied_in_tasks`
- **Updates:** `last_applied_date`
- **Weight:** 0.05 per task (max 0.25)
- **Published by:** `TasksCoreService` — single when 1 KU, bulk when 2+, for the owner's links at create; `TasksService.update_task` — the same, for each Ku an update newly links (the guarded write reports which edges it created; a promoted inferred link is not one); `TasksService.link_task_to_knowledge` — single, when its write created the link (goal task generation's subject link); vault ingestion — for each link a task file's sync created; `TaskGroundingService` — single, once per genuinely NEW inferred edge (vector grounding of an embedded task, the pass entries run; never a cancelled task)

### 2. KnowledgePracticedInEvent
- **Increments:** `times_practiced_in_events`
- **Updates:** `last_practiced_date`
- **Weight:** 0.05 per event (max 0.25)
- **Published by:** `EventsService.create_event_with_context` (staged, no caller) — one per admitted `practices_knowledge_uids`, which write no edge. The counter's live writer is not this event: `PsPracticeService.handle_event_completed` increments it directly when an event is completed, for each Ku its `APPLIES_KNOWLEDGE` edges name, and then publishes `KnowledgePracticed`. An event's link is never credited when it is written ([Who credits a link](#who-credits-a-link))

### 3. KnowledgeBuiltIntoHabit / KnowledgeBulkBuiltIntoHabit
- **Increments:** `times_built_into_habits`
- **Updates:** `last_built_into_habit_date`
- **Weight:** 0.10 per habit (max 0.30) — HIGHEST weight
- **Published by:** `HabitsCoreService.publish_knowledge_built` — single when 1 KU, bulk when 2+, for the owner's links at create and for a link the link door (`POST /api/habits/link-knowledge`) created; vault ingestion — for each link a habit file's sync created
- **Rationale:** Habits represent lifestyle integration = deepest form of applied knowledge

### 4. KnowledgeInformedChoice / KnowledgeBulkInformedChoice
- **Increments:** `choices_informed_count`
- **Updates:** `last_choice_informed_date`
- **Weight:** 0.07 per choice (max 0.15)
- **Published by:** `ChoicesCoreService` — single when 1 KU, bulk when 2+, at create; vault ingestion — for each link a choice file's sync created
- **Rationale:** Applying knowledge to real decisions demonstrates practical wisdom

### 5. KnowledgeReflectedInEntry
- **Increments:** `times_reflected_in_entries`
- **Updates:** `last_reflected_date`
- **Weight:** 0.07 per entry (max 0.20)
- **Published by:** TWO writers, one event, writer-agnostic handler:
  - `UserEntryProcessingService` — once per NEW
    `(UserEntry)-[:APPLIES_KNOWLEDGE]->(Ku|PathStep)` edge from an explicit `@ku()`
    or `@link(ku:…|ps:…)` reference in the `EXTRACT_ACTIVITIES` pipeline (ADR-069).
    `UserEntryService.link_applied_knowledge` admits each far end first: a
    published Ku or PathStep. Any other reference — another user's node, a draft,
    a uid naming nothing — writes no edge, publishes nothing, and is one
    `link_errors` line, the same whichever it was. The write
    (`UserEntryBackend.write_applied_knowledge`) reports whether it created the
    edge, under the entry's write-lock; an edge that already stood is not credited
    again, and an inferred edge the owner now names loses its inference stamp
    (`inferred`, `confidence`, `grounded_at`) and reads as explicit. A pair the owner
    once removed (`grounding_rejected_ku_uids`) is linked again without a second
    credit — it was credited when first made. The text is where the owner unnames
    knowledge: on the next extraction, a link they named whose reference is gone
    from the text (`named_knowledge_uids` reads every line, parsed or not) is retracted and recorded in `grounding_rejected_ku_uids`
    (`UserEntryService.retract_unnamed_knowledge`); an inferred edge is not the
    text's to retract
  - `EntryGroundingService` — once per genuinely NEW inferred edge
    (`inferred: true`, `confidence: <similarity>`, `grounded_at`) written by the
    vector grounding pass over non-private `knowledge` and `extract_activities` entries
    (knowledge/ and je_pro/ notes; activity notes, periodic notes included), to published
    Kus only, run after a personal-vault sync. Existing edges never re-publish, and a
    pair the owner removed (`grounding_rejected_ku_uids`) is refused under the
    entry's write-lock, so it is never re-made; removals via the grounding remove
    route are calibration data for the threshold. A note that opts out — the
    re-sync that turns it `private: true` or moves it off the grounded pipelines
    (`UserEntryBackend.upsert`) — loses every inferred edge, each recorded in
    `grounding_rejected_ku_uids` the same way, so opting back in never re-links or
    re-credits the pair; the links its owner named stay
  - **Credited once per entry and knowledge, whichever writer came first.** Both
    writers take the entry's write-lock before deciding whether the edge is new,
    so of two racing on one pair exactly one creates it and publishes. A removal
    never takes a credit back.
- **Rationale:** Written reflection is metacognition — consciously processing the knowledge

---

## Per-User Substance

**Global vs. Personal:** While global substance tracks how knowledge is applied across all users, **per-user substance** answers "How am I personally using this knowledge?"

### The weight table lives in exactly one place

`core/services/knowledge/user_substance.py` — `USER_SUBSTANCE_CHANNELS`. It was written out by hand in `KuIntelligenceService` and `PsIntelligenceService` until August 2026, and the Layer-0 analytics metric was about to become a third copy. Callers own their presentation (bands, prompts, status lines); they do not own the arithmetic. `tests/unit/test_user_substance_weights.py` pins the table against the numbers published above and against the `UserContext` field names it reads.

### Personal is not "global, filtered"

Three differences are deliberate and must not be reconciled by making the two agree:

| | Global (`PathStep.substance_score()`) | Personal (`user_substance.py`) |
|---|---|---|
| **Source** | counters on the shared node, written by `KuBackend.increment_substance` with **no `user_uid`** | the six `UserContext` activity→knowledge maps, which are by construction one learner's |
| **Channels** | 5 — there is no principles counter | 6 — principles (`GROUNDED_IN_KNOWLEDGE`) counts |
| **Time decay** | exponential, 30-day half-life, per-channel `last_*_date` | **none** — the channel maps carry uids and no timestamps, so a personal decay curve is not computable from this input. The score is cumulative, provided the maps come from the unwindowed source (see below). |

Deriving a personal decay clock from engagement-edge timestamps would time a *different event*: opening a step is not applying it.

### Two sources, one calculation

The scoring functions take the six maps; they do not fetch them. **Where the maps come from decides what the score means**, and there are two sources with different temporal semantics:

| Source | Window | Use for |
|---|---|---|
| `CrossDomainBackendOperations.get_user_knowledge_channels` | **none** — every activity, any age, any status | the **cumulative** figure: "how substantiated is this for me" (the Layer-0 weekly metric) |
| `UserContext`'s six fields (`channel_maps_from_context`) | the MEGA-QUERY's planning window | a detail page answering "how am I applying this *lately*" |

The context's copies are built for **planning**, so they admit a row only if it is currently open or was touched inside the window — and **unevenly**: an ACTIVE habit is admitted at any age, while an event outside the window vanishes entirely. There is no single sentence describing what a score over that mixture means, which is why the cumulative path does not use it.

⚠ **Two silent-zero traps on the context path.** The six maps are populated **only** by `UserContextBuilder.build_rich` (`populate_graph_sourced_fields` + `populate_entry_knowledge_applied`); the standard `build` / `get_user_context` leaves them empty. And an empty map does not raise — it scores every entity a confident **0.0**. Any caller passing a context to `calculate_user_substance` must therefore use `get_rich_unified_context`.

Both sources bridge PathStep targets to the Kus they compose over the **canonical triple** `USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU` — the same three edges the substance write fan-out uses. The MEGA-QUERY rollups listed only two of the three until 2026-08-12, so knowledge reachable from a step only over `CONTAINS_KNOWLEDGE` sat in the denominator and never the numerator.

### Doors

```
GET /explore/ps/{uid}/applied         → PsIntelligenceService.calculate_user_substance (HTML: "How you've applied this")
GET /api/path-steps/my-context        → the same reading as JSON
```

Requires authentication. Returns personalized substance data for the current user.
`KuIntelligenceService.calculate_user_substance` has no door of its own: it is the system side of the Knowledge check-in (`assess_mastery_dual_track`).

### Per-User Calculation

Uses the same weighted scoring, but only counts THIS user's applications:

```python
from core.services.knowledge.user_substance import (
    SUBSTANCE_ACTIVITY_TYPES, build_substance_index, channel_maps_from_rows, user_substance_score,
)

# Cumulative: the unwindowed source
rows = (await cross_domain_backend.get_user_knowledge_channels(
    user_uid, list(SUBSTANCE_ACTIVITY_TYPES))).value
index = build_substance_index(channel_maps_from_rows(rows))

# Or, for a detail page that already holds a RICH context (window-bounded):
#   index = build_substance_index_from_context(rich_user_context)

score = user_substance_score(ku_uid, index)   # weights + per-channel caps, total capped at 1.0
```

Weights per instance and per-channel caps are the table at the top of this document. Counting is **per activity**: an activity that names the same Ku twice is one application of it.

### A PathStep's personal substance

A PathStep has no channels of its own — activities link to Kus. Its personal substance is the **mean** of the per-Ku scores over the Kus it teaches (`USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU` — the same triple the global write fan-out traverses). A step teaching no Ku scores **0.0**, not undefined.

### Status Messages

| User Score | Status |
|------------|--------|
| 0.8+ | "Mastered! Consider teaching others." |
| 0.7-0.79 | "Well practiced! Keep it up." |
| 0.5-0.69 | "Solid foundation. Practice more to deepen mastery." |
| 0.3-0.49 | "Applied but not yet integrated. Build habits." |
| 0.01-0.29 | "Theoretical knowledge. Apply in projects." |
| 0.0 | "Pure theory. Create tasks and practice." |

### Ruling: what the weekly summary reports for an engaged-but-unapplied step (2026-08-12)

`AnalyticsMetricsService.calculate_knowledge_metrics` selects the path steps a learner engaged with in the window, then scores each one **per-learner**. A learner routinely marks a step in progress and never carries it into a task, habit, event, entry, choice or principle. The ruling for that step:

**It scores 0.0, it lands in `theoretical_knowledge`, and it stays in the denominator.**

Why, positively — 0.0 is not a missing value here. `theoretical_knowledge` is defined as *read about it, no application*, which is precisely and completely what has happened. The alternatives were considered and rejected:

- **Excluding unapplied steps from the average** would make `avg_substance_score` *rise* as a learner takes up more material without applying it. The metric exists to say "applied knowledge, not pure theory"; an average that rewards unapplied uptake inverts it.
- **Falling back to the node's global counters** for steps with no personal activity is the contamination itself, reintroduced as a special case — and it would be worst exactly where it is most misleading, on the material the learner has done least with.

**Consequence, stated up front:** the band distribution shifts hard toward `theoretical_knowledge` and `avg_substance_score` drops, on every instance with more than one learner and on single-learner instances too (global counters pool activity across *all* Kus of a step's composition, personal scoring averages over them). This is a corrected reading, not a regression — but a stored historical report generated before 2026-08-12 is on the old basis and is not comparable to one generated after.

**`review_recommendations` under this ruling — the key `decay_warnings` was RENAMED, not reused.** With no personal clock there is nothing to predict, so the old name promised something the data cannot carry, and its `days_until_review` field is gone rather than pinned at `0`: a constant field carries no information and reads as a real due-date to any consumer. Keeping the name over incompatible semantics would have been a legacy path preserved, which One Path Forward does not allow. The new key lists the engaged steps whose *personal* substance is under the 0.5 review threshold — the threshold `PathStep.needs_review()` uses — sorted least-substantiated first, capped at 10, so the cap keeps the ten that most need work.

### UserContext Knowledge Fields

All 6 channels tracked:
- `task_knowledge_applied` - Tasks applying KU (the owner's links plus inferred grounding edges; `min_confidence` applies to the inferred `confidence`, as for entries)
- `habit_knowledge_applied` - Habits reinforcing KU
- `event_knowledge_applied` - Events practicing KU
- `choice_knowledge_informed` - Choices informed by KU
- `principle_knowledge_grounded` - Principles grounded in KU
- `entry_knowledge_applied` - UserEntries reflecting on KU (explicit `@ku()` refs via EXTRACT_ACTIVITIES ADR-069, plus inferred grounding edges; the MEGA-QUERY's `min_confidence` filter applies to the inferred `confidence` property)

---

## Life Path Alignment

**Everything flows toward the life path.** UserContext tracks alignment:

- Your life path represents who you want to **BECOME**
- Alignment measures how much you're **LIVING** that vision
- High alignment (0.8+) = knowledge is embodied in daily life
- Low alignment (<0.3) = knowledge is theoretical, not practiced

### Ruling: what alignment measures, and over what (2026-08-12)

`AnalyticsLifePathService.calculate_life_path_alignment` had the same
corpus-global contamination the Layer-0 metric did — `PathStep.substance_score()`
under a per-user heading — plus a selection with no learner scoping at all. Both
halves were ruled on together.

**Magnitudes: per-learner, from the unwindowed source.** Every score comes from
`PsService.get_user_substance_breakdowns` over
`CrossDomainBackendOperations.get_user_knowledge_channels`, exactly as the weekly
metric does. Not from a `UserContext`: alignment is cumulative — a habit built
eight months ago that reinforces life-path knowledge is still substantiating it —
and the context's maps are bounded by the MEGA-QUERY's planning window, unevenly.

**Selection: the WHOLE designated path, not the engaged part.** The path's
composition (`HAS_STEP`) is the denominator. A step the learner has never opened
scores 0.0, bands as `theoretical_knowledge`, and stays in it.

Why, positively — alignment asks *"how much of who I want to become am I
living?"*, and the answer has to be measured against the whole of who they said
they wanted to become. Scoping to the engaged part would make alignment **rise**
as a learner ignores most of their path, which is the same inversion this
document rejects one level down for an engaged-but-unapplied step. One principle,
stated once: **the denominator is what you committed to, not what you touched.**

The weekly metric's selection is engagement-scoped because it asks a different
question — how the learner did with what they took up *this week*. A life path
has no window; it is a standing declaration.

**`domain_contributions` is the six channels, per learner.** It used to read a
`substance_by_type` attribute that exists nowhere in the codebase, so it emitted
five zeros — and stuffed `user_uid` into the `dict[str, float]` it returned,
which the recommender then compared `< 0.1`, raising `TypeError` on any
non-empty selection. It now sums each step's per-channel substance across the
path and normalises to proportions.

Normalisation is against the **breakdown's own total**, never the summed step
scores: the six channels contribute up to 1.30 raw per Ku while
`user_substance_score` caps each at 1.0, so the parts legitimately total more
than the whole. The cap belongs to the score; proportions describe the uncapped
decomposition. `StepSubstance` carries both, computed in one pass, so they cannot
come from separately-edited arithmetic.

**Consequence, stated up front:** this metric previously returned a constant. The
designation was read off a *standard* `UserContext`, whose `life_path_uid` is
populated only by `build_rich`, so every user took the "No Life Path designated
yet" branch — and behind that sat four more silent failures (a G6 raise on the
designated node, a composition read against a node property carried by no node, a
Ku uid fetched through a `:PathStep`-labelled backend, and the `TypeError`
above). Any stored alignment score or `ALIGNMENT_SNAPSHOT` predating 2026-08-12
is on that basis and is not comparable to one recorded after.

**Reading a designated life path.** Designation is the `ULTIMATE_PATH` edge and
nothing else — the node keeps its `:LearningPath` label and its `'learning_path'`
entity_type — so `LpService.get` reads a designated path normally. It used to flip
`entity_type` **in place**, which tripped `LearningPath`'s honest-leaf-identity
guard (G6) on exactly the paths a caller meant to read; see
`docs/technical_debt/LIFEPATH_ALIGNMENT_DEBT.md` item 2.
`LifePathService.get_life_path_composition` remains the read for a path *and* its
ordered steps in one pass.

### Ruling: the five-dimension metric reads the table too (2026-08-12)

`LifePathAlignmentService.calculate_alignment` — a **separate** metric from the
one above, five weighted dimensions rather than a substance mean — spelled its
own substance weights inside Cypher: `0.6 * mastery + 0.05/task + 0.10/habit`.
That was the **third** hand-copy of this table, and it had already drifted:

- **Four of the six channels were missing.** Events, entries, choices and
  principles never appeared, so applying life-path knowledge through them was
  worth nothing.
- **No per-channel caps.** Ten tasks on one Ku scored 0.50 where the table caps
  tasks at 0.25.
- **Habits were read over `APPLIES_KNOWLEDGE`**, which no habit writer emits, so
  the heaviest channel was worth 0.0 — and the activity dimension *inverted*.

**The weights do not live in Cypher.** The backend returns per-Ku mastery and
raw counts; `LifePathAlignmentService` scores them, taking substance from
`user_substance_score` over `get_user_knowledge_channels` — the same unwindowed
source, the same table, the same caps as the metric above. What stays in the
service is the part that belongs to *this* metric and not to the table: the
0.6 mastery share, the five dimension weights, and the momentum bands.

**A level with no evidence scores 0.0.** The four level dimensions (knowledge,
activity, goal, principle) used a `CASE WHEN total = 0 THEN 0.5` neutral
default, and that default is what made the inversion *possible* — it gave an
inactive learner a score to fall from. Momentum keeps a neutral 0.5: it measures
a rate of change, where "no data" genuinely means "no trend" rather than "no
progress". Any stored `ULTIMATE_PATH.alignment_score` predating 2026-08-12 is on
the old basis and is not comparable to one recorded after.

**Three metrics share the name "life path alignment"**, and no two share code:
this one, `AnalyticsLifePathService.calculate_life_path_alignment` (above), and
`core/services/user/intelligence/life_path_intelligence.py`, an in-memory
calculator over `RichUserContext` that reuses the same five dimension names and
25/25/20/15/15 weights but scores them from learning-goal prerequisites. Check
which one a caller means before comparing numbers. `/lifepath/alignment` shows the
first two together and only one as alignment: the five-dimension score is its
figure, and this section's metric appears as its steps' `SubstanceBand` counts and
channel shares, never as a second percentage.

---

## Implementation Files

| Component | Location | Purpose |
|-----------|----------|---------|
| **Substance Fields** | `/core/models/pathways/path_step.py` | Substance fields + methods on `PathStep` (the GLOBAL figure); their names in `/core/models/curriculum.py` (`SUBSTANCE_COUNTERS`, `SUBSTANCE_TIMESTAMPS`), which a Ku registers as node state |
| **Decay Algorithm** | `/core/models/pathways/path_step.py` | Exponential decay, spaced repetition (global only — see Per-User Substance) |
| **Per-User Weight Table** | `/core/services/knowledge/user_substance.py` | THE six-channel table + pure scoring; read by both intelligence services, the Layer-0 metric, and BOTH graph-backed life-path alignment metrics |
| **Five-Dimension Alignment** | `/core/services/lifepath/lifepath_alignment_service.py` | Owns all five dimensions' scoring policy — ratios, weights, momentum bands, the no-data rule. The backend returns counts and mastery only |
| **Life Path Composition** | `/adapters/persistence/neo4j/lifepath_backend.py` | `get_life_path_composition()` — HAS_STEP traversal, keyed on `entity_type` (a designated path keeps its `:LearningPath` label) |
| **Domain Events** | `/core/events/knowledge_substance_events.py` | 9 substance events (5 channels; task/habit/choice also have bulk forms) |
| **Event Handlers** | `/core/services/ps_service.py` | `PsService.increment_substance_metric()` |
| **Backend Write** | `/adapters/persistence/neo4j/backends/curriculum_backends.py` | `KuBackend.increment_substance()` + PathStep fan-out |
| **Event Wiring** | `/services_bootstrap/_event_wiring.py` | Subscribe PsService to substance events |
| **Life Path Fields** | `/core/services/user/unified_user_context.py` | Life alignment tracking |
| **Confidence Enum** | `/core/models/enums/activity_enums.py` | `Confidence` enum (UNCERTAIN → CERTAIN) |

---

## Design Decisions

### Why bidirectional?
- Knowledge without practice = pure theory (useless)
- Practice without knowledge = trial and error (inefficient)
- Bidirectional = theory + practice = applied knowledge

### Why weighted scoring?
- Not all practice demonstrates equal understanding
- Habits > Entries > Tasks reflects ontological hierarchy
- Lifestyle integration > metacognition > application

### Why time decay?
- Models real forgetting curves (Ebbinghaus)
- Encourages spaced repetition (proven learning science)
- Knowledge you don't use regularly isn't truly mastered

### Why event-driven?
- Zero coupling between KU and supporting domains
- Atomic updates prevent race conditions
- Full audit trail for analytics
- Easy to add new substance types (extensible)

### Why fan-out from Ku to PathStep?
- Substance data originates at Ku (the atom events reference)
- PathStep composes Kus — its substance is the aggregate of its Kus' substance
- Fan-out ensures PathStep models read real data via the generic Neo4j mapper
- Single atomic Cypher query handles both layers

### Why life path convergence?
- Users need ONE ultimate goal (prevent diffusion)
- Life path represents who you want to BECOME
- All learning should flow toward that vision
- Alignment score measures embodiment, not completion

---

**Last Updated:** August 12, 2026
**Status:** Active — the Layer-0 knowledge metric reports PER-LEARNER magnitudes; the per-user weight table is consolidated in `core/services/knowledge/user_substance.py`
