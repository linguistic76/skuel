"""
Entity Enums - Core Identity, Lifecycle, and Domain Classification
===================================================================

Core enums for entity type discrimination, processing lifecycle,
content origin, and domain classification.

Organized in 5 sections:
1. Core Identity: EntityType, ContentOrigin (4 tiers), Subsystem (7 functional subsystems)
2. Processing Lifecycle: EntityStatus
3. Domain Classification: Domain, NonEntityDomain, DomainIdentifier
4. Analytics: AnalyticsDomain, AnalyticsPeriod
5. Access Control: ContentScope, Context
"""

from __future__ import annotations

from enum import StrEnum
from functools import cache
from typing import Final, Literal

# =============================================================================
# 1. CORE IDENTITY
# =============================================================================

#: An Activity Domain's plural slug — what ``EntityType.plural_slug`` answers, so a
#: mapping keyed by the six (``ActivityServices``) takes it as a key.
type ActivitySlug = Literal["tasks", "goals", "habits", "events", "choices", "principles"]


class EntityType(StrEnum):
    """
    Type of Entity — 25 entity types in SKUEL.

    Discriminator for the `entity_type` field on Entity.

    Entity types (alphabetical):
        ACTIVITY_REPORT      → AI/human feedback about activity patterns
        CHOICE               → A decision you make
        CHOICE_TEMPLATE      → PS-owned template that spawns Choice instances on engagement
        ENTRY_REPORT         → Teacher or AI report on an exercise submission
        EVENT                → Something you attend
        EVENT_TEMPLATE       → PS-owned template that spawns Event instances on engagement
        EXERCISE             → Instruction template for practicing curriculum
        FORM_SUBMISSION      → User response to a FormTemplate
        FORM_TEMPLATE        → General-purpose form definition (admin-created)
        GOAL                 → Where you're heading
        GOAL_TEMPLATE        → PS-owned template that spawns Goal instances on engagement
        HABIT                → What you practice
        HABIT_TEMPLATE       → PS-owned template that spawns Habit instances on engagement
        INTERACTION          → Situated learning-loop event (User Interaction Contract)
        KU                   → Atomic knowledge unit (concept, state, principle)
        LEARNING_PATH        → Ordered sequence of path steps
        LIFE_PATH            → Your life direction
        PATH_STEP            → THE curriculum content entity (composes Kus, sits in learning paths)
        PRINCIPLE            → What you believe
        PRINCIPLE_TEMPLATE   → PS-owned template that spawns Principle instances on engagement
        RESOURCE             → Books, talks, films, music (admin-only)
        REVISED_EXERCISE     → Targeted revision instructions after feedback
        TASK                 → What needs doing
        TASK_TEMPLATE        → PS-owned template that spawns Task instances on engagement
        USER_ENTRY           → Unified user-authored content (ADR-054)

    Any PathStep can organize other PathSteps via ORGANIZES relationships (emergent
    identity — no separate MOC type needed).

    Content origin tiers (A-D): `content_origin()`, backed by
    `_CONTENT_ORIGIN_BY_TYPE` in this file — the authority, since the method reads it
    directly. `ContentOrigin` documents what the four tiers mean. The list that used
    to sit here was a hand-transcription of that dict and had drifted on two members.
    Two prose enumerations are kept on purpose (`CLAUDE.md` and
    `docs/architecture/ENUM_ARCHITECTURE.md`); both are pinned to this dict by
    `tests/unit/docs/test_content_origin_docs.py`, which discovers any such table
    rather than knowing those two by name. Add a tier table and it is checked;
    otherwise point at `content_origin()` rather than restating membership.

    Ownership rules:
        Curriculum (KU, PS, LP, Exercise) + Activity Templates (6) + Resource +
            FormTemplate:      user_uid = None (shared content, admin/teacher-created)
        Content processing:    user_uid = student/teacher (user-owned)
        Activity (6):          user_uid = student (user-owned)
        Destination:           user_uid = student (user-owned)
        FormSubmission:        user_uid = student (user-owned)
        Interaction:           user_uid = student (user-owned, audit record)
    """

    # Curriculum (admin-created, shared)
    KU = "ku"
    PATH_STEP = "path_step"
    LEARNING_PATH = "learning_path"
    EXERCISE = "exercise"

    # Revision cycle (teacher-owned, student-targeted)
    REVISED_EXERCISE = "revised_exercise"

    # General-purpose forms (admin-created template, user-owned submissions)
    FORM_TEMPLATE = "form_template"
    FORM_SUBMISSION = "form_submission"

    # Curated external content (admin-created, shared)
    RESOURCE = "resource"

    # Content processing (user-owned, derivation chain)
    ACTIVITY_REPORT = "activity_report"
    ENTRY_REPORT = "entry_report"

    # Unified user-authored content (ADR-054) — collapses the former
    # EXERCISE_SUBMISSION, JE_INPUT, JE_OUTPUT into one type. Dispatch
    # driven by `Pipeline` field, not entity_type.
    USER_ENTRY = "user_entry"

    # Activity (user-owned)
    TASK = "task"
    GOAL = "goal"
    HABIT = "habit"
    EVENT = "event"
    CHOICE = "choice"
    PRINCIPLE = "principle"

    # Activity Templates (PS-owned, admin/teacher-authored, spawn Activity instances on engagement)
    TASK_TEMPLATE = "task_template"
    GOAL_TEMPLATE = "goal_template"
    HABIT_TEMPLATE = "habit_template"
    EVENT_TEMPLATE = "event_template"
    CHOICE_TEMPLATE = "choice_template"
    PRINCIPLE_TEMPLATE = "principle_template"

    # Interaction audit (user-owned, situated learning-loop event)
    INTERACTION = "interaction"

    # Destination
    LIFE_PATH = "life_path"

    # -------------------------------------------------------------------------
    # Display
    # -------------------------------------------------------------------------

    def get_display_name(self) -> str:
        """Get human-readable display name for UI."""
        return _ENTITY_TYPE_DISPLAY_NAMES[self]

    def plural_slug(self) -> ActivitySlug:
        """An Activity Domain's plural name: ``"tasks"`` for ``TASK``.

        The one word that is at once the domain's route segment (``/tasks``), its
        ``Services`` field (``services.tasks``) and its ``Domain`` value
        (``kind_domain()``). Only the six Activity Domains have one; raises
        ValueError otherwise — another type's route segment, service field and wire
        name are not the same word (``/revised-exercises``, ``revised_exercises``).
        """
        try:
            return _ACTIVITY_PLURAL_SLUGS[self]
        except KeyError:
            raise ValueError(f"{self!r} is not an Activity Domain type") from None

    def get_plural_display_name(self) -> str:
        """An Activity Domain's plural title: ``"Tasks"`` for ``TASK``.

        Only valid for the six Activity Domains; raises ValueError otherwise.
        """
        try:
            return _ACTIVITY_PLURAL_DISPLAY_NAMES[self]
        except KeyError:
            raise ValueError(f"{self!r} is not an Activity Domain type") from None

    # -------------------------------------------------------------------------
    # Group classification
    # -------------------------------------------------------------------------

    def is_knowledge(self) -> bool:
        """Check if this is curriculum knowledge content (PathStep or Ku)."""
        return self in _KNOWLEDGE_TYPES

    def is_applied_knowledge(self) -> bool:
        """True for instruction/revision templates — Exercise and RevisedExercise.

        Applied knowledge entities are subordinate to PathStep in the knowledge
        hierarchy: PathStep IS knowledge; Exercise and RevisedExercise are how
        that knowledge is practised and revised. This is the same structural
        relationship as Goal.fulfills_goal_uid (sub-goal under parent goal),
        held by the ``HAS_EXERCISE`` edge rather than a scoring/enrichment field.
        """
        return self in _APPLIED_KNOWLEDGE_TYPES

    def is_curriculum_structure(self) -> bool:
        """Check if this is curriculum organisational structure (LearningPath only).

        Note: Exercise is NOT curriculum structure — it is applied knowledge
        subordinate to PathStep. Use is_applied_knowledge() for Exercise/RevisedExercise.
        """
        return self in _CURRICULUM_STRUCTURE_TYPES

    def is_activity(self) -> bool:
        """Check if this is a user activity domain."""
        return self in _ACTIVITY_TYPES

    @classmethod
    def activity_types(cls) -> tuple[EntityType, ...]:
        """The six Activity Domain types, in declaration order: Task, Goal, Habit,
        Event, Choice, Principle."""
        return _ACTIVITY_TYPES_IN_ORDER

    def is_activity_template(self) -> bool:
        """Check if this is one of the 6 PS-owned Activity Template types."""
        return self in _ACTIVITY_TEMPLATE_TYPES

    def instance_type(self) -> EntityType:
        """Return the Activity instance type spawned by this template.

        Only valid for the 6 Activity Template types; raises ValueError otherwise.
        """
        try:
            return _TEMPLATE_TO_INSTANCE[self]
        except KeyError:
            raise ValueError(f"{self!r} is not an Activity Template type") from None

    def template_type(self) -> EntityType:
        """Return the Activity Template type that spawns this instance type.

        Only valid for the 6 Activity Domain instance types; raises ValueError otherwise.
        """
        try:
            return _INSTANCE_TO_TEMPLATE[self]
        except KeyError:
            raise ValueError(f"{self!r} is not an Activity Domain instance type") from None

    def is_destination(self) -> bool:
        """Check if this is the life path destination."""
        return self == EntityType.LIFE_PATH

    def is_content_processing(self) -> bool:
        """Check if this is in the content processing chain (submissions + reports)."""
        return self in _CONTENT_PROCESSING_TYPES

    def content_origin(self) -> ContentOrigin:
        """Return the content origin tier (A-D) for this EntityType."""
        return _CONTENT_ORIGIN_BY_TYPE[self]

    def subsystem(self) -> Subsystem:
        """Return the primary functional Subsystem (SEVEN_SUBSYSTEMS.md) for this EntityType."""
        return _SUBSYSTEM_BY_TYPE[self]

    def subsystems(self) -> frozenset[Subsystem]:
        """Return all functional Subsystems this EntityType belongs to (SEVEN_SUBSYSTEMS.md).

        Most types belong to one subsystem; ``EntityType.EXERCISE`` belongs to both
        ``CURRICULUM`` (as authored curriculum) and ``LEARNING_LOOP`` (as the seed of the loop).
        """
        return _SUBSYSTEMS_BY_TYPE.get(self, frozenset({_SUBSYSTEM_BY_TYPE[self]}))

    def kind_domain(self) -> Domain:
        """The system ``Domain`` naming what kind of entity this is.

        Ku is knowledge; the rest of the curriculum is learning; each activity is
        its own domain; a user entry and both reports are reports; everything
        else is system. Never a subject area — what an entity is ABOUT is its
        ``domain`` field, a different question.
        """
        return _KIND_DOMAIN_BY_TYPE[self]

    # -------------------------------------------------------------------------
    # Ownership
    # -------------------------------------------------------------------------

    def requires_user_uid(self) -> bool:
        """Check if this EntityType requires a user_uid (ownership)."""
        return self.is_user_owned()

    def is_user_owned(self) -> bool:
        """Check if this EntityType represents user-owned content (subclasses UserOwnedEntity)."""
        return self in _user_owned_types()

    def is_addressed(self) -> bool:
        """Whether an entity of this type is addressed to a user who does not own it.

        A RevisedExercise is owned by the teacher who sent it and addressed to the
        student whose submission it answers (its ``student_uid``, ADR-091 S1), so its
        readers are its owner and its addressee. A report is addressed to its owner.
        """
        return self in _ADDRESSED_TYPES

    # -------------------------------------------------------------------------
    # Derivation chain
    # -------------------------------------------------------------------------

    def is_derived(self) -> bool:
        """Check if this EntityType is derived from another Entity (has parent)."""
        return self in {
            EntityType.USER_ENTRY,
            EntityType.FORM_SUBMISSION,
            EntityType.ACTIVITY_REPORT,
            EntityType.ENTRY_REPORT,
            EntityType.REVISED_EXERCISE,
        }

    def is_processable(self) -> bool:
        """Check if this EntityType goes through a processing pipeline."""
        return self in {
            EntityType.USER_ENTRY,
            EntityType.ACTIVITY_REPORT,
        }

    # -------------------------------------------------------------------------
    # Status validation
    # -------------------------------------------------------------------------

    def valid_statuses(self) -> frozenset[EntityStatus]:
        """Return the set of EntityStatus values valid for this EntityType."""
        return _VALID_STATUSES_BY_TYPE[self]

    def default_status(self) -> EntityStatus:
        """Return the default status for this EntityType."""
        return _DEFAULT_STATUS_BY_TYPE[self]

    # -------------------------------------------------------------------------
    # String parsing (for DSL and ingestion)
    # -------------------------------------------------------------------------

    @classmethod
    def from_string(cls, text: str) -> EntityType | None:
        """
        Parse EntityType from string (case-insensitive, alias-aware).

        Canonical DSL shorthands: "ps" → PATH_STEP, "lp" → LEARNING_PATH,
        "ku"/"knowledge" → KU, "book"/"film"/"talk" → RESOURCE, "step" → PATH_STEP.
        """
        normalized = text.strip().lower().replace("-", "_").replace(" ", "_")
        return _ENTITY_TYPE_ALIASES.get(normalized)


