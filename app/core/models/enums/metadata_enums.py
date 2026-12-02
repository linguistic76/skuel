"""
Metadata Enums - Relationships, UI, Search, and System Configuration
=====================================================================

Enums for relationships, user interaction, search, caching, visibility,
and system-wide configuration.
"""

from enum import StrEnum

from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel

# ============================================================================
# USER & INTERACTION
# ============================================================================


class ResponseTone(StrEnum):
    """Tone for system responses"""

    NEUTRAL = "neutral"
    FRIENDLY = "friendly"
    PROFESSIONAL = "professional"
    ENCOURAGING = "encouraging"
    MOTIVATIONAL = "motivational"
    ANALYTICAL = "analytical"
    CONCISE = "concise"
    DETAILED = "detailed"


class Personality(StrEnum):
    """
    AI personality modes and user personality types.
    Shapes the overall character of responses and interactions.
    """

    # AI personality modes
    KNOWLEDGEABLE_FRIEND = "knowledgeable_friend"
    TUTOR = "tutor"
    COACH = "coach"
    PROFESSIONAL = "professional"
    CASUAL = "casual"
    SOCRATIC = "socratic"  # Asks guiding questions

    # User personality types for personalization
    ACHIEVER = "achiever"
    EXPLORER = "explorer"
    SOCIALIZER = "socializer"
    ANALYTICAL = "analytical"
    CREATIVE = "creative"
    METHODICAL = "methodical"


class GuidanceMode(StrEnum):
    """How Askesis responds — default register is DIRECT.

    DIRECT: Concise, informational responses using curriculum context.
    SOCRATIC: Probes understanding via questions, does not give answers.
    EXPLORATORY: Guided discovery through scaffolding and connections.
    ENCOURAGING: Warm, practice-focused, connects understanding to activity.
    """

    DIRECT = "direct"
    SOCRATIC = "socratic"
    EXPLORATORY = "exploratory"
    ENCOURAGING = "encouraging"


# ============================================================================
# RELATIONSHIPS & DEPENDENCIES
# ============================================================================


