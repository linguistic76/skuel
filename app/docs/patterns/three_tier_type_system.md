---
title: Three-Tier Type System
updated: 2026-12-16
category: patterns
related_skills:
- python
- pydantic
related_docs:
- /docs/patterns/query_architecture.md
- /docs/patterns/API_VALIDATION_PATTERNS.md
---

# Three-Tier Type System

*Last updated: 2026-02-23*

> ⚠️ **The DTO tier is being retired.**
> [ADR-092 — One Model, One Reader](../decisions/ADR-092-one-model-one-reader.md) (accepted
> 2026-12-15) supersedes ADR-035: Pydantic at the edge, a frozen model at the core, the Neo4j
> mapper the one reader, and no DTO. Add no new DTO and no new conversion through one. Until the
> stages in [DTO Tier Retirement](../roadmap/dto-tier-retirement.md#the-stages) merge, this page
> still describes code that exists. It is deleted in the last stage.

## Quick Start

**Skills:** [@python](../../.claude/skills/python/SKILL.md), [@pydantic](../../.claude/skills/pydantic/SKILL.md)

For hands-on implementation:
1. Invoke `@python` for frozen dataclass patterns (Domain tier)
2. Invoke `@pydantic` for request model validation (External tier)
3. See [DOMAIN_PATTERNS_CATALOG.md](DOMAIN_PATTERNS_CATALOG.md) for complete examples
4. Continue below for architectural context and tier selection guidelines

**Related ADRs:** [ADR-035](../decisions/ADR-035-tier-selection-guidelines.md) - When to use Pattern A vs Pattern B

---

## Core Principle

> "Pydantic at the edges, pure Python at the core"

```
External World → [Pydantic] → [DTOs] → [Domain Models] → Core Logic
```

## The Three Tiers

| Tier | Type | Mutability | Purpose |
|------|------|------------|---------|
| **External** | Pydantic Models | N/A | Validation & serialization |
| **Transfer** | DTOs | Mutable | Data movement between layers |
| **Core** | Domain Models | **Frozen** | Immutable business entities |

## Data Flow Overview

**See [DATA_FLOW_WALKTHROUGH.md](../tutorials/DATA_FLOW_WALKTHROUGH.md) for one Task create and read followed through the code.** It is the authority on the path: a Task create or read moves between the Pydantic request, the frozen `Task` and the node with no DTO, so the two diagrams below, which draw a DTO and its embedding filter, do not describe it. The embedding fields reach the frozen model and stop at the JSON boundary: `jsonable_content` leaves them out of every response.

### Create Flow (HTTP → Neo4j)

```
User Client
     │
     │ POST /api/tasks/create + JSON
     ▼
[Tier 1: Pydantic Request]
     │ Validates JSON, returns 400 on failure
     ▼
[Tier 2: DTO]
     │ Generate UID, set timestamps, prepare for persistence
     ▼
[Neo4j]
     │ Store properties + create relationship edges
```

### Read Flow (Neo4j → HTTP)

```
[Neo4j]
     │ Query node properties + relationships
     │ (includes infrastructure: embedding, embedding_version, etc.)
     ▼
[Tier 2: DTO]
     │ Reconstitute from database (strings → enums/dates)
     │ ⚠️  Infrastructure fields (embeddings) filtered out
     ▼
[Tier 3: Domain Model]
     │ Apply business logic (is_overdue, urgency_score, etc.)
     ▼
[Tier 1: Pydantic Response]
     │ Combine scalar fields + relationships + computed fields
     ▼
User Client (receives JSON)
```

**Infrastructure Field Filtering (ADR-037):**

Neo4j nodes carry bookkeeping properties the domain model does not declare. The
converters keep declared fields only — `from_neo4j_node` in adapters, `DTO.from_dict` in
core — so a node map becomes a model through one of them, never
`Model(**props)`: a splat raises on the first undeclared key, and a read that swallows
that error silently drops the row.

**Undeclared keys the converters drop:**
- `embedding_version` - Embedding model version (e.g., "v3")
- `embedding_text_hash` - sha256 of the embedded text (ADR-074 §8 idempotency)
- `grounded_text_hash` (UserEntry) and `retired_vault_id` (Task) - pipeline stamps

`embedding`, `embedding_model` and `embedding_updated_at` are declared on `Entity` but on no
DTO: `from_neo4j_node` passes them through to the model, while the DTO path drops them (the
model gets `None`). The model keeps them because `BaseAIService._rank_similar_entities` reads
`entity.embedding`. No JSON response carries them: `jsonable_content`
(`/adapters/inbound/boundary.py`) leaves the three keys out of every `Entity` it serializes, so
they are absent rather than null (ADR-037 § Amendment).

**See:** `/docs/decisions/ADR-037-embedding-infrastructure-separation.md`

**A stored value a converter cannot read fails the read:** both converters read an enum
string by one rule (`read_enum_value`, `core/utils/type_converters.py` — the member's value,
its name, any casing, the enum's `from_string` aliases, `none` for an optional field), and
`from_neo4j_node` reads every enum, temporal, collection, mapping and nested dataclass field
as its declared type or raises `UnreadableStoredValueError` naming the class, uid and field.
It never hands a model the raw value, a default, or `None` for a required field. A backend
read answers it as a failed `Result` — every one that builds a model is guarded, the query
builder's `execute` alone raising by contract
(`tests/unit/adapters/test_mapper_readers_answer_a_result.py`); one bad node fails a list
whole. A node missing a field that requires a value refuses the read the same way.
`./dev stored-value-census` names every such value and missing field in the graph, by the
read's own per-field rule; the graph-health poller logs ERROR while one is stored
(`check_stored_values`), and the integration suite fails the test that writes one
(`tests/integration/_graph_census.py`) — as it does one that stores a key no field or
registered node state names (`core/models/node_state.py`). A plain field (`str`, `int`,
`float`, `bool`, or a `NewType` over one) reads only a value of its kind, as stored — an `int`
in a `float` field stays an `int`; a `bool` is no number, and a float no `int` — and a plain
kind's collection items the same.

**The mapper's writers never store one:** `to_neo4j_node` (a model) and `to_neo4j_patch` (a
patch, given the class the node is read as) read each property they serialize for a field of
the class by the same rule, and raise `UnstorableValueError` before any statement runs (a
patch key that names no field, `UnknownFieldError`, included); an enum field is stored as
its member's value. The vault door refuses the file that holds one,
against its field (`/docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md`).

### When to Use Each Tier

**Always use Tier 1 (Pydantic)**:
- API request validation (prevents 500 errors)
- API response serialization (consistent JSON format)

**Always use Tier 2 (DTO)**:
- Building a new entity field by field before its create (mutable)
- Database serialization (to_dict / from_dict)

**Tier 3 (Domain) is optional**:
- ✅ Use when: Complex business logic, immutability semantics, protocol-based generics
- ❌ Skip when: Simple bookkeeping (Finance), admin-only CRUD (no complex state)

## Implementation Example

The domain-first architecture (February 2026) uses a class hierarchy for both domain models and DTOs, with each domain extending a shared base.

```python
# Tier 1: Pydantic (External) — domain-specific request models
class TaskCreateRequest(BaseModel):
    title: str
    due_date: Optional[date]

# Tier 2: DTO (Transfer) — per-domain DTO hierarchy
@dataclass
class EntityDTO:
    """~18 common fields (identity, content, status, meta)."""
    uid: str
    title: str
    entity_type: EntityType = field(kw_only=True)  # REQUIRED — no default (see below)
    ...

@dataclass(eq=False)  # every EntityDTO subclass inherits EntityDTO.__eq__ (same class + uid)
class UserOwnedDTO(EntityDTO):
    """Adds user_uid, visibility, priority."""
    user_uid: UserUID = ""
    ...

@dataclass(eq=False)
class TaskDTO(UserOwnedDTO, entity_type=EntityType.TASK):
    """Adds 25 task-specific fields (scheduling, hierarchy, cross-domain links)."""
    due_date: date | None = None
    ...

# Tier 3: Domain Model (Core) — per-domain frozen dataclass hierarchy
@dataclass(frozen=True, kw_only=True)
class Entity:
    """~19 common fields. Base for all 25 EntityType domains."""
    uid: str
    title: str
    ...

@dataclass(frozen=True, kw_only=True)
class UserOwnedEntity(Entity):
    """Adds user_uid, priority. Base for Activity Domains, Submissions, LifePath."""
    user_uid: UserUID  # required: kw_only lets it follow Entity's defaulted fields
    ...

@dataclass(frozen=True, kw_only=True)
class Task(UserOwnedEntity, entity_type=EntityType.TASK):
    """25 task-specific fields + business logic methods."""
    due_date: date | None = None
    ...

    def is_overdue(self) -> bool:
        """Business logic lives here"""
        return self.due_date and self.due_date < today_in(current_zone())
```

### entity_type is required at the base, honest at the leaves (G6)

`EntityDTO.entity_type` has **no default**. It used to default to `EntityType.KU`,
so any service that constructed a DTO without passing it persisted the entity as
`entity_type='ku'` — live Habits/Goals carried the wrong type for months while
the frozen models silently force-corrected on read (systems-review G6, Arc C).
The contract since 2026-07-03:

- **Base + intermediate DTOs** (`EntityDTO`, `UserOwnedDTO`, `CurriculumDTO`)
  require `entity_type` as a keyword argument — the constructor raises
  `TypeError` without it. `tests/unit/models/test_entity_type_integrity.py`
  reads every call that names one of the three and fails on one that passes no
  `entity_type`. A call that spreads a `**mapping`, or reaches the class by
  another name (`KnowledgeUnitDTO = CurriculumDTO`), is outside that read: the
  constructor's `TypeError` is its only check.
- **Leaf DTOs** name their own type once, on the class header
  (`class HabitDTO(UserOwnedDTO, entity_type=EntityType.HABIT):`).
  `EntityDTO.__init_subclass__` derives the field default from it and registers
  the class (`EntityDTO.registered_types()`); an `entity_type` declared in a
  subclass body, or a type another DTO already holds, is refused at class
  creation (`TypeError`). A leaf default states what the class IS; only a base
  default lies. A type checker cannot see a derived default, so `EntityDTO`
  shows it one under `TYPE_CHECKING` — which is why MyPy asks no type of the
  base and intermediate DTOs; the constructor and the test above do.
- **A leaf DTO holds no type but its own**: `EntityDTO.__post_init__` **raises
  `ValueError`** when a leaf is given anything else — another type, or a value
  that only equals its own (`EntityType` is a `StrEnum`, so the string `"task"`
  equals `EntityType.TASK`; the check is by identity) — from its constructor, from
  `from_dict` (a stored node whose `entity_type` disagrees with the class it is
  read as) and from a `create_*` factory handed one in `**kwargs`. It is the
  model's refusal in the model's words, raised before the status default is
  taken, so no DTO takes another type's default status. The three that carry
  any type name none and refuse none. A DTO is mutable, so the refusal holds
  only while nothing assigns `entity_type` afterwards: the same test file reads
  every statement that sets the attribute and fails on a new one.
- **Tier 3 declares the same way**: every leaf frozen model names its own type
  once, on its class header (`class Habit(UserOwnedEntity, entity_type=EntityType.HABIT):`).
  `Entity.__init_subclass__` derives the field default from it and registers the
  class in `ENTITY_TYPE_CLASS_MAP`; an `entity_type` declared in a subclass body
  is refused at class creation (`TypeError`). One rule serves both tiers:
  `declare_leaf_entity_type` (`core/models/entity_type_declaration.py`).
  `Entity.__post_init__` **raises `ValueError` on a mismatch** instead of silently
  correcting it — a wrong persisted type fails loudly at the read boundary,
  whichever tier reads it first. It compares by identity too, so a model never
  holds a type its DTO would refuse and `to_dto()` cannot fail on it.
  (`Entity`/`UserOwnedEntity`/`Curriculum` pass no `entity_type`, register
  nothing and keep the Ku-flavored base default for direct generic construction;
  they are not leaves.)

### Domain Model Hierarchy

```
Entity (~19 fields)
├── UserOwnedEntity(Entity) +2 fields (user_uid, priority)
│   ├── Task, Goal, Habit, Event, Choice, Principle
│   ├── ActivityReport                           (activity feedback — no file fields)
│   ├── UserEntry
│   ├── EntryReport(UserOwnedEntity)
│   └── LifePath
├── Curriculum(Entity) +21 fields → PathStep, LearningPath, Exercise
└── Resource(Entity) +7 fields
```

### DTO Hierarchy (mirrors model hierarchy)

```
EntityDTO (~18 fields)
├── UserOwnedDTO(EntityDTO) +3 fields → TaskDTO, GoalDTO, HabitDTO, EventDTO, ChoiceDTO, PrincipleDTO, LifePathDTO
├── UserOwnedDTO → ActivityReportDTO              (activity feedback — no file fields)
├── UserOwnedDTO -> UserEntryDTO
├── UserOwnedDTO -> EntryReportDTO
├── KuDTO(EntityDTO)                           (a Ku is an Entity, not Curriculum)
├── CurriculumDTO(EntityDTO) → PathStepDTO, LearningPathDTO, ExerciseDTO
└── ResourceDTO(EntityDTO)
```

Every domain has its own DTO. `Entity.from_dto` resolves a DTO to its leaf model class through `ENTITY_TYPE_CLASS_MAP` (`core/models/entity_types.py`). A DTO's `from_dict` reads each field it types as an enum as that enum, through the slice of `ENUM_FIELD_TYPES` it names; `tests/unit/models/test_enum_named_fields.py` holds that for every DTO.

The converters leave their inputs as they found them: `from_dict` parses its own copy of the dictionary it is given (a field held in a stored form of its own — JSON text, a template offset — is named in `field_readers`); `from_dto` passes only the fields the DTO carries, so a field it lacks takes its declared default. `tests/unit/models/test_converters_leave_inputs_alone.py` holds both for every type in `ENTITY_TYPE_CLASS_MAP`, and reads the source of every `from_dict` in the first-party trees — a reader that does not go through `dto_from_dict` takes its own copy, as a statement of its own body so it runs on every path, before its first write, and never writes into a value the dictionary holds (the copy is one level deep).

A nested value has one reader. A field that declares records — a dataclass, an optional dataclass, a tuple of dataclasses (`Goal.milestones`, `Choice.options`, `Principle.alignment_history`, a template's offsets) — is read by `read_as` (`core/models/declared_types.py`), which reads plain data as a declared type: a mapping as a dataclass, ISO text as a `date` / `datetime` / `time`, a value as its enum member, a list as a declared tuple, each applied to what it holds, without modifying its input. `Entity._from_dto` applies it to every such field, so no model reads its own records. A node's stored forms stay with their two readers: the mapper, and `from_dict`, whose list fields decode the JSON text a node holds a list of records as. Both resolve a class's annotations through `field_types`, which refuses a class whose annotations do not resolve at runtime (a `TYPE_CHECKING`-only import) by class and name. `to_dict` writes what a collection holds in its JSON form. `tests/unit/models/test_nested_values_round_trip.py` holds every field of every type in `ENTITY_TYPE_CLASS_MAP` equal across the mapper, the DTO, the DTO's dictionary through JSON, the `Entity.from_dto` dispatch and a node's stored properties through the DTO, with each record field populated from the class's own annotations; `tests/unit/models/test_declared_types.py` holds the reader's rules and that every class the mapper is handed resolves.

## Tier 1: Pydantic Request Models (External)

**Core Principle:** "Pydantic at the edges - validate all external input at API boundaries"

Pydantic request models are **Tier 1 (External)** types used exclusively for API input validation. They prevent 500 errors from malformed data by validating structure, types, and constraints at the API boundary.

### File Organization

Domain models and DTOs live in `core/models/ku/` (the unified model package). Request models live in domain-specific packages:

```
core/models/ku/                    # Domain models (Tier 3) + DTOs (Tier 2)
├── entity.py                      # Entity base (~19 fields)
├── entity_dto.py                  # EntityDTO base (~18 fields)
├── user_owned_entity.py           # UserOwnedEntity (Entity +2 fields)
├── user_owned_dto.py              # UserOwnedDTO (EntityDTO +3 fields)
├── task.py                        # Task(UserOwnedEntity) +25 fields
├── task_dto.py                    # TaskDTO(UserOwnedDTO) +25 fields
├── goal.py / goal_dto.py          # Goal domain
├── habit.py / habit_dto.py        # Habit domain
├── event.py / event_dto.py        # Event domain
├── choice.py / choice_dto.py      # Choice domain
├── principle.py / principle_dto.py # Principle domain
├── life_path.py / life_path_dto.py # LifePath domain
├── user_entry.py / user_entry_dto.py # UserEntry(UserOwnedEntity)
├── activity_report.py / activity_report_dto.py # ActivityReport(UserOwnedEntity) — no file fields
├── entry_report.py / entry_report_dto.py  # EntryReport(UserOwnedEntity)
├── curriculum.py / curriculum_dto.py # Curriculum base
├── path_step.py / path_step_dto.py # PathStep(Curriculum)
├── learning_path.py / learning_path_dto.py # LearningPath(Curriculum)
├── exercise.py / exercise_dto.py  # Exercise(Curriculum)
├── resource.py / resource_dto.py  # Resource(Entity)
└── ku.py                          # Ku union type — retained for cross-domain use

core/models/{domain}/              # Pydantic request models (Tier 1)
├── {domain}_request.py            # Domain-specific request models
```

### Example: Context-Aware Request Models (Dissolved into Domain Files)

```python
# core/models/habit/habit_request.py
class ContextualHabitCompletionRequest(BaseModel):
    """Request model for completing a habit with quality tracking."""
    quality: str = Field(default="good")  # narrowed by a field_validator (see below)
    environmental_factors: dict[str, Any] = Field(default_factory=dict)

# core/models/goal/goal_request.py
class ContextualGoalTaskGenerationRequest(BaseModel):
    """Request model for generating tasks from a goal with context awareness."""
    context_preferences: dict[str, Any] = Field(default_factory=dict)
    auto_create: bool = Field(default=True)
```

### Usage in Routes

The handler reads its body through a reader — `parse_body` here, which takes JSON or a
form encoding by `Content-Type` — and returns the validation failure as a 400 before the
service runs:

```python
@rt("/api/context/habit/complete", methods=["POST"])
@csrf_protected
@boundary_handler(success_status=200)
async def complete_habit_with_context_route(
    request: Request, habit_uid: str
) -> Result[Habit]:
    user_uid = require_authenticated_user(request)
    parsed = await parse_body(request, ContextualHabitCompletionRequest)
    if parsed.is_error:
        return Result.fail(parsed)  # a rejected field → 400
    body = parsed.value
    return await context_service.complete_habit_with_context(
        habit_uid=habit_uid,
        user_uid=user_uid,
        # Destructure at the boundary — Pydantic stops here (Tier 1), the
        # service takes plain typed params.
        completion_quality=body.quality,
        environmental_factors=body.environmental_factors,
    )
```

⚠ Never declare the model as a handler parameter (`body: ContextualHabitCompletionRequest`).
FastHTML binds such a parameter during parameter extraction, before the handler and
`@boundary_handler` run, and coerces each field by calling its annotation before Pydantic
sees it: a `Literal` field raises on any value sent, an enum / `int` / `bool` / `date` /
`dict` field raises on a bad one, and a Pydantic constraint failure escapes the same way.
Every one of them answers 500, not 400.

### Benefits

- ✅ **Automatic Validation**: Structure, types, and constraints checked automatically
- ✅ **Type Safety**: MyPy validates field access at dev time
- ✅ **Self-Documenting**: Models show expected structure and constraints
- ✅ **Clear Errors**: 400 responses with field-level details
- ✅ **No Boilerplate**: One reader call parses and validates the body

### Validation Features

**Field Constraints:**
```python
class MyRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    priority: int = Field(ge=1, le=5)  # 1-5 range
    tags: list[str] = Field(max_length=10)  # Max 10 tags
```

**Enum Validation (field validator):**
```python
CONTEXTUAL_QUALITY_VALUES: Final = ("poor", "fair", "good", "excellent")

class ContextualHabitCompletionRequest(BaseModel):
    quality: str = Field(default="good")

    @field_validator("quality")
    @classmethod
    def validate_quality(cls, value: str) -> str:
        if value not in CONTEXTUAL_QUALITY_VALUES:
            raise ValueError(f"quality must be one of: {', '.join(CONTEXTUAL_QUALITY_VALUES)}")
        return value
    # Invalid values → 400 with that message
```

A `Literal` or an enum annotation works as well on a model read through a reader — the
reader hands Pydantic the raw value, and a bad one is a `ValidationError`, so a 400.

**Optional Fields with Defaults:**
```python
class GroupCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)  # Required
    description: str | None = Field(default=None, max_length=2000)  # Nullable
    max_members: int | None = Field(default=None, ge=1, le=500)  # Nullable + constrained
```

See [API_VALIDATION_PATTERNS.md](API_VALIDATION_PATTERNS.md) for comprehensive validation patterns and examples.

### Existing Request Models

**Finance Domain** (`core/models/finance/invoice.py`): `InvoiceCreateRequest`,
`InvoiceUpdateRequest`, `LineItemInput` — the invoice is SKUEL's one native finance model;
bookkeeping is a Firefly III sidecar (ADR-052).

**Curriculum Domain:** no create or update request models — curriculum is authored in the
content vault (ADR-091); `core/models/pathways/pathways_request.py` holds the learner-side
filter and progress requests.

**Activity Domain Request Models** (domain-specific packages):
- `TaskCreateRequest`, `TaskUpdateRequest` (`core/models/task/task_request.py`)
- `GoalCreateRequest`, `GoalUpdateRequest` (`core/models/goal/goal_request.py`)
- `HabitCreateRequest`, `HabitUpdateRequest` (`core/models/habit/habit_request.py`)
- Plus context-aware models in the same files (e.g., `ContextualHabitCompletionRequest`)

## Frozen Dataclass Dynamic Defaults

**Core Principle:** "A default that depends on another field is set in `__post_init__`; every other default is a plain default or a `default_factory`"

`field(default_factory=...)` works on a frozen dataclass: the generated `__init__` calls the
factory for every instance. `Entity` declares `created_at`, `updated_at`
and `metadata` that way, and `tags` as an immutable `()`.

One `Entity` field cannot: its default depends on another field (`self.entity_type.default_status()`).

- `status` — declared `None` with a `# type: ignore[assignment]`, and `__post_init__` fills it
  through `object.__setattr__` (the one write a frozen instance allows, during initialization).
- `visibility` — subclass-specific defaults need no sentinel: `Entity` declares
  `visibility: Visibility = Visibility.PUBLIC`, and `UserOwnedEntity` overrides it as
  `visibility: Visibility = Visibility.PRIVATE` directly on the class (`Entity.__post_init__`
  keeps only a defensive fallback reading `type(self).__dataclass_fields__["visibility"].default`
  if an unvalidated dict/DTO passes `None`).

```python
# core/models/entity.py
@dataclass(frozen=True, kw_only=True)
class Entity:
    entity_type: EntityType = EntityType.KU
    status: EntityStatus = None  # type: ignore[assignment]  # Set in __post_init__ (depends on entity_type)
    visibility: Visibility = Visibility.PUBLIC

    def __post_init__(self) -> None:
        if self.status is None:
            object.__setattr__(self, "status", self.entity_type.default_status())
        if self.visibility is None:
            default_vis = type(self).__dataclass_fields__["visibility"].default
            object.__setattr__(self, "visibility", default_vis)

# core/models/user_owned_entity.py
@dataclass(frozen=True, kw_only=True)
class UserOwnedEntity(Entity):
    user_uid: UserUID
    priority: Priority | None = None
    visibility: Visibility = Visibility.PRIVATE
```

The ignore on `status` is there because the annotation says `EntityStatus` and the default is
`None`; MyPy cannot see that `__post_init__` replaces it before anyone reads it. Reach for this
shape only when the default depends on another field — anything else (including subclass-level
overrides like `visibility`) is a plain default or a `default_factory`, with no ignore.

`EntityDTO` takes `status` the same way (a plain assignment — a DTO is not frozen), so a
DTO's default is its type's `default_status()` too: a node stored without a `status` reads
one status through the mapper and through `from_dict` → `from_dto`, and a DTO create
factory starts its entity there. No leaf DTO re-declares `status`;
`tests/unit/models/test_dto_status_default.py` holds every leaf DTO to its model.

## DomainModelProtocol

**Core Principle:** "Protocol-constrained generics enable type-safe backend operations"

SKUEL uses a `DomainModelProtocol` to define the structural contract that all domain models must satisfy, enabling type-safe generic operations in `UniversalNeo4jBackend` and `BaseService`.

### The Problem

```python
# Before: Unconstrained generic
class UniversalNeo4jBackend[T]:
    async def create(self, entity: T) -> Result[T]:
        entity_uid = entity.uid  # ❌ Error: "T" has no attribute "uid"
```

### The Solution

```python
# After: Protocol-constrained generic
class UniversalNeo4jBackend[T: DomainModelProtocol]:
    async def create(self, entity: T) -> Result[T]:
        entity_uid = entity.uid  # ✅ Type-safe!
```

### Protocol Definition

```python
# /core/models/protocols/domain_model_protocol.py
from typing import Protocol, Any
from typing_extensions import Self
from datetime import datetime

class DomainModelProtocol(Protocol):
    """
    Structural protocol for all domain models (Tier 3).

    Required Attributes:
        uid: str - Unique identifier
        created_at: datetime - Creation timestamp
        updated_at: datetime - Last update timestamp

    Required Methods:
        from_dto: classmethod - Create domain model from DTO
        to_dto: instance method - Convert domain model to DTO
    """

    # Read-only properties, so a frozen dataclass satisfies them structurally.
    @property
    def uid(self) -> str: ...

    @property
    def created_at(self) -> datetime: ...

    @property
    def updated_at(self) -> datetime: ...

    @classmethod
    def from_dto(cls, dto: Any) -> Self:
        ...

    def to_dto(self) -> Any:
        ...
```

### Implementation Pattern

```python
# Entity base satisfies the protocol; all subclasses inherit it
@dataclass(frozen=True)
class Entity:
    uid: str
    created_at: datetime = field(default_factory=...)
    updated_at: datetime = field(default_factory=...)

    @classmethod
    def from_dto(cls, dto: "EntityDTO") -> Self:
        return cls._from_dto(dto)

    def to_dto(self) -> "EntityDTO":
        ...

# Per-domain models override from_dto/to_dto to use domain-specific DTOs
@dataclass(frozen=True, kw_only=True)
class Task(UserOwnedEntity, entity_type=EntityType.TASK):
    due_date: date | None = None
    ...

    @classmethod
    def from_dto(cls, dto: "EntityDTO | TaskDTO") -> "Task":
        return cls._from_dto(dto)

    def to_dto(self) -> "TaskDTO":  # type: ignore[override]
        """Convert Task to domain-specific TaskDTO."""
        from core.models.dto_helpers import domain_to_dto
        from core.models.task.task_dto import TaskDTO
        
        return domain_to_dto(self, TaskDTO)
```

**Note:** The `# type: ignore[override]` on `to_dto()` is expected -- child classes return a more specific DTO type (covariant return), which is correct at runtime but requires suppression for MyPy.

### Generic Service Pattern

```python
# Type variables with protocol bounds
B = TypeVar('B', bound=BackendOperations)
T = TypeVar('T', bound=DomainModelProtocol)

class BaseService(ABC, Generic[B, T]):
    """
    Base service with type-safe generic operations.

    Type Parameters:
        B: Backend implementing BackendOperations protocol
        T: Domain model implementing DomainModelProtocol
    """

    def __init__(self, backend: B):
        self.backend = backend

    async def create(self, entity: T) -> Result[T]:
        # Type-safe: MyPy knows entity has uid, created_at, updated_at
        return await self.backend.create(entity)
```

### MyPy Limitation and Workaround

MyPy has a limitation where it cannot verify protocol satisfaction for frozen dataclasses when used as TypeVar bounds in generic classes. The error appears even though the models structurally satisfy the protocol:

```python
class GoalsService(BaseService[GoalsOperations, Goal]):
    # ❌ MyPy error: Type argument "Goal" must be a subtype of "DomainModelProtocol"
    pass
```

However:
```python
g: DomainModelProtocol = Goal(...)  # ✅ This works! Protocol is satisfied
```

**Workaround:**
Suppress `type-var` error code in MyPy config:

```toml
# pyproject.toml
[tool.mypy]
disable_error_code = [
    "type-var",  # MyPy limitation with frozen dataclass + Protocol pattern
]
```

### Benefits

- **Type Safety**: Generic operations are fully type-checked
- **DRY**: No duplicate backend implementations per domain
- **Consistency**: All domain models follow same pattern
- **IntelliSense**: IDE autocomplete works for protocol-constrained generics

### Domain Coverage

As of February 2026 (domain-first architecture complete):
- All 6 Activity domains: Task, Goal, Habit, Event, Choice, Principle (extend `UserOwnedEntity`)
- All 3 Curriculum domains: PathStep, LearningPath, Exercise (extend `Curriculum`)
- Resource domain (extends `Entity`)
- Submissions/Journal: UserEntry (extends `UserOwnedEntity`)
- Feedback: ActivityReport (extends `UserOwnedEntity` directly — no file fields)
- LifePath (extends `UserOwnedEntity`)
- Each domain has a corresponding per-domain DTO (e.g., `TaskDTO`, `GoalDTO`)
- Finance: Pattern B (Two-Tier) -- no domain model, DTO only
- **User - Special Case** (see below)
- **Total: 15 domain models + 18 per-domain DTOs**

## User Entity - Architectural Exception

User is **NOT an activity domain** and does NOT implement DomainModelProtocol. User is the foundation/identity layer that all domains reference.

### Why User is Different

- ❌ No Domain.USER enum value (not in Domain categorization)
- ❌ No DTO conversion lifecycle (from_dto/to_dto)
- ❌ Does NOT use UniversalNeo4jBackend
- ✅ Uses dedicated **UserBackend** for identity operations
- ✅ Created via factory functions (`create_user()`), not DTO conversion
- ✅ Delegates rich state to **UserContext** (mutable)
- ✅ Similar to Reports (meta-layer, not activity domain)

### Backend Pattern

```python
# services_bootstrap/_backends.py — create_all_backends, the one constructor of every backend
# Domain backends use multi-label CREATE with base_label=NeoLabel.ENTITY
# Creates nodes with dual labels: (n:Entity:Task)
from core.models.enums.neo_labels import NeoLabel

tasks_backend = TasksBackend(
    driver, NeoLabel.TASK, Task, prometheus_metrics=prometheus_metrics, base_label=NeoLabel.ENTITY
)
goals_backend = GoalsBackend(
    driver, NeoLabel.GOAL, Goal, prometheus_metrics=prometheus_metrics, base_label=NeoLabel.ENTITY
)

# Non-Entity backends — single label, no base_label
invoice_backend = UniversalNeo4jBackend[InvoicePure](
    driver, NeoLabel.INVOICE, InvoicePure, prometheus_metrics=prometheus_metrics
)

# User - Use dedicated UserBackend (identity operations, no DTO lifecycle)
users_backend = UserBackend(driver)
```

### Rationale

User is the identity anchor upon which all activity tracking depends. It has a fundamentally different lifecycle and purpose than activity domains, requiring specialized persistence that focuses on identity management rather than activity CRUD.

## The typed write boundary — update intents and raw patches (ADR-066)

**Core Principle:** "An update carries a type that names exactly what it may change"

A service `update` no longer takes an untyped `dict[str, Any]`. The shared CRUD base
(`CrudOperationsMixin[B, T, U]`) is parameterized over a third type parameter `U` — the
update value — bound by the `SupportsToChanges` protocol (`to_changes() -> dict[str, Any]`)
with a default of `RawChanges`. The base materializes the patch exactly once, at the
`backend.update(uid, updates.to_changes())` seam.

Two flavours of `U` exist, by domain:

### Activity Domains → frozen `*UpdateIntent` dataclasses (ADR-066)

The six Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles) each declare
a frozen `*UpdateIntent` dataclass — **not** a TypedDict. Every updatable column is a field
defaulted to the shared `UNSET` sentinel, so `None` stays a meaningful value (an explicit
clear) and `to_changes()` emits only the fields that were actually set. All six inherit that
one `to_changes()` from `UpdateIntent` (`core/models/update_contracts.py`), which also
down-casts a `datetime` in any field the intent declares `date` (read from the class, not a
hand list); each request's `to_intent()` carries a field through `WhenSet`, which raises on a
name that is no field of the request.

| `*UpdateIntent` | Domain | Location |
|-----------------|--------|----------|
| `TaskUpdateIntent` | Tasks | `core/models/task/task_update_intent.py` |
| `GoalUpdateIntent` | Goals | `core/models/goal/goal_update_intent.py` |
| `HabitUpdateIntent` | Habits | `core/models/habit/habit_update_intent.py` |
| `EventUpdateIntent` | Events | `core/models/event/event_update_intent.py` |
| `ChoiceUpdateIntent` | Choices | `core/models/choice/choice_update_intent.py` |
| `PrincipleUpdateIntent` | Principles | `core/models/principle/principle_update_intent.py` |

Each domain's `BaseService` instantiation pins `U` to its intent, e.g.
`BaseService[TasksOperations, Task, TaskUpdateIntent]`. The matching `*UpdateRequest`
(Pydantic edge model) carries a `to_intent()` that builds the intent from
`model_fields_set` — see [ADR-066](../decisions/ADR-066-typed-update-intents.md) and
`docs/roadmap/done/update-intents.md`.

### Doors with no intent → `RawChanges`

A service whose update door carries no intent takes a `RawChanges` patch: a `dict`
subclass that satisfies `SupportsToChanges`, so it flows through the same base `U` and no
per-domain type is declared. `CRUDRouteFactory` builds one from
`model_dump(exclude_unset=True)` when the update schema has no `to_intent()` — form
templates and groups.

Curriculum has no update door. The content-vault sync is the one writer of Ku, PathStep,
LearningPath, Exercise and the six Activity Templates
([ADR-091](../decisions/ADR-091-one-door-for-curriculum.md)), so no update value
describes them.

### Filters → `FilterParams`

A filter is `FilterParams` (`core/models/type_hints.py`): a `dict` whose values are
scalars or lists of scalars. The reads that take one read its keys differently:

| Read | How a key is read |
|------|-------------------|
| `find_by(**filters)`, `count(**filters)` | A field of the model, with an optional operator suffix (`due_date__gte`). A key the model lacks is skipped with a warning. |
| `get_user_entities(filters=...)` | A property matched by equality. No operator suffix. |

The operators are listed in [Query Architecture](query_architecture.md).

No TypedDict spells an update or a filter: one is assignable to neither `dict[str, Any]`
nor `FilterParams`, so no signature could take it
(`tests/unit/test_ports_declare_no_patch_or_filter_typeddict.py`).

### Usage Pattern

**Activity Domain — build the intent, never a dict:**

```python
from core.models.goal import GoalUpdateIntent

# A service-authored transition constructs the intent directly.
async def complete_goal(self, uid: str) -> Result[Goal]:
    intent = GoalUpdateIntent(
        status=EntityStatus.COMPLETED.value,
        completion_date=today_in(current_zone()),
    )
    return await self.update_goal(uid, intent)  # base materializes intent.to_changes()
```

At the HTTP edge, the `*UpdateRequest` builds the intent via `to_intent()` (only the
fields the client actually sent become non-`UNSET`); the generic `CRUDRouteFactory` does
this for every activity domain (`schema.to_intent()` when the schema is `SupportsToIntent`).

**A door with no intent — a `RawChanges` patch** (`CRUDRouteFactory`'s fallback):

```python
from core.models.update_contracts import RawChanges

raw = schema.model_dump(exclude_unset=True)
updates = RawChanges({k: get_enum_value(v) for k, v in raw.items()})
```

**A filter — `FilterParams`, keyed by the model's fields:**

```python
from core.models.type_hints import FilterParams

filters: FilterParams = {
    "user_uid": user_uid,
    "event_date__gte": today_in(current_zone()).isoformat(),
}
result = await self.backend.find_by(**filters)
```

### Why intents, not TypedDicts, for activity updates

A TypedDict patch could not distinguish "field omitted" from "field set to `None`", was
structurally just a `dict` (so the type was advisory, never enforced at the seam), and
left the update contract invisible in the method signature. The frozen `*UpdateIntent`
fixes all three: `UNSET` vs `None` is explicit, the dataclass is the contract a reader
sees, and `to_changes()` is the single materialization point. See
[ADR-066](../decisions/ADR-066-typed-update-intents.md).

## Key Files

| File | Purpose |
|------|---------|
| `/core/models/entity.py` | Entity base class (~19 fields) |
| `/core/models/user_owned_entity.py` | UserOwnedEntity (+user_uid, priority) |
| `/core/models/entity_dto.py` | EntityDTO base (~18 fields) |
| `/core/models/user_owned_dto.py` | UserOwnedDTO (+user_uid, visibility, priority) |
| `/core/models/task/task.py` | Task domain model (example per-domain implementation) |
| `/core/models/task/task_dto.py` | TaskDTO (example per-domain DTO) |
| `/core/models/entity_types.py` | Ku union type -- cross-domain entity types |
| `/core/models/protocols/domain_model_protocol.py` | Protocol definition |
| `/core/models/enums/entity_enums.py` | EntityType, EntityStatus enums |
| `/adapters/persistence/neo4j/universal_backend.py` | Generic backend with multi-label support |
| `/core/models/enums/neo_labels.py` | NeoLabel enum (`:Entity` + a label per EntityType + infrastructure node labels) |
| `/adapters/persistence/neo4j/user_backend.py` | User backend |
| `/core/services/base_service.py` | Base service |
| `/core/ports/query_types.py` | TypedDict definitions |

## Why Three Tiers? (Design Rationale)

### Tier 1 (Pydantic) - Protection at Boundaries

**Problem solved**: External input can be malformed, causing 500 errors deep in business logic.

**Solution**: Validate at API boundaries BEFORE any service code runs.

**Benefits**:
- Automatic 400 responses with field-level error details
- Self-documenting API contracts
- Type-safe parameter extraction
- No manual JSON parsing

**Example**: Without Pydantic validation, `{"priority": "super-high"}` would cause a crash when converting to Priority enum. With Pydantic, it returns 400 immediately: "Input should be 'low', 'medium' or 'high'".

### Tier 2 (DTO) - Flexibility in Services

**Problem solved**: A stored node and a domain model are not the same shape (enum member values, ISO temporals, JSON-encoded offsets), and a service sometimes assembles a new entity field by field before it exists.

**Solution**: The mutable DTO is the persistence shape. `from_dict` reads stored properties into typed fields, `to_dict` writes them back, and a service may set a field while building a new entity before handing it to the create door.

> **An update never mutates a DTO.** An update is a patch of the fields it changes: a `*UpdateIntent` or `RawChanges` through the service contract, materialized once at `backend.update` (see [the typed write boundary](#the-typed-write-boundary--update-intents-and-raw-patches-adr-066) below), and a status change goes through `update_with_status_guard` (ADR-087). Intelligence services do not mutate DTOs either: see [Intelligence is the exception](#intelligence-is-the-exception-no-dto-mutation).

**Benefits**:
- Clean database serialization (to_dict / from_dict)
- A new entity can be assembled before it is frozen
- Separation from business logic
- Graph-native design (relationships separate from properties)

**Example**: Completing a task writes a patch, `status` plus its `completion_date` stamp, through `update_with_status_guard`; the write decides the stamp from the status the node holds under its lock. No DTO is read, changed and written back whole.

### Tier 3 (Domain) - Business Logic Safety

**Problem solved**: Business logic needs immutability guarantees and semantic correctness.

**Solution**: Frozen dataclasses with business logic methods.

**Benefits**:
- Immutability prevents accidental mutations
- Business logic methods (is_overdue, days_remaining, calculate_learning_impact)
- Protocol-based type safety (`DomainModelProtocol`)
- Used by intelligence services for calculations

**Example**: `task.is_overdue()` combines due date and status using domain logic. This logic belongs in the domain model, not spread across services.

### Intelligence is the Exception (No DTO Mutation)

**Core Principle:** "Intelligence services compute, callers apply."

The mutable DTO above is the persistence shape. An intelligence service that computes
entity fields does NOT mutate a DTO: it returns a typed frozen result carrying only the fields it
produces, and the caller applies it with `dataclasses.replace()` on the frozen domain model. This
closes the risk ADR-035 flagged when it kept Tier 3 frozen models for complex domains: "Intelligence
services would operate on mutable DTOs (risky)".

No service computes entity fields today: a task's inferred knowledge is an inferred
`APPLIES_KNOWLEDGE` edge written by Ku grounding (`TaskGroundingService`), so nothing lands on the
entity to apply. ADR-065 records the keyword inference that was this contract's one implementation.

**See:** [ADR-065](../decisions/ADR-065-functional-inference-contract.md) — the contract and its supersession.

### Trade-off: Conversion Boilerplate

**Cost**: Each tier requires converter functions (`request_to_dto`, `dto_to_domain`, `domain_to_dto`).

**Benefit**: Clear separation of concerns - each tier has a single responsibility.

**Mitigation**: The domain-first hierarchy reduces boilerplate:
- `to_dict()` chains via `super()` -- EntityDTO serializes 18 fields, UserOwnedDTO adds 3, TaskDTO adds 25
- `from_dict()` uses `dto_from_dict()` generic helper that filters data to only fields on the dataclass
- `to_dto()` / `from_dto()` methods on domain models utilize the `domain_to_dto()` generic helper. This eliminates repetitive field mapping, automatically handles deep immutability unwrapping (like `MappingProxyType`), and enforces structural integrity.

## Complete Example: Following a Request

See [DATA_FLOW_WALKTHROUGH.md](../tutorials/DATA_FLOW_WALKTHROUGH.md) for one Task create and read followed through the code, showing:
- Every stop, by symbol and file
- The node the graph stores and the response the client gets
- Where a request's relationship lists go (graph-native design)
- Where DTOs live, and that this path has none

## Pattern Selection (Two Patterns)

SKUEL uses two approved patterns: **Domain-First (Pattern A)** for most domains, **Two-Tier (Pattern B)** for simple bookkeeping.

| Pattern | Files | Tiers | Use For | Domains |
|---------|-------|-------|---------|---------|
| **Domain-First** | Per-domain model + per-domain DTO | Pydantic -> DTO -> Entity hierarchy | All 25 EntityType domains | Tasks, Goals, Habits, Events, Choices, Principles, KU, PS, LP, Reports, LifePath |
| **B: Two-Tier** | 2 | Pydantic -> DTO | Simple CRUD, minimal logic | Finance (1 domain) |

**Decision Matrix:**
```
Does the domain have 3+ business logic methods?
+-- YES -> Pattern A (Domain-First)  [Default]
+-- NO  -> Is domain admin-only bookkeeping?
    +-- YES -> Pattern B (Two-Tier)   [Exception]
    +-- NO  -> Pattern A (Domain-First) [Default]
```

**Key enum renames (February 2026):**
- `KuType` -> `EntityType` (15 values at the time; the enum has since grown to 25)
- `KuStatus` -> `EntityStatus` (14 values)
- `ku_enums.py` was deleted and split into 8 domain-specific enum files (Feb 2026); EntityType/EntityStatus live in `entity_enums.py`
- `ku_type` field and Neo4j property renamed to `entity_type` (March 2026); `parent_ku_uid` renamed to `parent_entity_uid`

**See:** [ADR-035](../decisions/ADR-035-tier-selection-guidelines.md), [ADR-041](../decisions/ADR-041-unified-ku-model.md)

## See Also

- [DATA_FLOW_WALKTHROUGH.md](../tutorials/DATA_FLOW_WALKTHROUGH.md) - Complete step-by-step example
- [Model Architecture](../architecture/MODEL_ARCHITECTURE.md) - Class hierarchy, directory layout, three-tier flow
- [Enum Architecture](../architecture/ENUM_ARCHITECTURE.md) - Enum landscape and dynamic patterns
- [Protocol-Based Architecture](#protocol-based-architecture) in CLAUDE.md
- [Unified User Architecture](../architecture/UNIFIED_USER_ARCHITECTURE.md)
- [DOMAIN_PATTERNS_CATALOG.md](DOMAIN_PATTERNS_CATALOG.md) - Complete per-domain examples