# EntityType lookup tables (module-level for performance)
_ENTITY_TYPE_DISPLAY_NAMES: dict[EntityType, str] = {
    EntityType.KU: "Knowledge Unit",
    EntityType.RESOURCE: "Resource",
    EntityType.PATH_STEP: "PathStep",
    EntityType.LEARNING_PATH: "Learning Path",
    EntityType.ACTIVITY_REPORT: "Activity Report",
    EntityType.ENTRY_REPORT: "Entry Report",
    EntityType.TASK: "Task",
    EntityType.GOAL: "Goal",
    EntityType.HABIT: "Habit",
    EntityType.EVENT: "Event",
    EntityType.CHOICE: "Choice",
    EntityType.PRINCIPLE: "Principle",
    EntityType.EXERCISE: "Exercise",
    EntityType.REVISED_EXERCISE: "Revision request",
    EntityType.FORM_TEMPLATE: "Form Template",
    EntityType.FORM_SUBMISSION: "Form Submission",
    EntityType.INTERACTION: "Interaction",
    EntityType.LIFE_PATH: "Life Path",
    EntityType.USER_ENTRY: "User Entry",
    EntityType.TASK_TEMPLATE: "Task Template",
    EntityType.GOAL_TEMPLATE: "Goal Template",
    EntityType.HABIT_TEMPLATE: "Habit Template",
    EntityType.EVENT_TEMPLATE: "Event Template",
    EntityType.CHOICE_TEMPLATE: "Choice Template",
    EntityType.PRINCIPLE_TEMPLATE: "Principle Template",
}