class RelationshipType(StrEnum):
    """
    Universal relationship types that can exist between any entities.

    Covers task dependencies, learning prerequisites, habit chains, and all
    cross-entity relationships in the system.
    """

    # Dependency relationships
    BLOCKS = "blocks"  # A blocks B (B can't start until A completes)
    REQUIRES = "requires"  # A requires B (A needs B to be available)
    ENABLES = "enables"  # A enables B (B becomes possible after A)

    # Hierarchical relationships
    PARENT_OF = "parent_of"  # A is parent of B
    CHILD_OF = "child_of"  # A is child of B
    SUBTASK_OF = "subtask_of"  # A is subtask of B (specific parent type)

    # Association relationships
    RELATED_TO = "related_to"  # General relation
    PART_OF = "part_of"  # A is part of B (e.g., event part of project)
    SUPPORTS = "supports"  # A supports B (non-blocking helper)
    SUGGESTS = "suggests"  # A suggests B
    CONFLICTS_WITH = "conflicts_with"  # A conflicts with B (scheduling conflict)
    DUPLICATES = "duplicates"  # A duplicates B
    CONTINUES = "continues"  # A continues B

    # Temporal relationships
    BEFORE = "before"  # A should happen before B
    AFTER = "after"  # A should happen after B
    DURING = "during"  # A happens during B
    OVERLAPS = "overlaps"  # A overlaps with B

    # Learning relationships
    PREREQUISITE_FOR = "prerequisite_for"  # A is prerequisite for B
    BUILDS_ON = "builds_on"  # A builds on knowledge from B
    PRACTICES = "practices"  # A practices skill from B
    APPLIES_TO = "applies_to"  # Knowledge applies to domain/situation
    USED_BY = "used_by"  # Knowledge/skill used by entity/person

    # Habit relationships
    TRIGGERS = "triggers"  # A triggers B (habit chain)
    REINFORCES = "reinforces"  # A reinforces B
    REPLACES = "replaces"  # A replaces B (habit substitution)

    # User-Knowledge relationships (for personalized learning graph)
    MASTERED = "mastered"  # User has mastered knowledge unit
    IN_PROGRESS = "in_progress"  # User is currently learning knowledge unit
    NEEDS_REVIEW = "needs_review"  # User needs to review knowledge unit
    STRUGGLING_WITH = "struggling_with"  # User is having difficulty

    # User-Task relationships
    ASSIGNED_TO = "assigned_to"  # Task assigned to user
    OWNS = "owns"  # User owns/created task
    COMPLETED_TASK = "completed_task"  # User completed task
    DELEGATED = "delegated"  # User delegated task

    # Task-Domain relationships
    REQUIRES_KNOWLEDGE = "requires_knowledge"  # Task requires knowledge unit
    CONTRIBUTES_TO_GOAL = "contributes_to_goal"  # Task contributes to goal
    DEPENDS_ON = "depends_on"  # Task depends on another task
    BLOCKED_BY = "blocked_by"  # Task blocked by another task

    # User-Event relationships
    ATTENDING = "attending"  # User attending event
    ORGANIZING = "organizing"  # User organizing event
    INVITED_TO = "invited_to"  # User invited to event
    PRESENTS_AT = "presents_at"  # User presenting at event

    # Event-Domain relationships
    COVERS_KNOWLEDGE = "covers_knowledge"  # Event covers knowledge topic
    ADVANCES_GOAL = "advances_goal"  # Event advances goal

    # Goal-Domain relationships
    SUPPORTED_BY = "supported_by"  # Goal supported by habit (with weight)
    GUIDED_BY = "guided_by"  # Goal guided by principle/value

    # Habit-Domain relationships
    DEVELOPS_SKILL = "develops_skill"  # Habit develops knowledge/skill
    EMBODIES = "embodies"  # Habit embodies principle/value

    # Principle-Domain relationships
    HOLDS_PRINCIPLE = "holds_principle"  # User holds/believes principle
    BASED_ON_KNOWLEDGE = "based_on_knowledge"  # Principle based on knowledge

    # Choice-Domain relationships
    SUPPORTS_GOAL = "supports_goal"  # Choice supports/undermines goal
    REINFORCES_HABIT = "reinforces_habit"  # Choice reinforces/weakens habit
    ALIGNS_WITH_PRINCIPLE = "aligns_with_principle"  # Choice aligns with principle
    INFORMED_BY_KNOWLEDGE = "informed_by_knowledge"  # Choice informed by knowledge

    # General cross-domain relationships
    INTERESTED_IN = "interested_in"  # User expressed interest
    BOOKMARKED = "bookmarked"  # User bookmarked knowledge unit
    COMPLETED = "completed"  # User completed learning path/course
    ENROLLED = "enrolled"  # User enrolled in learning path/course


# ============================================================================
# SEARCH & SYSTEM
# ============================================================================


class Intent(StrEnum):
    """User intent detected from queries and conversations."""

    # Core intents
    GENERAL = "general"
    LEARNING = "learning"
    SEARCH = "search"

    # Action intents
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"

    # Exploration intents
    EXPLORE = "explore"
    DISCOVER = "discover"
    PRACTICE = "practice"

    # Management intents
    TASK_MANAGEMENT = "task_management"
    HABIT_TRACKING = "habit_tracking"
    FINANCIAL = "financial"

    # Support intents
    HELP = "help"
    CLARIFY = "clarify"
    REVIEW = "review"
    REFLECT = "reflect"

    # Analysis intents
    EXPLAIN = "explain"
    SUMMARIZE = "summarize"
    ANALYZE = "analyze"
    SCHEDULE = "schedule"
    TRACK = "track"
    CONNECT = "connect"
    ORGANIZE = "organize"


class MessageRole(StrEnum):
    """Role of message sender"""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class ConversationState(StrEnum):
    """State of a conversation session"""

    IDLE = "idle"
    AWAITING_CLARIFICATION = "awaiting_clarification"
    EXTRACTING_FACETS = "extracting_facets"
    SEARCHING = "searching"
    GENERATING_RESPONSE = "generating_response"
    RESPONDING = "responding"
    ERROR = "error"


