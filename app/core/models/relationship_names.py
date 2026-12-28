"""
Relationship Names - Single Source of Truth for Neo4j Relationship Types
========================================================================

This enum defines ALL valid relationship type names used in Neo4j.
It is THE canonical source - RelationshipRegistry and protocols derive from this.

Design Philosophy:
- One enum to rule them all
- MyPy gets full compile-time verification
- IDE gets autocomplete
- Neo4j gets consistent relationship names

Usage:
    # In protocol methods - type-safe
    async def count_related(
        self, uid: str,
        relationship_type: RelationshipName,
        ...
    ) -> Result[int]:

    # When calling - IDE autocomplete
    await backend.count_related(uid, RelationshipName.REQUIRES_KNOWLEDGE)

    # In Cypher queries - use .value
    query = f"MATCH (a)-[:{rel.value}]->(b)"

Maintenance:
    When adding a new relationship:
    1. Add it to this enum (appropriate section)
    2. Add RelationshipSpec to RelationshipRegistry (if domain-specific validation needed)
    3. MyPy will guide you to update any affected code

See Also:
    - RelationshipRegistry: Domain-specific validation and metadata
    - SemanticRelationshipType: RDF-inspired precision (maps from this enum)
"""

from enum import StrEnum


class RelationshipName(StrEnum):
    """
    All valid Neo4j relationship type names.

    Organized by domain for discoverability. The string value matches
    the Neo4j relationship type exactly (UPPER_SNAKE_CASE).

    Being a str subclass means:
    - str(RelationshipName.X) works
    - Can be used directly in f-strings
    - .value gives the raw string for Cypher
    """

    # =========================================================================
    # KNOWLEDGE RELATIONSHIPS (ku:)
    # Relationships involving KnowledgeUnits
    # =========================================================================
    REQUIRES_PREREQUISITE = "REQUIRES_PREREQUISITE"
    RELATED_TO = "RELATED_TO"
    HAS_NARROWER = "HAS_NARROWER"
    HAS_BROADER = "HAS_BROADER"
    REQUIRES_KNOWLEDGE = "REQUIRES_KNOWLEDGE"
    APPLIES_KNOWLEDGE = "APPLIES_KNOWLEDGE"
    REINFORCES_KNOWLEDGE = "REINFORCES_KNOWLEDGE"
    GROUNDED_IN_KNOWLEDGE = "GROUNDED_IN_KNOWLEDGE"
    GROUNDS_PRINCIPLE = "GROUNDS_PRINCIPLE"
    ENABLES_KNOWLEDGE = "ENABLES_KNOWLEDGE"
    ENABLES_GOAL = "ENABLES_GOAL"
    ENABLES_TASK = "ENABLES_TASK"
    INFORMS_CHOICE = "INFORMS_CHOICE"  # (principle|habit)-[:INFORMS_CHOICE]->(choice)
    # NOTE: Task→Habit is REINFORCES_HABIT (matching Event + the field name). The
    # former SUPPORTS_HABIT was removed when consolidating. It was described here
    # as "never written" — that was FALSE: one live edge existed, found by
    # scripts/audit_graph_vocabulary.py and migrated in #1010. A removed member
    # leaves data no reader can reach, because Neo4j answers an unknown
    # relationship type with zero rows instead of erroring.
    COMPLETES_KNOWLEDGE = "COMPLETES_KNOWLEDGE"
    GUIDED_BY_KNOWLEDGE = "GUIDED_BY_KNOWLEDGE"  # Goals guided by knowledge
    REINFORCED_BY_KNOWLEDGE = "REINFORCED_BY_KNOWLEDGE"  # Habits reinforced by knowledge
    BLOCKED_BY_KNOWLEDGE = "BLOCKED_BY_KNOWLEDGE"  # Tasks blocked by lack of knowledge

    # PathStep → Ku composition
    USES_KU = "USES_KU"  # (PathStep)-[:USES_KU]->(Ku) — path step composes atomic Kus
    TRAINS_KU = "TRAINS_KU"  # (PathStep)-[:TRAINS_KU]->(Ku) — path step trains atomic Ku

    SUPPORTS = "SUPPORTS"  # (Ku)-[:SUPPORTS]->(Ku) — generic support relationship (ingestion)

    # =========================================================================
    # TASK RELATIONSHIPS
    # Task dependencies, contributions, and cross-domain links
    # =========================================================================
    # Parent-Child Composition (2026-01-30 - Hierarchical Relationships Pattern)
    HAS_SUBTASK = "HAS_SUBTASK"  # (parent)-[:HAS_SUBTASK {progress_weight, order}]->(child)
    SUBTASK_OF = (
        "SUBTASK_OF"  # (child)-[:SUBTASK_OF]->(parent) - Bidirectional for efficient queries
    )

    # Task Dependencies & Prerequisites
    DEPENDS_ON = "DEPENDS_ON"
    BLOCKS = "BLOCKS"
    BLOCKED_BY = "BLOCKED_BY"
    REQUIRES_TASK = "REQUIRES_TASK"  # Sequential prerequisite (different from parent-child!)

    # Task Contributions & Cross-Domain
    CONTRIBUTES_TO_GOAL = "CONTRIBUTES_TO_GOAL"
    GENERATES_TASK = "GENERATES_TASK"
    EXECUTES_TASK = "EXECUTES_TASK"
    FUNDS_TASK = "FUNDS_TASK"
    TRIGGERS_ON_COMPLETION = "TRIGGERS_ON_COMPLETION"
    UNLOCKS_KNOWLEDGE = "UNLOCKS_KNOWLEDGE"
    COMPLETED_TASK = "COMPLETED_TASK"  # User completed a task
    ASSIGNED_TO = "ASSIGNED_TO"  # Task assigned to user

    # =========================================================================
    # GOAL RELATIONSHIPS
    # Goal hierarchy, dependencies, and guidance
    # =========================================================================
    SUBGOAL_OF = "SUBGOAL_OF"
    HAS_SUBGOAL = "HAS_SUBGOAL"
    HAS_CHILD = "HAS_CHILD"
    DEPENDS_ON_GOAL = "DEPENDS_ON_GOAL"
    SUPPORTS_GOAL = "SUPPORTS_GOAL"
    INSPIRES_GOAL = "INSPIRES_GOAL"
    CELEBRATES_GOAL = (
        "CELEBRATES_GOAL"  # (event)-[:CELEBRATES_GOAL]->(goal) — milestone celebration
    )
    ALIGNED_WITH_PATH = "ALIGNED_WITH_PATH"
    MOTIVATED_BY_GOAL = "MOTIVATED_BY_GOAL"

    # =========================================================================
    # HABIT RELATIONSHIPS
    # Habit chains, prerequisites, and reinforcement
    # =========================================================================
    # Parent-Child Composition (2026-01-30 - Hierarchical Relationships Pattern)
    HAS_SUBHABIT = "HAS_SUBHABIT"  # (parent)-[:HAS_SUBHABIT {progress_weight, order}]->(child)
    SUBHABIT_OF = "SUBHABIT_OF"  # (child)-[:SUBHABIT_OF]->(parent) - Habit routines with sub-steps

    # Achievement tracking
    UNLOCKED_ACHIEVEMENT = "UNLOCKED_ACHIEVEMENT"  # (habit)-[:UNLOCKED_ACHIEVEMENT]->(badge)
    EARNED_BADGE = (
        "EARNED_BADGE"  # (user)-[:EARNED_BADGE {earned_at, streak_length, habit_uid}]->(badge)
    )

    # Habit Prerequisites & Dependencies
    REQUIRES_PREREQUISITE_HABIT = "REQUIRES_PREREQUISITE_HABIT"
    ENABLES_HABIT = "ENABLES_HABIT"
    REQUIRES_HABIT = "REQUIRES_HABIT"

    # Habit Reinforcement & Impact
    REINFORCES_HABIT = "REINFORCES_HABIT"
    INSPIRES_HABIT = "INSPIRES_HABIT"
    IMPACTS_HABIT = "IMPACTS_HABIT"  # (choice)-[:IMPACTS_HABIT]->(habit)
    REINFORCES_STEP = "REINFORCES_STEP"
    EMBODIES_PRINCIPLE = "EMBODIES_PRINCIPLE"

    # Parent-Child Composition
    HAS_SUBEVENT = "HAS_SUBEVENT"  # (parent)-[:HAS_SUBEVENT {order}]->(child)
    SUBEVENT_OF = "SUBEVENT_OF"  # (child)-[:SUBEVENT_OF]->(parent)

    # =========================================================================
    # EVENT RELATIONSHIPS
    # Event conflicts, execution, and practice
    # =========================================================================
    CONFLICTS_WITH = "CONFLICTS_WITH"
    FUNDS_EVENT = "FUNDS_EVENT"
    ATTENDS = "ATTENDS"

    # Parent-Child Composition
    HAS_SUBPRINCIPLE = (
        "HAS_SUBPRINCIPLE"  # (parent)-[:HAS_SUBPRINCIPLE {order, importance}]->(child)
    )
    SUBPRINCIPLE_OF = "SUBPRINCIPLE_OF"  # (child)-[:SUBPRINCIPLE_OF]->(parent)

    # =========================================================================
    # PRINCIPLE RELATIONSHIPS
    # Principle support, conflicts, and guidance
    # =========================================================================
    SUPPORTS_PRINCIPLE = "SUPPORTS_PRINCIPLE"
    CONFLICTS_WITH_PRINCIPLE = "CONFLICTS_WITH_PRINCIPLE"
    ALIGNED_WITH_PRINCIPLE = "ALIGNED_WITH_PRINCIPLE"
    DEMONSTRATES_PRINCIPLE = (
        "DEMONSTRATES_PRINCIPLE"  # (event)-[:DEMONSTRATES_PRINCIPLE]->(principle)
    )

    # =========================================================================
    # PRINCIPLE REFLECTION RELATIONSHIPS
    # Reflection tracking and conflict detection
    # =========================================================================
    REFLECTS_ON = "REFLECTS_ON"  # (reflection)-[:REFLECTS_ON]->(principle)
    TRIGGERED_BY = "TRIGGERED_BY"  # (reflection)-[:TRIGGERED_BY]->(goal|habit|event|choice)
    REVEALS_CONFLICT = "REVEALS_CONFLICT"  # (reflection)-[:REVEALS_CONFLICT]->(principle)
    HAS_REFLECTION = "HAS_REFLECTION"  # (principle)-[:HAS_REFLECTION]->(reflection)

    # Parent-Child Composition
    HAS_SUBCHOICE = "HAS_SUBCHOICE"  # (parent)-[:HAS_SUBCHOICE {order}]->(child)
    SUBCHOICE_OF = "SUBCHOICE_OF"  # (child)-[:SUBCHOICE_OF]->(parent)

    # =========================================================================
    # CHOICE RELATIONSHIPS
    # Choice influences and outcomes
    # =========================================================================
    INFORMED_BY_KNOWLEDGE = "INFORMED_BY_KNOWLEDGE"
    INSPIRED_BY_CHOICE = "INSPIRED_BY_CHOICE"
    IMPLEMENTS_CHOICE = "IMPLEMENTS_CHOICE"
    REQUIRES_KNOWLEDGE_FOR_DECISION = "REQUIRES_KNOWLEDGE_FOR_DECISION"
    OPENS_LEARNING_PATH = "OPENS_LEARNING_PATH"
    AFFECTS_GOAL = "AFFECTS_GOAL"
    TRIGGERS_CHOICE = "TRIGGERS_CHOICE"  # (event)-[:TRIGGERS_CHOICE]->(choice)

    # =========================================================================
    # USER/OWNERSHIP RELATIONSHIPS
    # User-to-entity ownership and progress
    # =========================================================================
    # (User)-[:OWNS]->(entity) — THE universal ownership edge, one for every
    # user-owned entity type (ADR-086; `is_ownership_relationship()` is True for it
    # alone). The door that persists a user-owned node writes the edge with the
    # node: the owner is MATCHed and the edge lands in the node's own statement, or
    # the write reports its own failure (ADR-086 § 1 grades each door). Attendance
    # is ATTENDS, not ownership.
    OWNS = "OWNS"
    REQUESTED = "REQUESTED"  # (user)-[:REQUESTED]->(ReviewRequest) - Review request
    # (ReviewRequest)-[:ANSWERED_BY]->(ActivityReport) - the review that closed it
    ANSWERED_BY = "ANSWERED_BY"

    # =========================================================================
    # ACTIVITY TEMPLATE RELATIONSHIPS
    # PathStep ownership of Activity Templates + per-instance back-pointers +
    # student engagement edge.
    # =========================================================================
    # (PathStep)-[:HAS_*_TEMPLATE]->(*Template) — PS owns its 6 template kinds
    HAS_TASK_TEMPLATE = "HAS_TASK_TEMPLATE"
    HAS_GOAL_TEMPLATE = "HAS_GOAL_TEMPLATE"
    HAS_HABIT_TEMPLATE = "HAS_HABIT_TEMPLATE"
    HAS_EVENT_TEMPLATE = "HAS_EVENT_TEMPLATE"
    HAS_CHOICE_TEMPLATE = "HAS_CHOICE_TEMPLATE"
    HAS_PRINCIPLE_TEMPLATE = "HAS_PRINCIPLE_TEMPLATE"
    # (Activity instance)-[:SPAWNED_FROM {spawned_at, engagement_uid}]->(*Template)
    # — graph-native back-reference written atomically with the instance node at
    # spawn time. This is THE relationship; there is no parallel `template_uid`
    # property. `engagement_uid` names the ENGAGED_WITH edge that spawned it.
    SPAWNED_FROM = "SPAWNED_FROM"
    # (User)-[:ENGAGED_WITH {uid, since, state, completed_at?, abandoned_at?}]->(PathStep)
    ENGAGED_WITH = "ENGAGED_WITH"

    # =========================================================================
    # USER LEARNING PROGRESS RELATIONSHIPS
    # Track user interaction with knowledge units (pedagogical tracking)
    # State progression: NONE -> VIEWED -> IN_PROGRESS -> MASTERED
    # =========================================================================
    VIEWED = "VIEWED"  # (user)-[:VIEWED]->(ku) - User has seen/read this content
    IN_PROGRESS = "IN_PROGRESS"  # (user)-[:IN_PROGRESS]->(ku) - Actively learning
    MASTERED = "MASTERED"  # (user)-[:MASTERED]->(ku) - Knowledge acquired
    MARKED_AS_READ = "MARKED_AS_READ"  # (user)-[:MARKED_AS_READ]->(ku) - explicit "read it" mark, treated as studying
    BOOKMARKED = "BOOKMARKED"  # (user)-[:BOOKMARKED]->(ku) - saved for later

    # =========================================================================
    # USER SOCIAL/PREFERENCE RELATIONSHIPS
    # User-specific relationships for social features and preferences
    # =========================================================================
    PINNED = "PINNED"  # (user)-[:PINNED {order: int}]->(entity) - User's pinned items
    FOLLOWS = "FOLLOWS"  # (user)-[:FOLLOWS]->(user) - Social following, staged: read by UserRelationshipBackend, no writer yet
    INTERESTED_IN = "INTERESTED_IN"  # (user)-[:INTERESTED_IN {interest_score, interest_source}]->(ku) - written by UserBackend.record_interest
    PURSUING_GOAL = "PURSUING_GOAL"  # (user)-[:PURSUING_GOAL]->(goal) - Active goals
    FOCUSES_ON = "FOCUSES_ON"  # (user)-[:FOCUSES_ON {set_at}]->(task | goal) - the one task and the one goal the user focuses on; written only by UserBackend.move_focus
    ENROLLED_IN = "ENROLLED_IN"  # (user)-[:ENROLLED_IN {enrolled_at, status}]->(lp) - LP enrollment; r.status='completed' marks completion (written by UserBackend.enroll_in_learning_path)
    MEMBER_OF = "MEMBER_OF"  # (user)-[:MEMBER_OF]->(team) - Team membership
    SHARES_WITH = (
        "SHARES_WITH"  # (user)-[:SHARES_WITH {shared_at, role}]->(entity) - Content sharing
    )

    # =========================================================================
    # FINANCE RELATIONSHIPS
    # Expense and budget connections
    # =========================================================================
    PART_OF_PROJECT = "PART_OF_PROJECT"

    # =========================================================================
    # LEARNING PATH RELATIONSHIPS
    # Learning path dependencies and completion requirements
    # =========================================================================
    REQUIRES_PATH_COMPLETION = "REQUIRES_PATH_COMPLETION"
    HAS_STEP = "HAS_STEP"  # (lp)-[:HAS_STEP]->(ls) - Learning path contains step
    # (user)-[:HAS_PATH]->(lp) — written by the LP step mixin. NOTE: overlaps
    # ENROLLED_IN, which UserBackend treats as the canonical enrollment edge;
    # readers alternate `HAS_PATH|ENROLLED_IN`. Registered because it has a live
    # writer, not because the duplication is settled — see the SKUEL030 backlog.
    HAS_PATH = "HAS_PATH"

    # =========================================================================
    # CURRICULUM RELATIONSHIPS (January 2026 - Consolidation)
    # Learning Step, Learning Path, and Map of Content relationships
    # =========================================================================
    # PathStep (PS) relationships
    CONTAINS_KNOWLEDGE = "CONTAINS_KNOWLEDGE"  # (ps)-[:CONTAINS_KNOWLEDGE]->(ku)
    REQUIRES_STEP = "REQUIRES_STEP"  # (ps)-[:REQUIRES_STEP]->(ps) - Step prerequisites
    SCHEDULES_EVENT = "SCHEDULES_EVENT"  # (choice)-[:SCHEDULES_EVENT]->(event)
    HAS_EXERCISE = "HAS_EXERCISE"  # (ps)-[:HAS_EXERCISE]->(exercise) - Curriculum loop anchor

    # Learning Path (LP) relationships
    ALIGNED_WITH_GOAL = "ALIGNED_WITH_GOAL"  # (lp)-[:ALIGNED_WITH_GOAL]->(goal)
    HAS_MILESTONE_EVENT = "HAS_MILESTONE_EVENT"  # (lp)-[:HAS_MILESTONE_EVENT]->(event)

    # =========================================================================
    # MOC ORGANIZATIONAL RELATIONSHIPS (MOC = Entity organizing Entities)
    # MOC is not a separate entity - it's a PathStep/Ku with ORGANIZES relationships.
    # An Entity "is" a MOC when it has outgoing ORGANIZES relationships.
    # =========================================================================
    ORGANIZES = (
        "ORGANIZES"  # (entity)-[:ORGANIZES {order: int}]->(entity) - Hierarchical organization
    )

    # =========================================================================
    # LIFE PATH RELATIONSHIPS (The Destination)
    # "Everything flows toward the life path"
    # =========================================================================
    ULTIMATE_PATH = "ULTIMATE_PATH"  # (user)-[:ULTIMATE_PATH]->(lp) - User's designated life path
    ALIGNMENT_SNAPSHOT = "ALIGNMENT_SNAPSHOT"  # (user)-[:ALIGNMENT_SNAPSHOT {date, score}]->(lp) - daily alignment history
    SERVES_LIFE_PATH = (
        "SERVES_LIFE_PATH"  # (entity)-[:SERVES_LIFE_PATH]->(lp) - Entity contributes to life path
    )

    # =========================================================================
    # EXERCISE/GROUP RELATIONSHIPS (ADR-053, supersedes ADR-040)
    # Teacher exercise workflow and group management. FOR_GROUP retired;
    # all curriculum->group sharing now uses SHARED_WITH_GROUP.
    # =========================================================================
    # (UserEntry)-[:FULFILLS_EXERCISE {revision}]->(Exercise) - Always the ROOT Exercise; revision on edge (ADR-054)
    FULFILLS_EXERCISE = "FULFILLS_EXERCISE"
    # (UserEntry)-[:FULFILLS_REVISED_EXERCISE]->(RevisedExercise) - Revision cycle only
    # Created alongside FULFILLS_EXERCISE when submitting against a RevisedExercise.
    # FULFILLS_EXERCISE always anchors to the root Exercise; FULFILLS_REVISED_EXERCISE
    # captures which specific revision instructions the student addressed.
    FULFILLS_REVISED_EXERCISE = "FULFILLS_REVISED_EXERCISE"
    # (Entity)-[:SHARED_WITH_GROUP {shared_at, share_version}]->(Group) - Group-level sharing:
    # every member and owner of an active group may open the entity (ADR-088 §2, §3).
    SHARED_WITH_GROUP = "SHARED_WITH_GROUP"
    # (UserEntry|FormSubmission)-[:SUBMITTED_TO_GROUP {submitted_at}]->(Group) - A feedback
    # request to the teachers who OWN the group; grants members nothing. Read only by the
    # teacher-side readers under (teacher)-[:OWNS]->(group), never by the audience
    # fragment (ADR-088 §2 — two link kinds, never crossed).
    SUBMITTED_TO_GROUP = "SUBMITTED_TO_GROUP"
    # (UserEntry)-[:SUBMITTED_TO_TEACHER {submitted_at}]->(User) - A feedback request to
    # one teacher directly: the teacher of the exercise the entry turns in against — its
    # REVIEWED_BY teacher. Read only by that teacher's teacher-side readers, never by the audience
    # fragment (ADR-088 §9, ADR-091 S3).
    SUBMITTED_TO_TEACHER = "SUBMITTED_TO_TEACHER"
    # (Exercise)-[:REVIEWED_BY]->(User) - The exercise's teacher, named by its vault
    # file's ``teacher`` field: who a feedback request on the exercise goes to. Never
    # ``OWNS`` — the exercise stays ownerless (ADR-091 S1, S3).
    REVIEWED_BY = "REVIEWED_BY"
    # Revision cycle (four-phase learning loop)
    # (RevisedExercise)-[:RESPONDS_TO_REPORT]->(EntryReport)
    RESPONDS_TO_REPORT = "RESPONDS_TO_REPORT"
    # (RevisedExercise)-[:REVISES_EXERCISE]->(Exercise)
    REVISES_EXERCISE = "REVISES_EXERCISE"

    # =========================================================================
    # RESOURCE RELATIONSHIPS
    # Curriculum-to-Resource citations
    # =========================================================================
    # (PathStep/Ku)-[:CITES_RESOURCE {context}]->(Resource) — curriculum cites reference material
    CITES_RESOURCE = "CITES_RESOURCE"

    # =========================================================================
    # FORM RELATIONSHIPS
    # General-purpose form system
    # =========================================================================
    # (PathStep)-[:EMBEDS_FORM]->(FormTemplate) — path step contains inline form
    EMBEDS_FORM = "EMBEDS_FORM"
    # (FormSubmission)-[:RESPONDS_TO_FORM]->(FormTemplate) — submission answers template
    RESPONDS_TO_FORM = "RESPONDS_TO_FORM"

    # =========================================================================
    # CONTENT/PROCESSING RELATIONSHIPS
    # Transcription, journal processing, and content linking
    # =========================================================================
    TRANSCRIBED_FOR = "TRANSCRIBED_FOR"  # Transcription created for journal
    # Body-content subtree: (Entity)-[:HAS_CONTENT]->(:Content)-[:HAS_CHUNK]->(:ContentChunk).
    # Frontmatter lives on the Entity; body semantics live on the :Content subtree.
    HAS_CONTENT = "HAS_CONTENT"  # (Entity)-[:HAS_CONTENT]->(Content)
    HAS_CHUNK = "HAS_CHUNK"  # (Content)-[:HAS_CHUNK]->(ContentChunk) - RAG chunks
    HAS_REFERENCE_CHUNK = (
        "HAS_REFERENCE_CHUNK"  # (Resource)-[:HAS_REFERENCE_CHUNK]->(ReferenceChunk) - canon shelf
    )
    REPORT_FOR = "REPORT_FOR"  # (Entity)-[:REPORT_FOR]->(Entity) - Report targets submission

    # =========================================================================
    # JOURNAL PIPELINE RELATIONSHIPS (ADR-054)
    # Journal is a pipeline on UserEntry: source UserEntry → Deepgram/LLM → structured UserEntry
    # =========================================================================
    TRANSFORMS = "TRANSFORMS"  # (UserEntry structured)-[:TRANSFORMS]->(UserEntry source) - Output derived from input

    # =========================================================================
    # DSL EXTRACTION PROVENANCE (ADR-069)
    # =========================================================================
    # (created Entity)-[:EXTRACTED_FROM {extracted_at, source_line_hash}]->(UserEntry source)
    # — DSL extraction provenance. Written via the dedicated batch method
    # `create_extracted_from_links` (source label varies per created entity, so
    # this edge is NOT registered per-domain in the relationship registry).
    EXTRACTED_FROM = "EXTRACTED_FROM"

    # =========================================================================
    # EVIDENCE RELATIONSHIPS
    # Observable connections between knowledge units
    # =========================================================================
    EXACERBATED_BY = "EXACERBATED_BY"
    REDUCED_BY = "REDUCED_BY"
    CORRELATED_WITH = "CORRELATED_WITH"
    CAUSES = "CAUSES"
    PRECEDES = "PRECEDES"

    # =========================================================================
    # NOTIFICATION RELATIONSHIPS
    # In-app notification delivery
    # =========================================================================
    HAS_NOTIFICATION = "HAS_NOTIFICATION"  # (User)-[:HAS_NOTIFICATION]->(Notification)

    # =========================================================================
    # INSIGHT RELATIONSHIPS
    # Persisted intelligence output, attributed to the entity it describes
    # =========================================================================
    HAS_INSIGHT = "HAS_INSIGHT"  # (User)-[:HAS_INSIGHT]->(Insight)
    ABOUT_ENTITY = "ABOUT_ENTITY"  # (Insight)-[:ABOUT_ENTITY]->(Entity)

    # =========================================================================
    # INGESTION / SNAPSHOT INFRASTRUCTURE
    # Ingestion audit trail and periodic intelligence snapshots
    # =========================================================================
    HAD_ERROR = "HAD_ERROR"  # (IngestionHistory)-[:HAD_ERROR]->(IngestionError)
    HAS_ZPD_HISTORY = "HAS_ZPD_HISTORY"  # (User)-[:HAS_ZPD_HISTORY]->(ZPDHistory)

    # =========================================================================
    # AUTHENTICATION RELATIONSHIPS
    # Graph-native session and auth event tracking
    # =========================================================================
    HAS_SESSION = "HAS_SESSION"  # (user)-[:HAS_SESSION]->(session)
    # ADR-078 reuses HAS_SESSION for (user)-[:HAS_SESSION]->(ConversationSession):
    # the ownership edge is companion-neutral by design, and the auth vs.
    # conversation cases never collide because every query is label-scoped
    # (:Session vs :ConversationSession). HAS_TURN groups a session's messages.
    HAS_TURN = "HAS_TURN"  # (:ConversationSession)-[:HAS_TURN {turn_number}]->(:ConversationTurn)
    # (user)-[:HAS_MESSAGE]->(:ConversationMessage) — the pre-ADR-078 Askesis
    # transcript path, still written on every query turn. Parallel to HAS_TURN
    # above; the two conversation stores are not yet reconciled (SKUEL030 backlog).
    HAS_MESSAGE = "HAS_MESSAGE"
    HAD_AUTH_EVENT = "HAD_AUTH_EVENT"  # (user)-[:HAD_AUTH_EVENT]->(auth_event)
    HAS_RESET_TOKEN = "HAS_RESET_TOKEN"  # (user)-[:HAS_RESET_TOKEN]->(reset_token)
    # (user)-[:PRESENT_IN {sign_ins, days, last_day}]->(:Month) — the user signed
    # in during the month, or a live session of theirs was seen in it; ``days``
    # counts the UTC days of the month they signed in or made a request.
    PRESENT_IN = "PRESENT_IN"
    HAS_DEVICE = "HAS_DEVICE"  # (user)-[:HAS_DEVICE]->(device) - enrolled vault-agent (ADR-075)

    # =========================================================================
    # LATERAL RELATIONSHIPS (February 2026 - Unified from LateralRelationType)
    # Within-domain relationships between entities at same/related hierarchy levels.
    # These complement the cross-domain relationships above.
    # =========================================================================

    # Structural - Position in hierarchy
    SIBLING = "SIBLING"  # Same parent, same depth (symmetric)
    COUSIN = "COUSIN"  # Same depth, different parents, shared grandparent (symmetric)
    AUNT_UNCLE = "AUNT_UNCLE"  # Parent's sibling (asymmetric, inverse: NIECE_NEPHEW)
    NIECE_NEPHEW = "NIECE_NEPHEW"  # Inverse of AUNT_UNCLE

    # Dependency - Ordering and constraints
    # (BLOCKS, BLOCKED_BY, REQUIRES_PREREQUISITE already defined above)
    PREREQUISITE_FOR = "PREREQUISITE_FOR"  # Inverse of REQUIRES_PREREQUISITE (soft dependency)
    LATERAL_ENABLES = "ENABLES"  # Generic within-domain: completing X enables Y
    LATERAL_ENABLED_BY = "ENABLED_BY"  # Inverse of LATERAL_ENABLES

    # Semantic - Domain meaning beyond hierarchy
    # (RELATED_TO, CONFLICTS_WITH already defined above)
    SIMILAR_TO = "SIMILAR_TO"  # High semantic similarity (symmetric)
    COMPLEMENTARY_TO = "COMPLEMENTARY_TO"  # Synergistic pairing (symmetric)

    # Associative - Recommendations and alternatives
    ALTERNATIVE_TO = "ALTERNATIVE_TO"  # Mutually exclusive options (symmetric)
    RECOMMENDED_WITH = "RECOMMENDED_WITH"  # Often done together (symmetric)
    STACKS_WITH = "STACKS_WITH"  # Sequential combination / habit stacking

    # =========================================================================
    # INTERACTION RELATIONSHIPS (User Interaction Contract)
    # Interaction → artifact/context: audit trail for situated learning events.
    # =========================================================================
    RECORDS = "RECORDS"  # (Interaction)-[:RECORDS]->(UserEntry|...) — source artifact
    INTERACTION_DURING = "INTERACTION_DURING"  # (Interaction)-[:INTERACTION_DURING]->(PathStep)
    INTERACTION_WITHIN = "INTERACTION_WITHIN"  # (Interaction)-[:INTERACTION_WITHIN]->(LearningPath)

    # =========================================================================
    # HELPER METHODS
    # =========================================================================

    @classmethod
    def from_string(cls, value: str) -> RelationshipName | None:
        """
        Convert a string to RelationshipName, returning None if invalid.

        Handles both the enum name and value (they're the same in this enum).

        Args:
            value: String to convert (e.g., "REQUIRES_KNOWLEDGE")

        Returns:
            RelationshipName or None if not found

        Example:
            >>> RelationshipName.from_string("REQUIRES_KNOWLEDGE")
            RelationshipName.REQUIRES_KNOWLEDGE
            >>> RelationshipName.from_string("invalid")
            None
        """
        try:
            return cls(value)
        except ValueError:
            return None

    @classmethod
    def is_valid(cls, value: str) -> bool:
        """
        Check if a string is a valid relationship name.

        Args:
            value: String to check

        Returns:
            True if valid, False otherwise

        Example:
            >>> RelationshipName.is_valid("REQUIRES_KNOWLEDGE")
            True
            >>> RelationshipName.is_valid("INVALID_TYPE")
            False
        """
        return cls.from_string(value) is not None

    def is_knowledge_relationship(self) -> bool:
        """Check if this relationship involves knowledge units."""
        knowledge_types = {
            self.RELATED_TO,
            self.HAS_NARROWER,
            self.HAS_BROADER,
            self.REQUIRES_KNOWLEDGE,
            self.APPLIES_KNOWLEDGE,
            self.REINFORCES_KNOWLEDGE,
            self.GROUNDED_IN_KNOWLEDGE,
            self.GROUNDS_PRINCIPLE,
            self.ENABLES_KNOWLEDGE,
        }
        return self in knowledge_types

    def is_blocking_relationship(self) -> bool:
        """Check if this relationship represents a blocking dependency."""
        blocking_types = {
            self.DEPENDS_ON,
            self.BLOCKS,
            self.DEPENDS_ON_GOAL,
            self.REQUIRES_PREREQUISITE_HABIT,
            self.REQUIRES_KNOWLEDGE,
        }
        return self in blocking_types

    def is_ownership_relationship(self) -> bool:
        """Check if this is THE user ownership relationship (universal ``OWNS``, ADR-086)."""
        return self is self.OWNS

    def is_access_relationship(self) -> bool:
        """Check if this edge says who owns, sees, or belongs to something.

        Ownership (``OWNS``), sharing (``SHARES_WITH``, ``SHARED_WITH_GROUP``), a
        feedback request (``SUBMITTED_TO_GROUP``, ``SUBMITTED_TO_TEACHER``) and
        membership (``MEMBER_OF``) —
        the edges the read gates decide by (ADR-085, ADR-088). Only the door that
        grants an access writes one; an Edge file never does (ADR-070 Decision 11).
        """
        return self in _ACCESS_TYPES

    def is_evidence_relationship(self) -> bool:
        """Check if this is an evidence relationship between knowledge units."""
        evidence_types = {
            self.EXACERBATED_BY,
            self.REDUCED_BY,
            self.CORRELATED_WITH,
            self.CAUSES,
            self.PRECEDES,
        }
        return self in evidence_types

    def is_learning_progress_relationship(self) -> bool:
        """Check if this is a user learning progress relationship.

        These relationships track the user's pedagogical journey through
        knowledge content: VIEWED -> IN_PROGRESS -> MASTERED.
        """
        progress_types = {
            self.VIEWED,
            self.IN_PROGRESS,
            self.MASTERED,
        }
        return self in progress_types

    def is_life_path_relationship(self) -> bool:
        """Check if this is a life path relationship.

        These relationships connect the user and their activities to
        their designated life path - "Everything flows toward the life path."
        """
        life_path_types = {
            self.ULTIMATE_PATH,
            self.ALIGNMENT_SNAPSHOT,
            self.SERVES_LIFE_PATH,
        }
        return self in life_path_types

    def is_one_per_user_and_kind(self) -> bool:
        """A user holds at most one edge of this type to each kind of node.

        Only the statement that moves the edge may write one, because it removes the
        user's older edge to that kind as it merges the new: ``UserBackend.move_focus``
        for ``FOCUSES_ON``, ``LifePathBackend.designate_life_path`` for
        ``ULTIMATE_PATH``. A writer that merges an edge of a type it is handed refuses
        both.
        """
        return self in (RelationshipName.FOCUSES_ON, RelationshipName.ULTIMATE_PATH)

    def is_parent_child_relationship(self) -> bool:
        """Check if this is a parent-child composition relationship.

        These relationships represent decomposition where a parent entity
        is composed of child entities. Used for:
        - Task decomposition (task with subtasks)
        - Goal milestone breakdown (goal with subgoals)
        - Habit routines (habit with sub-steps)

        See: /docs/patterns/HIERARCHICAL_RELATIONSHIPS_PATTERN.md
        """
        parent_child_types = {
            self.HAS_SUBTASK,
            self.SUBTASK_OF,
            self.HAS_SUBGOAL,
            self.SUBGOAL_OF,
            self.HAS_SUBHABIT,
            self.SUBHABIT_OF,
            self.HAS_SUBPRINCIPLE,
            self.SUBPRINCIPLE_OF,
            self.HAS_SUBCHOICE,
            self.SUBCHOICE_OF,
            self.HAS_SUBEVENT,
            self.SUBEVENT_OF,
        }
        return self in parent_child_types

    def is_prerequisite_relationship(self) -> bool:
        """Check if this is a prerequisite/sequential dependency relationship.

        These relationships enforce ordering (must complete A before B).
        Different from parent-child which represents composition.

        See: /docs/patterns/HIERARCHICAL_RELATIONSHIPS_PATTERN.md
        """
        prerequisite_types = {
            self.REQUIRES_TASK,
            self.DEPENDS_ON_GOAL,
            self.REQUIRES_HABIT,
            self.REQUIRES_PREREQUISITE_HABIT,
            self.REQUIRES_KNOWLEDGE,
            self.REQUIRES_STEP,
        }
        return self in prerequisite_types

    # =========================================================================
    # LATERAL RELATIONSHIP HELPER METHODS
    # =========================================================================

    def is_lateral_relationship(self) -> bool:
        """Check if this is a lateral (within-domain) relationship type."""
        return self in _LATERAL_TYPES

    def is_symmetric_lateral(self) -> bool:
        """Check if this lateral relationship is symmetric (same type both ways)."""
        return self in _SYMMETRIC_LATERAL_TYPES

    def get_lateral_inverse(self) -> RelationshipName | None:
        """Get inverse for asymmetric lateral relationships. None if symmetric."""
        return _LATERAL_INVERSES.get(self)

    def replaces_reverse(self) -> RelationshipName | None:
        """The link an edge of this type takes the place of, between the same two nodes.

        A choice holds at most one of two links to one principle: the principle informs
        it (``INFORMS_CHOICE``, principle → choice) or it went against the principle
        (``CONFLICTS_WITH_PRINCIPLE``, choice → principle). Writing either one deletes
        the other, which runs the opposite way between the same two nodes, in the
        statement that writes it. ``None`` for every other type.
        """
        return _REPLACES_REVERSE.get(self)

    def lateral_requires_same_parent(self) -> bool:
        """Check if lateral relationship requires entities to share same parent."""
        return self in {self.SIBLING, self.BLOCKS, self.STACKS_WITH}

    def lateral_requires_same_depth(self) -> bool:
        """Check if lateral relationship requires entities at same depth."""
        return self in {self.SIBLING, self.COUSIN, self.RELATED_TO, self.ALTERNATIVE_TO}

    def get_lateral_category(self) -> str | None:
        """Get category for lateral relationship types.

        Returns:
            "structural", "dependency", "semantic", "associative", or None if not lateral.
        """
        if self in {self.SIBLING, self.COUSIN, self.AUNT_UNCLE, self.NIECE_NEPHEW}:
            return "structural"
        if self in {
            self.BLOCKS,
            self.BLOCKED_BY,
            self.PREREQUISITE_FOR,
            self.REQUIRES_PREREQUISITE,
            self.LATERAL_ENABLES,
            self.LATERAL_ENABLED_BY,
        }:
            return "dependency"
        if self in {
            self.RELATED_TO,
            self.SIMILAR_TO,
            self.COMPLEMENTARY_TO,
            self.CONFLICTS_WITH,
        }:
            return "semantic"
        if self in {self.ALTERNATIVE_TO, self.RECOMMENDED_WITH, self.STACKS_WITH}:
            return "associative"
        return None