_KNOWLEDGE_TYPES = frozenset({EntityType.PATH_STEP, EntityType.KU})
_APPLIED_KNOWLEDGE_TYPES = frozenset({EntityType.EXERCISE, EntityType.REVISED_EXERCISE})
_CURRICULUM_STRUCTURE_TYPES = frozenset({EntityType.LEARNING_PATH})
_CONTENT_PROCESSING_TYPES = frozenset(
    {
        EntityType.USER_ENTRY,
        EntityType.ACTIVITY_REPORT,
        EntityType.ENTRY_REPORT,
    }
)
_ACTIVITY_TYPES = frozenset(
    {
        EntityType.TASK,
        EntityType.GOAL,
        EntityType.HABIT,
        EntityType.EVENT,
        EntityType.CHOICE,
        EntityType.PRINCIPLE,
    }
)
_ACTIVITY_TYPES_IN_ORDER: tuple[EntityType, ...] = tuple(
    entity_type for entity_type in EntityType if entity_type in _ACTIVITY_TYPES
)
# The Activity Domains' plural names — read by ``EntityType.plural_slug`` and
# ``EntityType.get_plural_display_name``.
_ACTIVITY_PLURAL_SLUGS: dict[EntityType, ActivitySlug] = {
    EntityType.TASK: "tasks",
    EntityType.GOAL: "goals",
    EntityType.HABIT: "habits",
    EntityType.EVENT: "events",
    EntityType.CHOICE: "choices",
    EntityType.PRINCIPLE: "principles",
}
_ACTIVITY_PLURAL_DISPLAY_NAMES: dict[EntityType, str] = {
    EntityType.TASK: "Tasks",
    EntityType.GOAL: "Goals",
    EntityType.HABIT: "Habits",
    EntityType.EVENT: "Events",
    EntityType.CHOICE: "Choices",
    EntityType.PRINCIPLE: "Principles",
}
_ACTIVITY_TEMPLATE_TYPES = frozenset(
    {
        EntityType.TASK_TEMPLATE,
        EntityType.GOAL_TEMPLATE,
        EntityType.HABIT_TEMPLATE,
        EntityType.EVENT_TEMPLATE,
        EntityType.CHOICE_TEMPLATE,
        EntityType.PRINCIPLE_TEMPLATE,
    }
)
_TEMPLATE_TO_INSTANCE: dict[EntityType, EntityType] = {
    EntityType.TASK_TEMPLATE: EntityType.TASK,
    EntityType.GOAL_TEMPLATE: EntityType.GOAL,
    EntityType.HABIT_TEMPLATE: EntityType.HABIT,
    EntityType.EVENT_TEMPLATE: EntityType.EVENT,
    EntityType.CHOICE_TEMPLATE: EntityType.CHOICE,
    EntityType.PRINCIPLE_TEMPLATE: EntityType.PRINCIPLE,
}
_INSTANCE_TO_TEMPLATE: dict[EntityType, EntityType] = {
    v: k for k, v in _TEMPLATE_TO_INSTANCE.items()
}


@cache
def _user_owned_types() -> frozenset[EntityType]:
    """Derive user-owned EntityTypes from the registered UserOwnedEntity hierarchy.

    Fails closed if any EntityType member has no registered model in
    ``ENTITY_TYPE_CLASS_MAP`` so an omitted import can never silently downgrade
    owner-scoped data to shared access.
    """
    from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
    from core.models.user_owned_entity import UserOwnedEntity

    missing = [et for et in EntityType if et not in ENTITY_TYPE_CLASS_MAP]
    if missing:
        names = ", ".join(et.name for et in missing)
        raise RuntimeError(
            f"Unregistered EntityType(s) in ENTITY_TYPE_CLASS_MAP: {names} — "
            "cannot determine ownership"
        )
    return frozenset(
        entity_type
        for entity_type in EntityType
        if issubclass(ENTITY_TYPE_CLASS_MAP[entity_type], UserOwnedEntity)
    )


_ADDRESSED_TYPES = frozenset({EntityType.REVISED_EXERCISE})


class ContentOrigin(StrEnum):
    """
    Content origin tier — classifies entity types by where content comes from
    and what role it plays in the system.

    Four tiers:
        CURATED      (A) → Admin-curated resources, used by Askesis
        CURRICULUM   (B) → Curriculum structure and organization
        USER_CREATED (C) → User-generated content (activities, submissions, journals)
        REPORT       (D) → Reports/assessments that act on user content
    """

    CURATED = "curated"
    CURRICULUM = "curriculum"
    USER_CREATED = "user_created"
    REPORT = "report"


_CONTENT_ORIGIN_BY_TYPE: dict[EntityType, ContentOrigin] = {
    # A — Admin-curated resources
    EntityType.RESOURCE: ContentOrigin.CURATED,
    EntityType.FORM_TEMPLATE: ContentOrigin.CURATED,
    # B — Curriculum structure and organization
    EntityType.KU: ContentOrigin.CURRICULUM,
    EntityType.PATH_STEP: ContentOrigin.CURRICULUM,
    EntityType.LEARNING_PATH: ContentOrigin.CURRICULUM,
    EntityType.EXERCISE: ContentOrigin.CURRICULUM,
    EntityType.REVISED_EXERCISE: ContentOrigin.USER_CREATED,
    # Activity Templates — PS-owned curriculum content authored by admin/teacher
    EntityType.TASK_TEMPLATE: ContentOrigin.CURRICULUM,
    EntityType.GOAL_TEMPLATE: ContentOrigin.CURRICULUM,
    EntityType.HABIT_TEMPLATE: ContentOrigin.CURRICULUM,
    EntityType.EVENT_TEMPLATE: ContentOrigin.CURRICULUM,
    EntityType.CHOICE_TEMPLATE: ContentOrigin.CURRICULUM,
    EntityType.PRINCIPLE_TEMPLATE: ContentOrigin.CURRICULUM,
    # C — User-generated content
    EntityType.TASK: ContentOrigin.USER_CREATED,
    EntityType.GOAL: ContentOrigin.USER_CREATED,
    EntityType.HABIT: ContentOrigin.USER_CREATED,
    EntityType.EVENT: ContentOrigin.USER_CREATED,
    EntityType.CHOICE: ContentOrigin.USER_CREATED,
    EntityType.PRINCIPLE: ContentOrigin.USER_CREATED,
    EntityType.FORM_SUBMISSION: ContentOrigin.USER_CREATED,
    EntityType.INTERACTION: ContentOrigin.USER_CREATED,
    EntityType.LIFE_PATH: ContentOrigin.USER_CREATED,
    EntityType.USER_ENTRY: ContentOrigin.USER_CREATED,  # ADR-054
    # D — Reports that act on user content
    EntityType.ACTIVITY_REPORT: ContentOrigin.REPORT,
    EntityType.ENTRY_REPORT: ContentOrigin.REPORT,
}


class Subsystem(StrEnum):
    """
    Top-level functional subsystems (docs/architecture/SEVEN_SUBSYSTEMS.md).

    Coarse ontological rollup of all 25 EntityTypes plus cross-cutting
    context and interpretation systems:
        KU            → Atomic knowledge units and curated resources
        CURRICULUM    → Composed curriculum (PathStep, LearningPath, Exercise, Activity Templates)
        ACTIVITY      → User-authored life data (6 Activity Domains, LifePath)
        LEARNING_LOOP → Exercise → UserEntry → EntryReport → RevisedExercise (+ ActivityReport, Interaction)
        USER          → Person, identity, authorship, UserContext (non-Entity)
        GROUPS        → Cohorts, sharing containers, Forms
        ASKESIS       → Pedagogical guide / interpretation layer (non-Entity)
    """

    KU = "ku"
    CURRICULUM = "curriculum"
    ACTIVITY = "activity"
    LEARNING_LOOP = "learning_loop"
    USER = "user"
    GROUPS = "groups"
    ASKESIS = "askesis"