# ============================================================================
# ERROR & CACHE
# ============================================================================


class ErrorSeverity(StrEnum):
    """Severity of errors"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class CacheStrategy(StrEnum):
    """Caching strategies"""

    NO_CACHE = "no_cache"
    SHORT = "short"  # 5 minutes
    MEDIUM = "medium"  # 1 hour
    LONG = "long"  # 24 hours
    PERSISTENT = "persistent"  # Until invalidated


# ============================================================================
# VISIBILITY
# ============================================================================


class Visibility(StrEnum):
    """Whether an entity is published (ADR-088 §4): public or not.

    Who else may open an entity is recorded only by its share links
    (``SHARES_WITH``, ``SHARED_WITH_GROUP``); this property never widens
    access. PUBLIC is portfolio publication, TEACHER-gated at every door,
    and has no reader yet (``docs/roadmap/sharing-http-door.md``).
    """

    PRIVATE = "private"  # Not published — the owner and the share links decide
    PUBLIC = "public"  # Published to everyone (portfolio)

    def is_public(self) -> bool:
        """Check if publicly visible"""
        return self == Visibility.PUBLIC


class SearchVisibility(StrEnum):
    """
    Who a domain's entities are visible to — in search results and by UID.

    THE single scoping declaration, composed into Cypher by the persistence
    layer. A domain declares it twice on ``DomainConfig``: ``search_visibility``
    scopes every search strategy (text, tags, graph traversal, faceted) and
    ``read_visibility`` (default: the search declaration) scopes the by-UID
    audience read, ``get_visible_to_user`` (ADR-085 §2, ADR-088 §5). Distinct
    from ``Visibility`` (per-entity publication, public or not): SearchVisibility
    is the type-level rule; instance-level sharing edges are what
    OWNER_OR_AUDIENCE evaluates.

    PUBLIC: Shared content (PS, LP, Ku, Exercise) — no ownership filter.
    OWNER_ONLY: User-owned content (Activities, UserEntry) — property-scoped
        on ``user_uid`` (every user-owned node persists it; :OWNS edges are
        incomplete in live data, so the property is the reliable scope key).
    OWNER_OR_AUDIENCE: The owner, or a recipient the share links name — a
        direct :SHARES_WITH, or :MEMBER_OF / :OWNS of an active group the
        entity is :SHARED_WITH_GROUP to (the audience fragment, ADR-088 §3).
        A ``read_visibility`` only: UserEntry opens for its audience while its
        search stays OWNER_ONLY, because a search row carries ``status`` and
        ``processed_content`` — what a recipient must never see (R6).
        ``DomainConfig`` refuses it as a ``search_visibility``.
    OWNER_OR_ADDRESSEE: The owner, or the user the entity is addressed to —
        its ``student_uid`` (the addressee fragment; ADR-091 S1, ADR-085 §2).
        RevisedExercise declares it: a revision is owned by the teacher who
        sent it and addressed to the student whose submission it answers, and
        both find it, open it and read it through its indexes. The member
        names its property; no share link is read, so a link neither grants
        the entity nor takes it away. Not curriculum — never
        publication-gated.

    See: /docs/architecture/SEARCH_ARCHITECTURE.md § Ownership scoping
    """

    PUBLIC = "public"
    OWNER_ONLY = "owner_only"
    OWNER_OR_AUDIENCE = "owner_or_audience"
    OWNER_OR_ADDRESSEE = "owner_or_addressee"


class IndexReadAudience(StrEnum):
    """Who may read a label's nodes through its search indexes — decided by the label.

    A vector or fulltext index is per label, and the reader sees whatever nodes the
    index answers, so the audience of an index read is a fact about the label it
    searches: the same rule the chunk read applies per parent
    (``EntityType.is_user_owned()``), read off the ``EntityType`` the label names.
    It decides the vector read, the fulltext read and the anchor of a
    similar-to-this-node read (a by-uid read, so a draft anchor is not withheld).

    SHARED: shared content (Ku, PathStep, LearningPath, ...) — published nodes,
        for any reader; the ``PUBLIC`` search declaration.
    OWNER_ONLY: a user-owned label (Task, Goal, UserEntry, ...) — the reading
        user's own nodes; the ``OWNER_ONLY`` search declaration. A read with no
        reading user is refused.
    OWNER_OR_ADDRESSEE: an addressed label (``EntityType.is_addressed()``:
        RevisedExercise) — the reading user's own nodes and the nodes addressed
        to them; the ``OWNER_OR_ADDRESSEE`` search declaration. A read with no
        reading user is refused.
    PER_ROW: ``Entity`` — the whole-corpus index, where every user's activities
        and entries sit beside the curriculum. Each node is read by its
        ``entity_type``: published shared content for any reader, a user-owned
        node for its owner, and an addressed node for its addressee too (never
        when ``private``); with no reading user, the shared content alone.
    CHUNK: ``ContentChunk`` / ``ReferenceChunk`` — not entities. Each has its own
        walled reader (``semantic_search_chunks``, the reference adapter), so a
        read of either through the entity door is refused.

    See: /docs/architecture/SEARCH_ARCHITECTURE.md § Ownership Scoping
    """

    SHARED = "shared"
    OWNER_ONLY = "owner_only"
    OWNER_OR_ADDRESSEE = "owner_or_addressee"
    PER_ROW = "per_row"
    CHUNK = "chunk"

    @classmethod
    def for_label(cls, label: str) -> IndexReadAudience | None:
        """The audience of a read of ``label``'s indexes; ``None`` when none is decided."""
        if label == NeoLabel.ENTITY.value:
            return cls.PER_ROW
        if label in (NeoLabel.CONTENT_CHUNK.value, NeoLabel.REFERENCE_CHUNK.value):
            return cls.CHUNK
        for entity_type in EntityType:
            if NeoLabel.from_entity_type(entity_type).value == label:
                if entity_type.is_addressed():
                    return cls.OWNER_OR_ADDRESSEE
                return cls.OWNER_ONLY if entity_type.is_user_owned() else cls.SHARED
        return None

    def requires_viewer(self) -> bool:
        """True when a read of this audience must name its reading user."""
        return self in (IndexReadAudience.OWNER_ONLY, IndexReadAudience.OWNER_OR_ADDRESSEE)

    def has_own_reader(self) -> bool:
        """True when the label is read only through its own walled reader, never the entity door."""
        return self is IndexReadAudience.CHUNK

    def filters_rows(self) -> bool:
        """True when the audience drops rows the index answers that another reader would get.

        Such a vector read asks the index for a widening pool of nearest nodes
        until ``limit`` survive (the index answers its ``k`` nearest before any
        filter).
        """
        return self in (
            IndexReadAudience.OWNER_ONLY,
            IndexReadAudience.OWNER_OR_ADDRESSEE,
            IndexReadAudience.PER_ROW,
        )

    def search_visibility(self) -> SearchVisibility | None:
        """The search declaration this audience is, for a label that is a domain's."""
        return {
            IndexReadAudience.SHARED: SearchVisibility.PUBLIC,
            IndexReadAudience.OWNER_ONLY: SearchVisibility.OWNER_ONLY,
            IndexReadAudience.OWNER_OR_ADDRESSEE: SearchVisibility.OWNER_OR_ADDRESSEE,
        }.get(self)