# Module-level constants (computed once at import time, not per-call)

_ACCESS_TYPES = frozenset(
    {
        RelationshipName.OWNS,
        RelationshipName.SHARES_WITH,
        RelationshipName.SHARED_WITH_GROUP,
        RelationshipName.SUBMITTED_TO_GROUP,
        RelationshipName.SUBMITTED_TO_TEACHER,
        RelationshipName.MEMBER_OF,
    }
)

# Two links one pair of nodes never holds together (``RelationshipName.replaces_reverse``).
_REPLACES_REVERSE = {
    RelationshipName.INFORMS_CHOICE: RelationshipName.CONFLICTS_WITH_PRINCIPLE,
    RelationshipName.CONFLICTS_WITH_PRINCIPLE: RelationshipName.INFORMS_CHOICE,
}

_LATERAL_TYPES = frozenset(
    {
        RelationshipName.SIBLING,
        RelationshipName.COUSIN,
        RelationshipName.AUNT_UNCLE,
        RelationshipName.NIECE_NEPHEW,
        RelationshipName.BLOCKS,
        RelationshipName.BLOCKED_BY,
        RelationshipName.PREREQUISITE_FOR,
        RelationshipName.REQUIRES_PREREQUISITE,
        RelationshipName.LATERAL_ENABLES,
        RelationshipName.LATERAL_ENABLED_BY,
        RelationshipName.RELATED_TO,
        RelationshipName.SIMILAR_TO,
        RelationshipName.COMPLEMENTARY_TO,
        RelationshipName.CONFLICTS_WITH,
        RelationshipName.ALTERNATIVE_TO,
        RelationshipName.RECOMMENDED_WITH,
        RelationshipName.STACKS_WITH,
    }
)