_SUBSYSTEM_BY_TYPE: dict[EntityType, Subsystem] = {
    # 1. Ku
    EntityType.KU: Subsystem.KU,
    EntityType.RESOURCE: Subsystem.KU,
    # 2. Curriculum Domains (Exercise is authored here and seeds the Learning Loop)
    EntityType.PATH_STEP: Subsystem.CURRICULUM,
    EntityType.LEARNING_PATH: Subsystem.CURRICULUM,
    EntityType.EXERCISE: Subsystem.CURRICULUM,
    EntityType.TASK_TEMPLATE: Subsystem.CURRICULUM,
    EntityType.GOAL_TEMPLATE: Subsystem.CURRICULUM,
    EntityType.HABIT_TEMPLATE: Subsystem.CURRICULUM,
    EntityType.EVENT_TEMPLATE: Subsystem.CURRICULUM,
    EntityType.CHOICE_TEMPLATE: Subsystem.CURRICULUM,
    EntityType.PRINCIPLE_TEMPLATE: Subsystem.CURRICULUM,
    # 3. Activity Domains
    EntityType.TASK: Subsystem.ACTIVITY,
    EntityType.GOAL: Subsystem.ACTIVITY,
    EntityType.HABIT: Subsystem.ACTIVITY,
    EntityType.EVENT: Subsystem.ACTIVITY,
    EntityType.CHOICE: Subsystem.ACTIVITY,
    EntityType.PRINCIPLE: Subsystem.ACTIVITY,
    EntityType.LIFE_PATH: Subsystem.ACTIVITY,
    # 4. Learning Loop
    EntityType.USER_ENTRY: Subsystem.LEARNING_LOOP,
    EntityType.ENTRY_REPORT: Subsystem.LEARNING_LOOP,
    EntityType.ACTIVITY_REPORT: Subsystem.LEARNING_LOOP,
    EntityType.REVISED_EXERCISE: Subsystem.LEARNING_LOOP,
    EntityType.INTERACTION: Subsystem.LEARNING_LOOP,
    # 6. Groups
    EntityType.FORM_TEMPLATE: Subsystem.GROUPS,
    EntityType.FORM_SUBMISSION: Subsystem.GROUPS,
}

# Explicit multi-subsystem memberships (SEVEN_SUBSYSTEMS.md): Exercise is authored
# curriculum and simultaneously seeds the four-phase Learning Loop.
_SUBSYSTEMS_BY_TYPE: dict[EntityType, frozenset[Subsystem]] = {
    EntityType.EXERCISE: frozenset({Subsystem.CURRICULUM, Subsystem.LEARNING_LOOP}),
}

_ENTITY_TYPE_ALIASES: dict[str, EntityType] = {
    # Canonical values
    "ku": EntityType.KU,
    "resource": EntityType.RESOURCE,
    "path_step": EntityType.PATH_STEP,
    "learning_path": EntityType.LEARNING_PATH,
    "activity_report": EntityType.ACTIVITY_REPORT,
    "entry_report": EntityType.ENTRY_REPORT,
    "task": EntityType.TASK,
    "goal": EntityType.GOAL,
    "habit": EntityType.HABIT,
    "event": EntityType.EVENT,
    "choice": EntityType.CHOICE,
    "principle": EntityType.PRINCIPLE,
    "life_path": EntityType.LIFE_PATH,
    # Shorthand aliases
    "knowledge": EntityType.KU,  # friendly @context spelling for ku
    "book": EntityType.RESOURCE,
    "film": EntityType.RESOURCE,
    "talk": EntityType.RESOURCE,
    "ps": EntityType.PATH_STEP,
    "step": EntityType.PATH_STEP,
    "lp": EntityType.LEARNING_PATH,
    "path": EntityType.LEARNING_PATH,
    "exercise": EntityType.EXERCISE,
    "revised_exercise": EntityType.REVISED_EXERCISE,
    "form_template": EntityType.FORM_TEMPLATE,
    "form_submission": EntityType.FORM_SUBMISSION,
    "form": EntityType.FORM_TEMPLATE,
    "interaction": EntityType.INTERACTION,
    "ia": EntityType.INTERACTION,  # UID prefix alias
    "lifepath": EntityType.LIFE_PATH,
    # ADR-054 unified user-authored content — pre-collapse strings redirect to USER_ENTRY
    "user_entry": EntityType.USER_ENTRY,
    "ue": EntityType.USER_ENTRY,
    "exercise_submission": EntityType.USER_ENTRY,
    "je_input": EntityType.USER_ENTRY,
    "je_output": EntityType.USER_ENTRY,
    # Activity Templates
    "task_template": EntityType.TASK_TEMPLATE,
    "goal_template": EntityType.GOAL_TEMPLATE,
    "habit_template": EntityType.HABIT_TEMPLATE,
    "event_template": EntityType.EVENT_TEMPLATE,
    "choice_template": EntityType.CHOICE_TEMPLATE,
    "principle_template": EntityType.PRINCIPLE_TEMPLATE,
}


# =============================================================================
# 2. PROCESSING LIFECYCLE
# =============================================================================


class EntityStatus(StrEnum):
    """
    Processing lifecycle status for an Entity.

    14 values covering all lifecycle patterns across all EntityTypes.

    Content processing lifecycle:
        DRAFT -> SUBMITTED -> QUEUED -> PROCESSING -> COMPLETED / FAILED
                                                        |
                                                 REVISION_REQUESTED -> resubmit

    Activity lifecycle:
        DRAFT -> SCHEDULED -> ACTIVE -> PAUSED -> COMPLETED
                    |           |         |
                    |           +-> BLOCKED -> ACTIVE
                    |           |
                    +-> POSTPONED   +-> CANCELLED / FAILED

    Terminal states: COMPLETED, FAILED, CANCELLED, ARCHIVED

    Use `can_transition_to(target, entity_type)` for type-aware validation.
    """

    DRAFT = "draft"
    SUBMITTED = "submitted"
    QUEUED = "queued"
    PROCESSING = "processing"
    SCHEDULED = "scheduled"
    ACTIVE = "active"
    PAUSED = "paused"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    POSTPONED = "postponed"
    REVISION_REQUESTED = "revision_requested"
    ARCHIVED = "archived"

    def get_display_name(self) -> str:
        """Get human-readable display name for UI."""
        return _ENTITY_STATUS_DISPLAY_NAMES[self]

    def get_color(self) -> str:
        """Get hex color for UI rendering."""
        return _ENTITY_STATUS_COLORS[self]

    def get_badge_class(self) -> str:
        """Get Tailwind badge classes for status display."""
        return _ENTITY_STATUS_BADGE_CLASSES.get(self, "bg-muted text-foreground/70 border-border")

    def get_border_class(self) -> str:
        """Get Tailwind border-left class for status card borders."""
        return _ENTITY_STATUS_BORDER_CLASSES.get(self, "border-l-border")

    def get_text_class(self) -> str:
        """Get Tailwind text color class for status display."""
        return _ENTITY_STATUS_TEXT_CLASSES.get(self, "text-muted-foreground")

    def get_search_synonyms(self) -> tuple[str, ...]:
        """Return search terms that match this status."""
        return _ENTITY_STATUS_SEARCH_SYNONYMS.get(self, ())

    def get_search_description(self) -> str:
        """Human-readable description for search UI."""
        return _ENTITY_STATUS_SEARCH_DESCRIPTIONS.get(self, "")

    @classmethod
    def from_string(cls, text: str) -> EntityStatus | None:
        """Parse EntityStatus from string (case-insensitive, alias-aware).

        Supports aliases for user-uploaded data where non-canonical values
        may appear (e.g., "pending" -> DRAFT).
        """
        normalized = text.strip().lower().replace("-", "_").replace(" ", "_")
        return _ENTITY_STATUS_ALIASES.get(normalized)

    @classmethod
    def from_search_text(cls, text: str) -> list[EntityStatus]:
        """Find matching statuses from search text."""
        text_lower = text.lower()
        return [
            status
            for status in cls
            if any(synonym in text_lower for synonym in status.get_search_synonyms())
        ]

    def is_terminal(self) -> bool:
        """Check if this is a terminal (non-progressing) status."""
        return self in _TERMINAL_STATUSES

    @classmethod
    def terminal_values(cls) -> frozenset[str]:
        """The terminal statuses as stored values — the set a write-time guard refuses over.

        Derived from the enum's own predicate, so a new terminal status is honoured by
        every guard that keys on this without an edit at the call site.
        """
        return frozenset(status.value for status in _TERMINAL_STATUSES)

    def is_closed(self) -> bool:
        """Ended without being completed: cancelled, failed or archived.

        With ``COMPLETED`` these are the terminal statuses; a status that is not
        terminal is still in play. Every status is exactly one of the three.
        """
        return self in _TERMINAL_STATUSES and self is not EntityStatus.COMPLETED

    @classmethod
    def closed_values(cls) -> frozenset[str]:
        """The closed statuses as stored values, for a query that leaves them out."""
        return frozenset(status.value for status in _TERMINAL_STATUSES if status.is_closed())

    def is_active(self) -> bool:
        """Check if this status indicates active work/processing."""
        return self in _ACTIVE_STATUSES

    def is_pending(self) -> bool:
        """Check if this status indicates pending/waiting state."""
        return self in {
            EntityStatus.DRAFT,
            EntityStatus.SUBMITTED,
            EntityStatus.QUEUED,
            EntityStatus.SCHEDULED,
        }

    def can_transition_to(
        self, target: EntityStatus, entity_type: EntityType | None = None
    ) -> bool:
        """
        Check if transition to target status is valid.

        When entity_type is provided, validates both:
        1. Target is a valid status for that EntityType
        2. The transition itself is allowed

        When entity_type is None, only checks the general transition map.
        """
        if entity_type is not None:
            valid = entity_type.valid_statuses()
            if self not in valid or target not in valid:
                return False
        return target in _VALID_TRANSITIONS.get(self, set())