# ============================================================================
# UI PRESENTATION ENUMS
# ============================================================================


class TrendDirection(StrEnum):
    """Direction of trends in analytics and dashboards"""

    INCREASING = "increasing"
    DECREASING = "decreasing"
    STABLE = "stable"

    def get_text_class(self) -> str:
        """Get Tailwind CSS text color class for trend direction."""
        colors = {
            TrendDirection.INCREASING: "text-success",
            TrendDirection.DECREASING: "text-error",
            TrendDirection.STABLE: "text-muted-foreground",
        }
        return colors.get(self, "text-muted-foreground")

    def get_icon(self) -> str:
        """Get emoji icon for trend direction"""
        icons = {
            TrendDirection.INCREASING: "📈",
            TrendDirection.DECREASING: "📉",
            TrendDirection.STABLE: "↔️",
        }
        return icons.get(self, "→")


class HealthStatus(StrEnum):
    """System health status levels"""

    HEALTHY = "healthy"
    WARNING = "warning"
    CRITICAL = "critical"
    UNKNOWN = "unknown"

    def get_color(self) -> str:
        """Get color for health status (Tailwind base color name)"""
        colors = {
            HealthStatus.HEALTHY: "green",
            HealthStatus.WARNING: "yellow",
            HealthStatus.CRITICAL: "red",
            HealthStatus.UNKNOWN: "gray",
        }
        return colors.get(self, "gray")

    def get_bg_class(self) -> str:
        """Get Tailwind background/border classes for health status."""
        return {
            HealthStatus.HEALTHY: "bg-green-50 dark:bg-green-400/10 border-green-500",
            HealthStatus.WARNING: "bg-yellow-50 dark:bg-yellow-400/10 border-yellow-500",
            HealthStatus.CRITICAL: "bg-red-50 dark:bg-red-400/10 border-red-500",
        }.get(self, "bg-background border-border shadow-xs")

    def get_dot_class(self) -> str:
        """Get Tailwind dot background class for health status."""
        return {
            HealthStatus.HEALTHY: "bg-green-500",
            HealthStatus.WARNING: "bg-yellow-500",
            HealthStatus.CRITICAL: "bg-red-500",
        }.get(self, "bg-muted-foreground")

    def get_icon(self) -> str:
        """Get emoji icon for health status"""
        icons = {
            HealthStatus.HEALTHY: "✅",
            HealthStatus.WARNING: "⚠️",
            HealthStatus.CRITICAL: "🔴",
            HealthStatus.UNKNOWN: "❔",
        }
        return icons.get(self, "❔")