_SYMMETRIC_LATERAL_TYPES = frozenset(
    {
        RelationshipName.SIBLING,
        RelationshipName.COUSIN,
        RelationshipName.RELATED_TO,
        RelationshipName.SIMILAR_TO,
        RelationshipName.COMPLEMENTARY_TO,
        RelationshipName.CONFLICTS_WITH,
        RelationshipName.ALTERNATIVE_TO,
        RelationshipName.RECOMMENDED_WITH,
    }
)

_LATERAL_INVERSES: dict[RelationshipName, RelationshipName] = {
    RelationshipName.BLOCKS: RelationshipName.BLOCKED_BY,
    RelationshipName.BLOCKED_BY: RelationshipName.BLOCKS,
    RelationshipName.PREREQUISITE_FOR: RelationshipName.REQUIRES_PREREQUISITE,
    RelationshipName.REQUIRES_PREREQUISITE: RelationshipName.PREREQUISITE_FOR,
    RelationshipName.LATERAL_ENABLES: RelationshipName.LATERAL_ENABLED_BY,
    RelationshipName.LATERAL_ENABLED_BY: RelationshipName.LATERAL_ENABLES,
    RelationshipName.AUNT_UNCLE: RelationshipName.NIECE_NEPHEW,
    RelationshipName.NIECE_NEPHEW: RelationshipName.AUNT_UNCLE,
}