_ENTITY_STATUS_DISPLAY_NAMES: dict[EntityStatus, str] = {
    EntityStatus.DRAFT: "Draft",
    EntityStatus.SUBMITTED: "Submitted",
    EntityStatus.QUEUED: "Queued",
    EntityStatus.PROCESSING: "Processing",
    EntityStatus.SCHEDULED: "Scheduled",
    EntityStatus.ACTIVE: "Active",
    EntityStatus.PAUSED: "Paused",
    EntityStatus.BLOCKED: "Blocked",
    EntityStatus.COMPLETED: "Completed",
    EntityStatus.FAILED: "Failed",
    EntityStatus.CANCELLED: "Cancelled",
    EntityStatus.POSTPONED: "Postponed",
    EntityStatus.REVISION_REQUESTED: "Revision Requested",
    EntityStatus.ARCHIVED: "Archived",
}

_TERMINAL_STATUSES = frozenset(
    {
        EntityStatus.COMPLETED,
        EntityStatus.FAILED,
        EntityStatus.CANCELLED,
        EntityStatus.ARCHIVED,
    }
)

_ACTIVE_STATUSES = frozenset(
    {
        EntityStatus.SUBMITTED,
        EntityStatus.QUEUED,
        EntityStatus.PROCESSING,
        EntityStatus.ACTIVE,
        EntityStatus.SCHEDULED,
    }
)

# The statuses a teacher-review entry takes feedback or a revision request from —
# read by the writers' status guards, the review queue's pending set and the
# review page's actions, so a form is never offered the writer would refuse.
# Ordered: the writers hand it to Cypher as a list.
REVIEWABLE_ENTRY_STATUSES: tuple[EntityStatus, ...] = (EntityStatus.SUBMITTED, EntityStatus.ACTIVE)

_ENTITY_STATUS_COLORS: dict[EntityStatus, str] = {
    EntityStatus.DRAFT: "#9CA3AF",  # Light gray
    EntityStatus.SUBMITTED: "#8B5CF6",  # Violet
    EntityStatus.QUEUED: "#A855F7",  # Purple
    EntityStatus.PROCESSING: "#F59E0B",  # Amber
    EntityStatus.SCHEDULED: "#3B82F6",  # Blue
    EntityStatus.ACTIVE: "#06B6D4",  # Cyan
    EntityStatus.PAUSED: "#F59E0B",  # Amber
    EntityStatus.BLOCKED: "#DC2626",  # Red
    EntityStatus.COMPLETED: "#10B981",  # Green
    EntityStatus.FAILED: "#EF4444",  # Red
    EntityStatus.CANCELLED: "#6B7280",  # Gray
    EntityStatus.POSTPONED: "#A855F7",  # Purple
    EntityStatus.REVISION_REQUESTED: "#F97316",  # Orange
    EntityStatus.ARCHIVED: "#9CA3AF",  # Gray
}

_ENTITY_STATUS_BADGE_CLASSES: dict[EntityStatus, str] = {
    EntityStatus.ACTIVE: "bg-green-100 dark:bg-green-400/10 text-green-800 dark:text-green-300 border-green-200 dark:border-green-400/30",
    EntityStatus.COMPLETED: "bg-green-100 dark:bg-green-400/10 text-green-800 dark:text-green-300 border-green-200 dark:border-green-400/30",
    EntityStatus.PAUSED: "bg-yellow-100 dark:bg-yellow-400/10 text-yellow-800 dark:text-yellow-300 border-yellow-200 dark:border-yellow-400/30",
    EntityStatus.SCHEDULED: "bg-blue-100 dark:bg-blue-400/10 text-blue-800 dark:text-blue-300 border-blue-200 dark:border-blue-400/30",
    EntityStatus.BLOCKED: "bg-red-100 dark:bg-red-400/10 text-red-800 dark:text-red-300 border-red-200 dark:border-red-400/30",
    EntityStatus.CANCELLED: "bg-red-100 dark:bg-red-400/10 text-red-800 dark:text-red-300 border-red-200 dark:border-red-400/30",
    EntityStatus.FAILED: "bg-red-100 dark:bg-red-400/10 text-red-800 dark:text-red-300 border-red-200 dark:border-red-400/30",
    EntityStatus.ARCHIVED: "bg-muted text-foreground/70 border-border",
    EntityStatus.DRAFT: "bg-muted text-foreground/70 border-border",
    EntityStatus.POSTPONED: "bg-yellow-100 dark:bg-yellow-400/10 text-yellow-800 dark:text-yellow-300 border-yellow-200 dark:border-yellow-400/30",
    EntityStatus.SUBMITTED: "bg-yellow-100 dark:bg-yellow-400/10 text-yellow-800 dark:text-yellow-300 border-yellow-200 dark:border-yellow-400/30",
    EntityStatus.QUEUED: "bg-yellow-100 dark:bg-yellow-400/10 text-yellow-800 dark:text-yellow-300 border-yellow-200 dark:border-yellow-400/30",
    EntityStatus.PROCESSING: "bg-blue-100 dark:bg-blue-400/10 text-blue-800 dark:text-blue-300 border-blue-200 dark:border-blue-400/30",
    EntityStatus.REVISION_REQUESTED: "bg-yellow-100 dark:bg-yellow-400/10 text-yellow-800 dark:text-yellow-300 border-yellow-200 dark:border-yellow-400/30",
}

_ENTITY_STATUS_TEXT_CLASSES: dict[EntityStatus, str] = {
    EntityStatus.COMPLETED: "text-success",
    EntityStatus.ACTIVE: "text-success",
    EntityStatus.PAUSED: "text-warning",
    EntityStatus.BLOCKED: "text-error",
    EntityStatus.FAILED: "text-error",
    EntityStatus.SCHEDULED: "text-info",
}

_ENTITY_STATUS_BORDER_CLASSES: dict[EntityStatus, str] = {
    EntityStatus.ACTIVE: "border-l-green-500",
    EntityStatus.COMPLETED: "border-l-green-500",
    EntityStatus.PAUSED: "border-l-yellow-500",
    EntityStatus.SCHEDULED: "border-l-blue-500",
    EntityStatus.BLOCKED: "border-l-red-500",
    EntityStatus.FAILED: "border-l-red-500",
    EntityStatus.CANCELLED: "border-l-red-500",
    EntityStatus.DRAFT: "border-l-gray-400",
    EntityStatus.SUBMITTED: "border-l-yellow-500",
    EntityStatus.QUEUED: "border-l-yellow-500",
    EntityStatus.PROCESSING: "border-l-blue-500",
    EntityStatus.POSTPONED: "border-l-yellow-500",
    EntityStatus.REVISION_REQUESTED: "border-l-yellow-500",
    EntityStatus.ARCHIVED: "border-l-gray-400",
}