class SeverityLevel(StrEnum):
    """Severity levels for issues, gaps, and alerts"""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    def get_color(self) -> str:
        """Get color for severity level (Tailwind base color name)"""
        colors = {
            SeverityLevel.HIGH: "red",
            SeverityLevel.MEDIUM: "yellow",
            SeverityLevel.LOW: "blue",
        }
        return colors.get(self, "gray")

    def to_numeric(self) -> int:
        """Convert to numeric value for sorting (1-3, higher is more severe)"""
        mapping = {SeverityLevel.LOW: 1, SeverityLevel.MEDIUM: 2, SeverityLevel.HIGH: 3}
        return mapping.get(self, 2)


# ============================================================================
# SYSTEM CONFIGURATION CONSTANTS
# ============================================================================


class SystemConstants:
    """System-wide configuration constants and thresholds"""

    # Mastery thresholds
    MASTERY_THRESHOLD = 0.8  # 80% for concept to be considered mastered
    REVIEW_THRESHOLD = 0.6  # Below 60% needs review
    MIN_QUALITY_THRESHOLD = 0.7  # 70% minimum quality for content
    MIN_MASTERY_THRESHOLD = 0.5  # 50% minimum for basic understanding
    DEFAULT_CONFIDENCE_THRESHOLD = 0.8  # 80% confidence for relationships
    HIGH_CONFIDENCE = 0.9  # 90% for high confidence

    # Time constants
    REVIEW_DAYS = 7  # Days before review is needed
    SESSION_TIMEOUT_MINUTES = 30
    CACHE_TTL_SECONDS = 300  # 5 minutes default

    # Limits
    MAX_SEARCH_RESULTS = 100
    DEFAULT_SEARCH_LIMIT = 20
    MAX_CONVERSATION_TURNS = 50
    MAX_LEARNING_PATH_STEPS = 100

    # Batch sizes
    BATCH_SIZE_SMALL = 10
    BATCH_SIZE_MEDIUM = 50
    BATCH_SIZE_LARGE = 100

    # Scoring weights
    RELEVANCE_WEIGHT = 0.6
    RECENCY_WEIGHT = 0.2
    FREQUENCY_WEIGHT = 0.2

    # Default values
    DEFAULT_CONTEXT_WINDOW = 10
    DEFAULT_EMBEDDING_DIM = 768
