---
updated: 2026-12-24
related_skills:
- python
- pydantic
---

# Model Architecture
*Last updated: 2026-12-21*

> **Core Principle:** "Pydantic at the edges, pure Python at the core"

`core/models/` holds 194 files in 37 directories. Every stored thing has one declaration, its frozen dataclass. Pydantic validates a request at the edge, the frozen model is what the core works with, and the Neo4j mapper is the one reader and writer between a model and a node ([ADR-092](../decisions/ADR-092-one-model-one-reader.md)); the stored models with a reader of their own are named under [Stored Models Outside `Entity`](#stored-models-outside-entity).

---

## Two Kinds of Model

| Kind | Type | Mutability | Purpose | Example |
|------|------|------------|---------|---------|
| **Edge** | Pydantic BaseModel | N/A | Request validation | `TaskCreateRequest` |
| **Core** | Frozen dataclass | Immutable | The stored thing and its rules | `Task` |

**Data flow:**

```
HTTP  →  Pydantic request  →  frozen model  →  mapper  →  node
node  →  mapper  →  frozen model  →  JSON boundary  →  HTTP
```

A create builds the frozen model from the validated request; an update goes from the request to a patch of the fields it changes, through its `*UpdateIntent` where the request has one ([ADR-066](../decisions/ADR-066-typed-update-intents.md)), or as `RawChanges` where it has none. A backend reads a node into its model with `from_neo4j_node` and writes one with `to_neo4j_node` or `to_neo4j_patch` (`adapters/persistence/neo4j/neo4j_mapper.py`), so `core/` never receives a node's property map. `jsonable_content` (`adapters/inbound/boundary.py`) is the JSON boundary. What the mapper holds (a stored value its field cannot read fails the read; a value a read would refuse is never stored) is in [MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md](../patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md).

**Concrete example (Task):**

```python
# Edge (core/models/task/task_request.py)
class TaskCreateRequest(BaseModel):
    title: str                    # Pydantic validates non-empty
    priority: Priority | None     # Enum auto-validated

# Core (core/models/task/task.py)
@dataclass(frozen=True, kw_only=True)
class Task(UserOwnedEntity, entity_type=EntityType.TASK):
    # __init_subclass__ derives the entity_type default; Entity.__post_init__ rejects mismatches
```

One DTO is left: `InvoiceDTO` (`core/models/finance/invoice.py`), which leaves with the invoice module when invoicing moves to ChargeKeep (ADR-092 D7). No new DTO is added.

---

## Class Hierarchy

### What an Entity is

An Entity is a thing a user or the curriculum authors, or a record made for a user (a report, an interaction). It has a type, a status and a visibility, and it is stored as an `:Entity` node with its type's label. A Ku is one of the 25 types: an Activity reaches knowledge through graph edges, not by being a kind of it ([ADR-046](../decisions/ADR-046-activity-domains-not-ku-subtypes.md)). A User owns Entities, a Group is a set of users, and an Askesis record is a user's settings: each has a frozen model of its own and is no Entity ([ADR-092](../decisions/ADR-092-one-model-one-reader.md)).

### Domain Models (Frozen Dataclasses)

```
Entity (11 fields: uid, title, entity_type, domain, description, status, visibility,
│       tags, created_at, updated_at, metadata. A node's vector is node state, not a
│       field: no model holds it. A body, a summary, a word count, who wrote a thing and
│       what it was made from are fields of the types that hold one: see below)
│
├── UserOwnedEntity (+user_uid, +priority; visibility defaults to PRIVATE)
│   ├── Task ──────────── + due_date, scheduled_date, completion_date, duration_minutes, …
│   ├── Goal ──────────── + goal_type, timeframe, measurement_type, target_date, milestones, …
│   ├── Habit ─────────── + polarity, habit_category, habit_difficulty, current_streak, …
│   ├── Event ─────────── + event_date, start_time, end_time, event_type, location, …
│   ├── Choice ────────── + choice_type, options, decision_context, decision_rationale, …
│   ├── Principle ─────── + statement, principle_category, principle_source, strength, …
│   ├── UserEntry ─────── + pipeline, modality, private, file_path, processed_content, …
│   ├── EntryReport ───── + processed_content, subject_uid, assessment_outcome, report_file_path, …
│   ├── ActivityReport ── + processor_type, subject_uid, time_period, period_start, period_end, …
│   ├── LifePath ──────── + life_path_uid, alignment_score, alignment_level, vision_statement, …
│   ├── Interaction ───── + interaction_type, target_uid, source_entity_uid, result_status, …
│   ├── FormSubmission ── + form_template_uid, form_data, processed_content, template_schema_hash
│   └── RevisedExercise ─ + revision_number, original_exercise_uid, student_uid, instructions, …
│
├── Curriculum (+12 fields: confidence, complexity, learning_level, sel_category,
│   │           publication_state, quality_score, learning_objectives, …)
│   ├── PathStep ──────── + intent, knowledge_uids, learning_path_uid, sequence, step_difficulty,
│   │                       the substance counters, …
│   ├── LearningPath ──── + path_type, outcomes, checkpoint_week_intervals, estimated_hours
│   └── Exercise ──────── + scope, instructions, form_schema, expected_modality, scoring_rubric, …
│
├── Ku ────────────────── + aliases, nous, nous_subtopic, sel_category, complexity, publication_state
├── TaskTemplate, GoalTemplate, HabitTemplate, EventTemplate, ChoiceTemplate, PrincipleTemplate
│                          (each + the fields of the activity it spawns, its dates as offsets)
├── FormTemplate ──────── + form_schema, instructions
└── Resource ──────────── + source_url, author, publisher, publication_year, isbn, media_type, …
```

Every concrete leaf model declares its `entity_type` once on its class header (`class Task(UserOwnedEntity, entity_type=EntityType.TASK):`). `Entity.__init_subclass__` derives the `entity_type` field default and registers the class in `ENTITY_TYPE_CLASS_MAP` (`declare_leaf_entity_type`, `core/models/entity_type_declaration.py`); an `entity_type` declared in a subclass body, or a type another class already holds, is refused at class creation (`TypeError`). `Entity.__post_init__()` **raises `ValueError`** when a leaf is given any other type: another type, or a value that only equals its own (`EntityType` is a `StrEnum`, so the string `"task"` equals `EntityType.TASK`; the check is by identity). A read never reaches that check: the mapper reads a leaf's stored `entity_type` as its own type or refuses it, naming the field (`UnreadableStoredValueError`), so a node stored with another type fails its read instead of being silently corrected. Nothing assigns `entity_type` after construction (`tests/unit/models/test_entity_type_integrity.py`). `Entity`, `UserOwnedEntity` and `Curriculum` name no type: they register nothing and have no default. One built with no `entity_type` is refused (`TypeError`), and holds whichever member it is given. No production code writes `Entity(...)`; a backend whose class is `Entity` (the cross-activity read backend, `SharingBackend`) has the mapper build one from a node, holding the node's stored type, and a node that stores none is refused there, naming the field (`UnreadableStoredValueError`). The declaration sits under `if TYPE_CHECKING:` with a default no code evaluates, because a type checker cannot see the default a class header sets and would otherwise ask every `Task(...)` for `entity_type=`. The entity_type drives:
- **Status validation:** `EntityType.TASK.valid_statuses()` → which statuses a Task can have
- **Default status:** `EntityType.HABIT.default_status()` → `ACTIVE` (not DRAFT)
- **Neo4j labels:** `NeoLabel.from_entity_type(EntityType.TASK)` → `:Entity:Task`

### Frozen Dataclass Defaults

A default is a plain default or a `default_factory`. `field(default_factory=...)` works on a frozen dataclass: the generated `__init__` calls the factory for every instance. `Entity` declares `created_at`, `updated_at` and `metadata` that way, and `tags` as an immutable `()`.

`created_at` and `updated_at` are stamped at a create and required on a read. Their factory is what a model constructed for a create holds, so a create needs no stamp passed to it. A stored node holds both: the mapper answers no "now" for a node that lacks one, it refuses the node (`UnreadableStoredValueError`), and the stored-value census names it. The field says so itself, with `STAMPED_AT_CREATE_META` (`core/models/field_storage.py`). Properties no node holds yet, a vault file prepared for its first write, are read through `with_create_stamps`, which sets what the create will.

One field cannot: `status`, whose default depends on another field (`self.entity_type.default_status()`). It is declared `None` with a `# type: ignore[assignment]`, and `Entity.__post_init__` fills it through `object.__setattr__`, the one write a frozen instance allows, during initialization. MyPy cannot see that `__post_init__` replaces the `None` before anything reads it, hence the ignore. Use that shape only for a default that depends on another field. A subclass's own default needs no sentinel: `Entity` declares `visibility: Visibility = Visibility.PUBLIC`, and `UserOwnedEntity` declares `visibility: Visibility = Visibility.PRIVATE` on its class.

`Entity.__post_init__` also takes its own copy of the plain nested data a model is built with (`copy_plain_data`, `core/models/declared_types.py`), so a caller's later edit cannot reach the model, and it holds `metadata` as a read-only `MappingProxyType`.

### The category (`domain`)

`Entity.domain` is the category of an entity: what it is about. It is one of the subject areas (`Domain.subject_areas()`: tech, health, personal, spiritual and the rest) or `None`. An entity nobody categorised holds none and stores no `domain` property; a grouping by category files it under `NO_CATEGORY_LABEL`. The system members of `Domain` (knowledge, tasks, goals, …) name a kind of entity, never a category: `EntityType.kind_domain()` answers those.

A Goal and a Choice take a category at their doors. Their request fields are typed `Category` (`core/models/request_base.py`), which refuses a system domain with a 400, and their forms offer "No category" and the subject areas (`category_select`, `ui/patterns/activity_form_helper.py`). A vault file authors `domain:` on any type, and the vault door refuses a system domain against its field (`validate_entity_data`). On an edit form a stored value that is no category stays selected and labelled, so a save is refused with the list and never clears it unasked.

### The body, the summary and the word count

Three fields belong to the types that hold one, and to no other:

| Field | Declared on | What it holds |
|-------|-------------|---------------|
| `content` | `UserEntry`, `Resource` | The text a person wrote or uploaded; the body of a resource's vault file. A PathStep's or a Ku's body is not on the model: the sync moves it into the node's content chunks (`UniversalNeo4jBackend.get_content` reads it back). |
| `summary` | `LearningPath` | A short account of the path, as its vault file authors it. |
| `word_count` | `UserEntry`, `PathStep`, `Ku` | The words of an entry's `content`, counted when the entry is built; the words of a step's or a Ku's body, counted by the sync as it moves the body out. |

A report's text is its `processed_content`. A vault file that authors one of the three on a type that does not declare it is refused against that field, as any key naming no field is. Every type's `get_summary()` and `explain_existence()` read only fields the type holds.

### The substance counters

The five credit counters (`times_applied_in_tasks`, `times_practiced_in_events`,
`times_built_into_habits`, `times_reflected_in_entries`, `choices_informed_count`) and the
stamp of each one's latest credit are fields of `PathStep`, with the methods that read them
(`substance_score()`, `needs_review()`, `get_substantiation_summary()`, …). A Ku carries the
same ten as node state: its backend's Cypher writes and reads them, and no model holds them.
A credit lands on a Ku or a PathStep and on no other node, so `LearningPath` and `Exercise`
declare none. The names are `SUBSTANCE_COUNTERS` and `SUBSTANCE_TIMESTAMPS`
(`core/models/curriculum.py`). No production code reads the per-node figure today: see
[the staged counter arm](../roadmap/per-node-substance-counters.md).

### Who wrote it, and what it was made from

| Field | Declared on | What it holds |
|-------|-------------|---------------|
| `created_by` | `UserEntry`, `FormSubmission`, `ActivityReport`, `EntryReport`, `RevisedExercise`, `LearningPath` | Who wrote the thing, stamped by its writer: an entry's or a submission's owner; the teacher who wrote a report or a revision (`None` on an AI report); the admin who wrote a report its subject owns (the report page's "From <name>"); on a path, what its vault file authors. Who shared a thing is its owner (`user_uid`), not this field. |
| `parent_entity_uid` | `RevisedExercise` | The report the revision answers, as its `report_uid` and its `RESPONDS_TO_REPORT` edge also say. |

`EntityType.is_derived()` is a trait of a type, not a field of a model.

### Stored Models Outside `Entity`

`User`, `Group`, `Askesis`, `HabitCompletion`, `PrincipleReflection`, `UserProgress` and `Transcription` are stored models that are not entities, and they follow the same rule: one frozen model, read and written by the mapper (ADR-092 D6). Each satisfies `DomainModelProtocol` (`core/models/protocols/domain_model_protocol.py`: a `uid` and the two timestamps, which `UserProgress` aliases to its `tracked_at`), the bound of `UniversalNeo4jBackend[T]` and `BaseService`. Other nodes that are not entities have readers of their own, which ADR-092 left unruled (its § Not ruled by this ADR names insights, ingestion history, conversation turns and content chunks): `DeviceBackend`, for one, answers a row of a device's fields, from which `DeviceService` builds its `Device`, and the insight backend builds each `PersistedInsight` with its `from_dict`. `User`, `Group` and `Askesis` are not entities: no `:Entity` label and no `EntityType`. A group's owner is the teacher its `owner_uid` names, held as `(teacher)-[:OWNS]->(group)`; an `Askesis` carries a `user_uid`, which its create writes as the `(User)-[:OWNS]->` edge, as it does for an owned entity (`_CrudMixin._create_node`). `User` is the identity every owned entity points at; `UserBackend` (`adapters/persistence/neo4j/user_backend.py`) reads and writes it through the mapper, and a user's rich state is `UserContext`'s.

### Enum Fields and Updates

A field whose name `ENUM_FIELD_TYPES` (`core/models/enum_field_registry.py`) registers is annotated with the registry's enum on every `Entity` subclass, so the mapper, which reads an enum field by its annotation, reads it as that enum (`tests/unit/models/test_enum_named_fields.py`). A stored model outside `Entity` keeps its own vocabulary: `UserProgress.status` is a string, `Transcription.status` a `TranscriptionStatus`. An update is a patch of the fields it changes, a `*UpdateIntent` or a `RawChanges`, written by `backend.update`, or by `update_with_status_guard` when it carries a status; a model is never changed and written back whole (ADR-066, ADR-087).

---

## Directory Layout

### Per-Domain Pattern

Each domain follows a consistent file structure:

```
core/models/{domain}/
├── {domain}.py                 # Frozen dataclass (the core model)
├── {domain}_request.py         # Pydantic requests (the edge)
├── {domain}_update_intent.py   # The typed update patch (the six Activity Domains)
└── __init__.py                 # Re-exports
```

### Domain Directories

| Directory | Models | Category | Notes |
|-----------|--------|----------|-------|
| `task/` | Task + requests | Activity | + TaskIntelligence |
| `goal/` | Goal + requests | Activity | + Milestone sub-model |
| `habit/` | Habit + requests | Activity | + HabitCompletion sub-entity, HabitIntelligence |
| `event/` | Event + requests | Activity | + calendar_models.py |
| `choice/` | Choice + requests | Activity | + ChoiceOption sub-model |
| `principle/` | Principle + requests | Activity | + Reflection sub-entity, PrincipleIntelligence |
| `exercises/` | Exercise, RevisedExercise + requests | Curriculum | Exercise and revision models |
| `pathways/` | PathStep, LearningPath, Mastery, LpPosition, LearningProgress + requests | Curriculum | LP/PS pathway models (PathStep IS the curriculum content entity) |
| `lesson_content/` | CurriculumContent, ContentChunk, ContentMetadata | Curriculum | PathStep body storage + RAG chunking |
| `ku/` | Ku | Curriculum | Atomic knowledge units |
| `resource/` | Resource | Shared | Curated content (books, talks) |
| `user_entry/` | UserEntry + requests | User Entry | |
| `report/` | ActivityReport, EntryReport | Report | ActivityReport: no file fields; EntryReport: tied to submission via subject_uid |
| `life_path/` | LifePath | Destination | |
| `group/` | Group + request | Organizational | Teacher-student classes (ADR-040) |
| `finance/` | InvoicePure + InvoiceDTO + requests (`invoice.py`) | Finance | The one DTO left (ADR-092 D7); bookkeeping is a Firefly III sidecar (ADR-052) |
| `user/` | User + requests | Cross-cutting | + UserLearningIntelligence, ConversationSession |
| `askesis/` | Askesis + requests | Cross-cutting | AI tutor state |

### Root-Level Files

| File | Purpose |
|------|---------|
| `entity.py` | Base frozen dataclass — all 25 EntityType models extend this |
| `user_owned_entity.py` | Intermediate class adding user_uid, priority |
| `entity_type_declaration.py` | The class-header `entity_type=` declaration `Entity` holds its subclasses to (`declare_leaf_entity_type`) |
| `entity_types.py` | `ENTITY_TYPE_CLASS_MAP` dispatcher + `ActivityEntity`, `CurriculumEntity`, `ReportEntity` aliases |
| `field_storage.py` | Per-field `FieldStorage` roles (`STORED`, `CREATE_INPUT`, `PROJECTION`, `EDGE_CARRIER`) read by `Neo4jGenericMapper` |
| `entity_requests.py` | Cross-domain Pydantic requests (progress reports and their annotations, activity feedback, admin account actions, insight dismissal, hierarchy and cross-domain links) |
| `entity_converters.py` | Entity → response dict conversion |
| `validation_rules.py` | Shared Pydantic validators (date, string, range, domain-specific) |
| `search_request.py` | Canonical search request (~50 fields, all search strategies) |
| `relationship_registry.py` | Single source of truth for all relationship definitions |
| `relationship_names.py` | `RelationshipName` enum for Neo4j relationship types |
| `request_base.py` | Base Pydantic request class with common mixins |
| `type_hints.py` | `Neo4jProperties`, `FilterParams`, `RelationshipMetadata` type aliases |

### Infrastructure Packages

| Package | Files | Purpose |
|---------|-------|---------|
| `enums/` | 17 | All enum definitions ([ENUM_ARCHITECTURE.md](ENUM_ARCHITECTURE.md)) |
| `query/` | 19 | Query builders, Cypher generators, search models |
| `search/` | 5 | Search filters, scoring, query parsing, search router |
| `protocols/` | 1 | `DomainModelProtocol`, the bound of every generic backend and service |
| `shared/` | 1 | DualTrackResult[L] generic assessment model |
| `auth/` | 3 | Session, auth events, password reset tokens |
| `progress/` | 1 | UserProgress tracking |
| `vectors/` | 1 | EmbeddingVector container |
| `semantic/` | 2 | Edge metadata, search metrics |
| `insight/` | 1 | PersistedInsight (Neo4j-stored insights) |
| `transcription/` | 1 | Transcription model |
| `mixins/` | 1 | Status checking utilities |
| `analytics/` | 2 | `AnalyticsSummary` and its report request |

---

## Entity Type Dispatcher

Each concrete leaf model declares its `EntityType` once on its class header:

```python
@dataclass(frozen=True, kw_only=True)
class Task(UserOwnedEntity, entity_type=EntityType.TASK):
    ...
```

`Entity.__init_subclass__` derives the leaf's `entity_type` field default, enforces that identity in `Entity.__post_init__`, and registers the class in `Entity._entity_registry` (`declare_leaf_entity_type`, `core/models/entity_type_declaration.py`). `entity_types.py` imports all 25 leaf models and exposes that read-only registry as `ENTITY_TYPE_CLASS_MAP`, along with domain union aliases.

```python
ENTITY_TYPE_CLASS_MAP: Mapping[EntityType, type[Entity]] = Entity.registered_types()

# Type aliases for services that handle subsets
ActivityEntity = Task | Goal | Habit | Event | Choice | Principle
CurriculumEntity = PathStep | LearningPath | Exercise
ReportEntity = ActivityReport | EntryReport
```

`EntityType.is_user_owned()` and `EntityType.requires_user_uid()` derive ownership from whether the registered class subclasses `UserOwnedEntity`.

**Note:** `Ku` extends `Entity` directly (atomic reference node), while `PathStep`, `LearningPath`, and `Exercise` extend `Curriculum`.

A read over nodes of mixed types resolves each node's class through the dispatcher and reads it with the mapper, below the boundary (`adapters/persistence/neo4j/backends/sharing_backend.py`):
```python
entity = from_neo4j_node(props, ENTITY_TYPE_CLASS_MAP[EntityType(props["entity_type"])])
```

---

## Sub-Entity Models

Some domains have nested models that aren't top-level entities:

| Sub-Entity | Parent Domain | File | Neo4j Label | Purpose |
|------------|--------------|------|-------------|---------|
| HabitCompletion | Habit | `habit/completion.py` | `:HabitCompletion` | Daily completion tracking |
| Milestone | Goal | `goal/milestone.py` | *(embedded)* | Goal sub-tasks with progress |
| ChoiceOption | Choice | `choice/choice_option.py` | *(embedded)* | Options in a decision |
| ChoiceReview | Choice | `choice/choice_review.py` | *(embedded)* | One entry of the review log: an instant and a note |
| Reflection | Principle | `principle/reflection.py` | `:PrincipleReflection` | Principle reflection entries |

Sub-entities with Neo4j labels (HabitCompletion, Reflection) are stored as separate nodes connected via relationships, each read by the mapper as its own frozen model.

⚠️ **A node-backed sub-entity of a user-owned parent must carry `user_uid` itself.**
Being reachable from an owned parent is not ownership: `_create_node` writes the
`(User)-[:OWNS]->` edge only for entities carrying a `user_uid`, so a sub-entity
without one has neither the property nor the edge. Owner-scoped reads then compare
against null and return **zero rows with no error** — a wrong answer that does not
look like a failure — and the GDPR cascade cannot reach the node either.
`HabitCompletion` shipped without it and three separate reads were silently
returning nothing (fixed 2026-08-20); `PrincipleReflection` has always carried it.
*(Embedded sub-entities — Milestone, ChoiceOption — are properties of their parent
node and are outside this rule.)*

---

## Intelligence Architecture

Intelligence logic lives in `*IntelligenceService` classes (extending `BaseAnalyticsService`), not in model files. These services use graph queries and shared utilities directly. Domain-specific enums live in `core/models/enums/`.

**See:** [ADR-048 Adaptive Learning Loop](../decisions/ADR-048-adaptive-learning-loop.md) for the architecture of learning from outcomes.

---

## See Also

- [Enum Architecture](ENUM_ARCHITECTURE.md) — Enum landscape, enum-to-model wiring, dynamic patterns
- [ADR-092 — One Model, One Reader](../decisions/ADR-092-one-model-one-reader.md) — Why a stored thing has one model and one reader
- [Model-to-Adapter Dynamic Architecture](../patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md) — The mapper's read and write rules
- [API Validation Patterns](../patterns/API_VALIDATION_PATTERNS.md) — The Pydantic request models at the edge
- [Entity Type Architecture](ENTITY_TYPE_ARCHITECTURE.md) — Entity types and relationships
- Source: `core/models/` (194 files, 37 directories)