_ENTITY_STATUS_SEARCH_SYNONYMS: dict[EntityStatus, tuple[str, ...]] = {
    EntityStatus.DRAFT: ("draft", "new", "planning", "unconfirmed"),
    EntityStatus.SUBMITTED: ("submitted", "sent", "turned in"),
    EntityStatus.QUEUED: ("queued", "waiting", "in queue"),
    EntityStatus.PROCESSING: ("processing", "running", "analyzing"),
    EntityStatus.SCHEDULED: ("scheduled", "planned", "upcoming", "queued"),
    EntityStatus.ACTIVE: ("active", "in progress", "working", "current", "ongoing"),
    EntityStatus.PAUSED: ("paused", "on hold", "waiting", "suspended"),
    EntityStatus.BLOCKED: ("blocked", "stuck", "waiting on", "dependent"),
    EntityStatus.COMPLETED: ("completed", "done", "finished", "complete", "achieved"),
    EntityStatus.FAILED: ("failed", "unsuccessful", "not completed"),
    EntityStatus.CANCELLED: ("cancelled", "canceled", "abandoned", "dropped"),
    EntityStatus.POSTPONED: ("postponed", "delayed", "rescheduled", "deferred"),
    EntityStatus.REVISION_REQUESTED: ("revision", "revise", "redo", "resubmit"),
    EntityStatus.ARCHIVED: ("archived", "old", "historical", "past"),
}

_ENTITY_STATUS_SEARCH_DESCRIPTIONS: dict[EntityStatus, str] = {
    EntityStatus.DRAFT: "Not yet scheduled or confirmed",
    EntityStatus.SUBMITTED: "Submitted for processing",
    EntityStatus.QUEUED: "Waiting in processing queue",
    EntityStatus.PROCESSING: "Currently being processed",
    EntityStatus.SCHEDULED: "Scheduled but not started",
    EntityStatus.ACTIVE: "Currently being worked on",
    EntityStatus.PAUSED: "Temporarily paused",
    EntityStatus.BLOCKED: "Blocked by dependency",
    EntityStatus.COMPLETED: "Successfully completed",
    EntityStatus.FAILED: "Failed to complete",
    EntityStatus.CANCELLED: "Cancelled before completion",
    EntityStatus.POSTPONED: "Moved to future time",
    EntityStatus.REVISION_REQUESTED: "Revision requested",
    EntityStatus.ARCHIVED: "No longer active",
}

_ENTITY_STATUS_ALIASES: dict[str, EntityStatus] = {
    # Canonical values
    **{status.value: status for status in EntityStatus},
    # Aliases from user-uploaded data
    "pending": EntityStatus.DRAFT,
    "ready": EntityStatus.SCHEDULED,
    "planned": EntityStatus.SCHEDULED,
    "in_progress": EntityStatus.ACTIVE,
    "in_process": EntityStatus.ACTIVE,
    "todo": EntityStatus.DRAFT,
    "done": EntityStatus.COMPLETED,
    "canceled": EntityStatus.CANCELLED,
}

# General transition map — union of all valid transitions across all EntityTypes.
# Type-specific validation is handled by can_transition_to() + valid_statuses().
_VALID_TRANSITIONS: dict[EntityStatus, set[EntityStatus]] = {
    EntityStatus.DRAFT: {
        EntityStatus.SUBMITTED,
        EntityStatus.SCHEDULED,
        EntityStatus.ACTIVE,
        EntityStatus.COMPLETED,
        EntityStatus.CANCELLED,
        EntityStatus.ARCHIVED,
    },
    EntityStatus.SUBMITTED: {
        EntityStatus.QUEUED,
        EntityStatus.PROCESSING,
        EntityStatus.FAILED,
    },
    EntityStatus.QUEUED: {
        EntityStatus.PROCESSING,
        EntityStatus.FAILED,
    },
    EntityStatus.PROCESSING: {
        EntityStatus.COMPLETED,
        EntityStatus.FAILED,
    },
    EntityStatus.SCHEDULED: {
        EntityStatus.ACTIVE,
        EntityStatus.COMPLETED,
        EntityStatus.CANCELLED,
        EntityStatus.POSTPONED,
    },
    EntityStatus.ACTIVE: {
        EntityStatus.PAUSED,
        EntityStatus.BLOCKED,
        EntityStatus.COMPLETED,
        EntityStatus.CANCELLED,
        EntityStatus.FAILED,
        EntityStatus.ARCHIVED,
    },
    EntityStatus.PAUSED: {
        EntityStatus.ACTIVE,
        EntityStatus.CANCELLED,
        EntityStatus.ARCHIVED,
    },
    EntityStatus.BLOCKED: {
        EntityStatus.ACTIVE,
        EntityStatus.CANCELLED,
    },
    EntityStatus.COMPLETED: {
        EntityStatus.SUBMITTED,  # reprocessing path
        EntityStatus.REVISION_REQUESTED,
        EntityStatus.ARCHIVED,
    },
    EntityStatus.FAILED: {
        EntityStatus.DRAFT,
        EntityStatus.SUBMITTED,  # reprocessing path
        EntityStatus.CANCELLED,
        EntityStatus.ARCHIVED,
    },
    EntityStatus.CANCELLED: {
        EntityStatus.ARCHIVED,
    },
    EntityStatus.POSTPONED: {
        EntityStatus.DRAFT,
        EntityStatus.SCHEDULED,
        EntityStatus.CANCELLED,
    },
    EntityStatus.REVISION_REQUESTED: {
        EntityStatus.DRAFT,
        EntityStatus.COMPLETED,  # teacher approves without student re-submitting
        EntityStatus.ARCHIVED,
    },
    EntityStatus.ARCHIVED: set(),
}

# Activity Templates share the same minimal authoring lifecycle.
_TEMPLATE_STATUSES: frozenset[EntityStatus] = frozenset(
    {
        EntityStatus.DRAFT,
        EntityStatus.ACTIVE,
        EntityStatus.ARCHIVED,
    }
)

# Valid statuses per EntityType (from plan specification)
_VALID_STATUSES_BY_TYPE: dict[EntityType, frozenset[EntityStatus]] = {
    EntityType.KU: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.RESOURCE: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.PATH_STEP: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.ACTIVE,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.LEARNING_PATH: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.ACTIVE,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    # ActivityReport: generated artifact — written post-generation, always
    # complete. No draft/processing pipeline states exist for it (ruling
    # 2026-07-17: enum map matches the writer, not a speculative lifecycle).
    EntityType.ACTIVITY_REPORT: frozenset({EntityStatus.COMPLETED}),
    EntityType.ENTRY_REPORT: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.TASK: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.SCHEDULED,
            EntityStatus.ACTIVE,
            EntityStatus.PAUSED,
            EntityStatus.BLOCKED,
            EntityStatus.COMPLETED,
            EntityStatus.CANCELLED,
            EntityStatus.POSTPONED,
            EntityStatus.FAILED,
        }
    ),
    EntityType.GOAL: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.ACTIVE,
            EntityStatus.PAUSED,
            EntityStatus.COMPLETED,
            EntityStatus.CANCELLED,
            EntityStatus.FAILED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.HABIT: frozenset(
        {
            EntityStatus.ACTIVE,
            EntityStatus.PAUSED,
            EntityStatus.COMPLETED,
            EntityStatus.CANCELLED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.EVENT: frozenset(
        {
            EntityStatus.SCHEDULED,
            EntityStatus.ACTIVE,
            EntityStatus.COMPLETED,
            EntityStatus.CANCELLED,
        }
    ),
    EntityType.CHOICE: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.ACTIVE,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.PRINCIPLE: frozenset(
        {
            EntityStatus.ACTIVE,
            EntityStatus.PAUSED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.EXERCISE: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.ACTIVE,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.REVISED_EXERCISE: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.ACTIVE,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.FORM_TEMPLATE: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.ACTIVE,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.FORM_SUBMISSION: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.COMPLETED,
            EntityStatus.ARCHIVED,
        }
    ),
    EntityType.LIFE_PATH: frozenset(
        {
            EntityStatus.ACTIVE,
            EntityStatus.ARCHIVED,
        }
    ),
    # ADR-054: UserEntry covers the full content-processing lifecycle —
    # draft submission, queued/processing for pipeline work, teacher-review
    # revision loop, terminal completed/failed/archived.
    EntityType.USER_ENTRY: frozenset(
        {
            EntityStatus.DRAFT,
            EntityStatus.SUBMITTED,
            EntityStatus.QUEUED,
            EntityStatus.PROCESSING,
            EntityStatus.COMPLETED,
            EntityStatus.FAILED,
            EntityStatus.REVISION_REQUESTED,
            EntityStatus.ARCHIVED,
        }
    ),
    # Interaction: immutable learning-loop event record — the outcome lives
    # on its own result_status field (InteractionResult), not EntityStatus.
    # Record-like lifecycle, same as LifePath: exists (ACTIVE) or archived.
    EntityType.INTERACTION: frozenset(
        {
            EntityStatus.ACTIVE,
            EntityStatus.ARCHIVED,
        }
    ),
    # Activity Templates: authoring lifecycle is publish-and-engage.
    # Templates are not "completed" — instances spawned from them are.
    EntityType.TASK_TEMPLATE: _TEMPLATE_STATUSES,
    EntityType.GOAL_TEMPLATE: _TEMPLATE_STATUSES,
    EntityType.HABIT_TEMPLATE: _TEMPLATE_STATUSES,
    EntityType.EVENT_TEMPLATE: _TEMPLATE_STATUSES,
    EntityType.CHOICE_TEMPLATE: _TEMPLATE_STATUSES,
    EntityType.PRINCIPLE_TEMPLATE: _TEMPLATE_STATUSES,
}

_DEFAULT_STATUS_BY_TYPE: dict[EntityType, EntityStatus] = {
    EntityType.KU: EntityStatus.COMPLETED,
    EntityType.RESOURCE: EntityStatus.COMPLETED,
    EntityType.PATH_STEP: EntityStatus.DRAFT,
    EntityType.LEARNING_PATH: EntityStatus.DRAFT,
    EntityType.EXERCISE: EntityStatus.DRAFT,
    EntityType.REVISED_EXERCISE: EntityStatus.DRAFT,
    EntityType.ACTIVITY_REPORT: EntityStatus.COMPLETED,
    EntityType.ENTRY_REPORT: EntityStatus.DRAFT,
    EntityType.TASK: EntityStatus.DRAFT,
    EntityType.GOAL: EntityStatus.DRAFT,
    EntityType.HABIT: EntityStatus.ACTIVE,
    EntityType.EVENT: EntityStatus.SCHEDULED,
    EntityType.CHOICE: EntityStatus.DRAFT,
    EntityType.PRINCIPLE: EntityStatus.ACTIVE,
    EntityType.FORM_TEMPLATE: EntityStatus.DRAFT,
    EntityType.FORM_SUBMISSION: EntityStatus.COMPLETED,
    EntityType.LIFE_PATH: EntityStatus.ACTIVE,
    EntityType.USER_ENTRY: EntityStatus.DRAFT,  # ADR-054
    EntityType.INTERACTION: EntityStatus.ACTIVE,
    EntityType.TASK_TEMPLATE: EntityStatus.DRAFT,
    EntityType.GOAL_TEMPLATE: EntityStatus.DRAFT,
    EntityType.HABIT_TEMPLATE: EntityStatus.DRAFT,
    EntityType.EVENT_TEMPLATE: EntityStatus.DRAFT,
    EntityType.CHOICE_TEMPLATE: EntityStatus.DRAFT,
    EntityType.PRINCIPLE_TEMPLATE: EntityStatus.DRAFT,
}


# =============================================================================
# 3. DOMAIN CLASSIFICATION
# =============================================================================


class Domain(StrEnum):
    """
    Core domains in the SKUEL system.
    Each domain represents a distinct area of functionality.
    """

    # Core system domains
    KNOWLEDGE = "knowledge"
    LEARNING = "learning"
    TASKS = "tasks"
    HABITS = "habits"
    FINANCE = "finance"
    EVENTS = "events"
    REPORTS = "reports"
    PRINCIPLES = "principles"
    GOALS = "goals"
    CHOICES = "choices"
    TRANSCRIPTION = "transcription"  # Audio→text (Deepgram); valid search facet
    SYSTEM = "system"
    ALL = "all"  # Special case for cross-domain operations

    # Knowledge categorization domains
    TECH = "tech"
    BUSINESS = "business"
    PERSONAL = "personal"
    HEALTH = "health"
    EDUCATION = "education"
    CREATIVE = "creative"
    RESEARCH = "research"
    SOCIAL = "social"
    SPIRITUAL = "spiritual"
    META = "meta"
    CROSS_DOMAIN = "cross_domain"

    def get_search_synonyms(self) -> tuple[str, ...]:
        """Return search terms that match this domain"""
        synonyms = {
            Domain.KNOWLEDGE: ("knowledge", "learn", "study", "education", "info", "ku"),
            Domain.LEARNING: ("learning", "course", "path", "curriculum", "lp", "ps"),
            Domain.TASKS: ("task", "todo", "work", "action"),
            Domain.HABITS: ("habit", "routine", "practice", "behavior", "pattern"),
            Domain.FINANCE: ("finance", "money", "budget", "expense", "income"),
            Domain.EVENTS: ("event", "calendar", "meeting", "appointment", "schedule"),
            Domain.REPORTS: ("report", "journal", "entry", "log", "diary", "reflection"),
            Domain.PRINCIPLES: ("principle", "value", "belief", "philosophy", "guideline"),
            Domain.GOALS: ("goal", "objective", "target", "aim", "milestone"),
            Domain.CHOICES: ("choice", "decision", "option", "selection"),
            Domain.TECH: ("tech", "technology", "programming", "software", "code"),
            Domain.BUSINESS: ("business", "work", "professional", "career"),
            Domain.PERSONAL: ("personal", "self", "life", "individual"),
            Domain.HEALTH: ("health", "fitness", "wellness", "medical"),
            Domain.EDUCATION: ("education", "academic", "school", "university"),
            Domain.CREATIVE: ("creative", "art", "design", "music"),
            Domain.RESEARCH: ("research", "study", "investigation", "analysis"),
            Domain.SOCIAL: ("social", "people", "relationship", "community"),
        }
        return synonyms.get(self, (self.value,))

    @classmethod
    def from_search_text(cls, text: str) -> list[Domain]:
        """Find matching domains from search text"""
        text_lower = text.lower()
        return [
            domain
            for domain in cls
            if any(synonym in text_lower for synonym in domain.get_search_synonyms())
        ]

    def is_subject_area(self) -> bool:
        """True for a knowledge-categorization domain (tech, health, spiritual, ...).

        A subject area is what an entity is ABOUT: authored as ``domain:`` on a
        Ku or PathStep, chosen as the category of a Goal or a Choice. The system
        domains (knowledge, tasks, goals, ...) name a kind of entity instead. An
        entity nobody categorised holds no domain.
        """
        return self in _SUBJECT_AREA_DOMAINS

    @classmethod
    def subject_areas(cls) -> tuple[Domain, ...]:
        """The subject areas, in declaration order: what a category may be."""
        return tuple(member for member in cls if member.is_subject_area())

    @classmethod
    def from_string(cls, value: str) -> Domain | None:
        """Parse a string to Domain, case-insensitive. Returns None on unknown.

        Mirrors NonEntityDomain.from_string — the canonical enum-boundary parser
        for loosely-typed edge values (e.g. a request Literal that carries a
        value outside the Domain set).
        """
        normalized = value.strip().lower()
        try:
            return cls(normalized)
        except ValueError:
            return None


# The key a grouping by category files an entity under when it holds none.
NO_CATEGORY_LABEL: Final = "uncategorized"

# The knowledge-categorization half of ``Domain`` — read by ``Domain.is_subject_area``.
_SUBJECT_AREA_DOMAINS: frozenset[Domain] = frozenset(
    {
        Domain.TECH,
        Domain.BUSINESS,
        Domain.PERSONAL,
        Domain.HEALTH,
        Domain.EDUCATION,
        Domain.CREATIVE,
        Domain.RESEARCH,
        Domain.SOCIAL,
        Domain.SPIRITUAL,
        Domain.META,
        Domain.CROSS_DOMAIN,
    }
)


# What kind of entity each EntityType is, as a system ``Domain`` — read by
# ``EntityType.kind_domain``.
_KIND_DOMAIN_BY_TYPE: dict[EntityType, Domain] = {
    # Curriculum
    EntityType.KU: Domain.KNOWLEDGE,
    EntityType.PATH_STEP: Domain.LEARNING,
    EntityType.LEARNING_PATH: Domain.LEARNING,
    EntityType.EXERCISE: Domain.LEARNING,
    EntityType.REVISED_EXERCISE: Domain.LEARNING,
    # Activities
    EntityType.TASK: Domain.TASKS,
    EntityType.GOAL: Domain.GOALS,
    EntityType.HABIT: Domain.HABITS,
    EntityType.EVENT: Domain.EVENTS,
    EntityType.CHOICE: Domain.CHOICES,
    EntityType.PRINCIPLE: Domain.PRINCIPLES,
    # A learner's entries and the reports on them
    EntityType.USER_ENTRY: Domain.REPORTS,
    EntityType.ENTRY_REPORT: Domain.REPORTS,
    EntityType.ACTIVITY_REPORT: Domain.REPORTS,
    # Templates, forms, audit records, the destination, curated resources
    EntityType.TASK_TEMPLATE: Domain.SYSTEM,
    EntityType.GOAL_TEMPLATE: Domain.SYSTEM,
    EntityType.HABIT_TEMPLATE: Domain.SYSTEM,
    EntityType.EVENT_TEMPLATE: Domain.SYSTEM,
    EntityType.CHOICE_TEMPLATE: Domain.SYSTEM,
    EntityType.PRINCIPLE_TEMPLATE: Domain.SYSTEM,
    EntityType.FORM_TEMPLATE: Domain.SYSTEM,
    EntityType.FORM_SUBMISSION: Domain.SYSTEM,
    EntityType.INTERACTION: Domain.SYSTEM,
    EntityType.LIFE_PATH: Domain.SYSTEM,
    EntityType.RESOURCE: Domain.SYSTEM,
}


class NonEntityDomain(StrEnum):
    """
    Domains outside the Entity model hierarchy.

    These 4 domains exist in SKUEL but are NOT represented as :Entity nodes:
    - FINANCE: Admin-only bookkeeping (:Expense nodes)
    - GROUP: Teacher-student class management (:Group nodes, ADR-040)
    - CALENDAR: Aggregation meta-service (no dedicated nodes)
    - LEARNING: DSL context modifier (not a domain entity)
    """

    FINANCE = "finance"
    GROUP = "group"
    CALENDAR = "calendar"
    LEARNING = "learning"  # DSL context modifier

    @classmethod
    def from_string(cls, value: str) -> NonEntityDomain | None:
        """Parse a string to NonEntityDomain, case-insensitive."""
        normalized = value.strip().lower()
        try:
            return cls(normalized)
        except ValueError:
            return None


# Union type for any domain identifier in SKUEL.
# EntityType covers all 25 entity types; NonEntityDomain covers the 4 non-entity domains.
DomainIdentifier = EntityType | NonEntityDomain


# =============================================================================
# 4. ANALYTICS
# =============================================================================


class AnalyticsDomain(StrEnum):
    """
    Core system domains that can generate statistical analytics.

    Analytics provide quantitative assessment of user data within each domain.
    """

    TASKS = "tasks"
    HABITS = "habits"
    GOALS = "goals"
    EVENTS = "events"
    CHOICES = "choices"
    PRINCIPLES = "principles"

    def get_label(self) -> str:
        """The domain's name as the analytics dashboard and report titles show it."""
        return self.value.title()

    def get_metrics(self) -> list[str]:
        """Get available metrics for this analytics domain"""
        metrics = {
            AnalyticsDomain.TASKS: [
                "completion_rate",
                "total_count",
                "completed_count",
                "in_progress_count",
                "pending_count",
                "overdue_count",
                "priority_distribution",
                "avg_completion_time_days",
            ],
            AnalyticsDomain.HABITS: [
                "total_active",
                "completion_rate",
                "current_streaks",
                "best_streaks",
                "consistency_rate",
                "completion_by_day_of_week",
            ],
            AnalyticsDomain.GOALS: [
                "total_active",
                "total_completed",
                "on_track_count",
                "at_risk_count",
                "avg_progress_percentage",
                "completion_rate",
            ],
            AnalyticsDomain.EVENTS: [
                "total_count",
                "upcoming_count",
                "completed_count",
                "cancelled_count",
                "total_hours_scheduled",
                "events_by_type",
            ],
            AnalyticsDomain.CHOICES: [
                "total_choices",
                "choices_by_domain",
                "decision_quality_avg",
                "choices_reviewed_count",
            ],
            AnalyticsDomain.PRINCIPLES: [
                "total_principles",
                "active_count",
                "embodied_count",
                "alignment_score_avg",
            ],
        }
        return metrics.get(self, [])


class AnalyticsPeriod(StrEnum):
    """The reporting periods the analytics dashboard offers.

    Five are closed calendar ranges relative to the learner's today (weeks start
    Monday); CUSTOM is a range the learner types as a start and an end date.
    """

    WEEK_CURRENT = "week_current"
    WEEK_LAST = "week_last"
    MONTH_CURRENT = "month_current"
    MONTH_LAST = "month_last"
    YEAR_CURRENT = "year_current"
    CUSTOM = "custom"

    def get_label(self) -> str:
        """The period's name as the dashboard's period picker shows it."""
        labels = {
            AnalyticsPeriod.WEEK_CURRENT: "This Week",
            AnalyticsPeriod.WEEK_LAST: "Last Week",
            AnalyticsPeriod.MONTH_CURRENT: "This Month",
            AnalyticsPeriod.MONTH_LAST: "Last Month",
            AnalyticsPeriod.YEAR_CURRENT: "This Year",
            AnalyticsPeriod.CUSTOM: "Custom Range",
        }
        return labels[self]


# =============================================================================
# 5. ACCESS CONTROL
# =============================================================================


class ContentScope(StrEnum):
    """
    Defines content ownership/sharing model for domain entities.

    This enum makes the critical security contract explicit in code:
    - USER_OWNED: User-specific content with ownership verification
    - SHARED: Public reading, admin-only creation (curriculum domains)

    Combined with require_role=UserRole.ADMIN for write operations:
    - Read (get, list): Public, no authentication required
    - Write (create, update, delete): ADMIN role required

    Usage in route factories:
        CRUDRouteFactory(
            service=tasks_service,
            scope=ContentScope.USER_OWNED,  # Tasks are user-owned
        )

        CRUDRouteFactory(
            service=ku_service,
            scope=ContentScope.SHARED,       # Knowledge Units are shared
            require_role=UserRole.ADMIN,      # Admin-only writes
            user_service_getter=getter,
        )

    IMPORTANT: SHARED content means user_uid=None in list() requests for
    unauthenticated users. Services must handle this correctly:
    - user_uid=None → return shared/public content
    - user_uid=None does NOT mean "return everything"

    Access control summary:
    - Activity domains (USER_OWNED): Any user creates and owns their content
    - Curriculum domains (SHARED + ADMIN): Admin creates, everyone reads
    - Finance (ADMIN_ONLY via require_role): Admin creates and reads
    """

    USER_OWNED = "user_owned"  # User-specific with ownership checks
    SHARED = "shared"  # Public/shared, no ownership required


class Context(StrEnum):
    """Context where activity can be performed"""

    HOME = "home"
    WORK = "work"
    COMPUTER = "computer"
    PHONE = "phone"
    ERRANDS = "errands"
    ANYWHERE = "anywhere"
