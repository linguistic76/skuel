"""
Curriculum - Curriculum Domain Base Class
==========================================

Frozen dataclass base for all curriculum-carrying entities. This is a BASE CLASS
only — it does NOT represent a concrete entity type. Concrete leaf classes are:

    PathStep(Curriculum)     → EntityType.PATH_STEP     — knowledge (composes Kus, the teachable unit)
    LearningPath(Curriculum) → EntityType.LEARNING_PATH — structure (sequences PathSteps)
    Exercise(Curriculum)     → EntityType.EXERCISE      — applied knowledge (anchored to PathStep)

**Knowledge principle:** PathStep IS knowledge. Exercise is APPLIED knowledge — the
instruction template that operationalises PathStep content into concrete practice.
PathStep and Exercise are NOT peers: Exercise is subordinate to PathStep via
(PathStep)-[:HAS_EXERCISE]->(Exercise), the same hierarchy relationship as
Goal.fulfills_goal_uid (sub-goal under parent goal). All three inherit from Curriculum
because they share learning metadata and the confidence field — not because they are
structurally equivalent.

Adds 12 fields to Entity:
- Confidence (1): admin-assessed certainty about content quality/accuracy
- Learning metadata (11): complexity and learning_level (None when not authored), sel_category,
  publication_state, quality_score, estimated_time_minutes, difficulty_rating,
  semantic_links, target_age_range, learning_objectives,
  structured_learning_objectives

The substance counters (how knowledge is LIVED) are PathStep's fields and a Ku's node
state: no LearningPath or Exercise is credited. Their names are SUBSTANCE_COUNTERS and
SUBSTANCE_TIMESTAMPS, below.

Hierarchy:
    Entity (11 fields)
    ├── Ku(Entity) +7 fields                           ← EntityType.KU (lightweight, no curriculum metadata)
    └── Curriculum(Entity) +12 fields                  ← BASE CLASS
        ├── PathStep(Curriculum) +22 fields            ← EntityType.PATH_STEP
        ├── LearningPath(Curriculum) +6 fields
        └── Exercise(Curriculum) +13 fields

Note: Ku(Entity) and Resource(Entity) are NOT Curriculum subclasses.

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
See: /docs/architecture/knowledge_substance_philosophy.md
See: /docs/architecture/CURRICULUM_GROUPING_PATTERNS.md
"""

from dataclasses import dataclass
from typing import Any

from core.models.entity import Entity
from core.models.enums import (
    Confidence,
    Domain,
    KuComplexity,
    LearningLevel,
    PublicationState,
    SELCategory,
    SystemConstants,
)

#: The substance credits a knowledge node counts — one counter per kind of lived
#: activity — and the stamp of each one's latest credit (``KuBackend.increment_substance``
#: and its batch twin, which credit a Ku and the PathSteps composing it). A PathStep
#: declares them as fields; a Ku carries them as node state.
SUBSTANCE_COUNTERS: frozenset[str] = frozenset(
    {
        "times_applied_in_tasks",
        "times_practiced_in_events",
        "times_built_into_habits",
        "times_reflected_in_entries",
        "choices_informed_count",
    }
)
SUBSTANCE_TIMESTAMPS: frozenset[str] = frozenset(
    {
        "last_applied_date",
        "last_practiced_date",
        "last_built_into_habit_date",
        "last_reflected_date",
        "last_choice_informed_date",
    }
)


@dataclass(frozen=True, kw_only=True)
class Curriculum(Entity):
    """
    Base class for curriculum domain entities.

    Intermediate class adding confidence, learning metadata and curriculum-specific
    methods to Entity. Leaf classes inherit from Curriculum
    and set their own entity_type — but serve fundamentally different roles:

    - PathStep carries knowledge (composes Kus, is the teachable unit)
    - LearningPath organises knowledge (sequences PathSteps into a path)
    - Exercise applies knowledge (instruction template, subordinate to PathStep)

    PathStep and Exercise share this base class because both hold learning metadata —
    not because they occupy the same tier. Exercise is always anchored below a PathStep
    in the hierarchy.

    Confidence: Admin-assessed certainty about content quality/accuracy
    (UNCERTAIN → LOW → MEDIUM → HIGH → CERTAIN). Distinct from substance —
    confidence is about content quality, substance is about user application, and its
    counters are PathStep's fields.

    All curriculum-specific structure lives in Neo4j graph relationships
    (ORGANIZES, PRIMARY_KNOWLEDGE, SUPPORTING_KNOWLEDGE).

    Note: Resource(Entity) is NOT a Curriculum subclass (Tier A raw content).
    """

    def __post_init__(self) -> None:
        """Delegate to Entity. Leaf classes (PathStep, LearningPath, etc.) set their own entity_type."""
        super().__post_init__()

    # =========================================================================
    # CONFIDENCE (admin-assessed certainty about this curriculum content)
    # =========================================================================
    confidence: Confidence | None = None

    # =========================================================================
    # LEARNING METADATA (11)
    # =========================================================================
    # As the file authored them; None when it authored none — never a stand-in level.
    complexity: KuComplexity | None = None
    learning_level: LearningLevel | None = None
    sel_category: SELCategory | None = None
    # Authoring gate, NOT lifecycle — see PublicationState. Defaults to
    # PUBLISHED so unmarked content (the whole existing corpus) stays visible;
    # only an explicit ``publication_state: draft`` withholds a file.
    publication_state: PublicationState = PublicationState.PUBLISHED
    quality_score: float = 0.0
    estimated_time_minutes: int = 15
    difficulty_rating: float = 0.5  # 0.0-1.0
    semantic_links: tuple[str, ...] = ()
    target_age_range: tuple[int, int] | None = None  # e.g. (8, 12) for ages 8-12
    learning_objectives: tuple[str, ...] = ()  # What the learner should gain
    # Structured objectives with assessment metadata.
    # When populated, used for guided assessment rubrics.
    # When empty, falls back to string learning_objectives above.
    structured_learning_objectives: tuple[Any, ...] = ()  # tuple[StructuredLearningObjective, ...]

    # =========================================================================
    # CURRICULUM-SPECIFIC METHODS
    # =========================================================================

    def get_summary(self, max_length: int = 200) -> str:
        """Get a summary of the curriculum content."""
        text = self.description or ""
        if len(text) <= max_length:
            return text
        return text[: max_length - 3] + "..."

    def explain_existence(self) -> str:
        """Explain why this curriculum exists."""
        return self.description or f"curriculum: {self.title}"

    # =========================================================================
    # LEARNING METHODS
    # =========================================================================

    def is_advanced(self) -> bool:
        return self.complexity == KuComplexity.ADVANCED

    def is_basic(self) -> bool:
        return self.complexity == KuComplexity.BASIC

    def requires_prerequisites(self) -> bool:
        """Advanced tech knowledge always requires prerequisites."""
        return self.domain == Domain.TECH and self.is_advanced()

    def is_high_quality(self) -> bool:
        return self.quality_score >= SystemConstants.MIN_QUALITY_THRESHOLD

    def is_semantic_analyzed(self) -> bool:
        return self.quality_score > 0 and len(self.semantic_links) > 0

    def is_connected(self) -> bool:
        """Check if connected to other entities via semantic links."""
        return len(self.semantic_links) > 0

    def get_all_connections(self) -> set[str]:
        """Get semantic link connections. For full graph traversal, use services."""
        return set(self.semantic_links)

    def is_foundational(self) -> bool:
        """Basic complexity + high quality = trusted foundation."""
        return self.complexity == KuComplexity.BASIC and self.is_high_quality()

    def is_terminal(self) -> bool:
        return self.is_advanced()

    def complexity_score(self) -> int | None:
        """1 for basic, 2 for medium, 3 for advanced; None when no complexity was authored."""
        if self.complexity is None:
            return None
        mapping = {KuComplexity.BASIC: 1, KuComplexity.MEDIUM: 2, KuComplexity.ADVANCED: 3}
        return mapping[self.complexity]

    # =========================================================================
    # SEL FRAMEWORK INTEGRATION
    # =========================================================================

    def is_beginner_level(self) -> bool:
        return self.learning_level == LearningLevel.BEGINNER

    def is_intermediate_level(self) -> bool:
        return self.learning_level == LearningLevel.INTERMEDIATE

    def is_advanced_level(self) -> bool:
        return self.learning_level == LearningLevel.ADVANCED

    def is_expert_level(self) -> bool:
        return self.learning_level == LearningLevel.EXPERT

    def is_appropriate_for_level(self, user_level: LearningLevel) -> bool:
        """Whether this curriculum suits a learner at ``user_level``.

        Content at or below the learner's level suits them. Curriculum that authored
        no level suits every learner: an unknown level holds no one back.
        """
        if self.learning_level is None:
            return True
        level_hierarchy = {
            LearningLevel.BEGINNER: [LearningLevel.BEGINNER],
            LearningLevel.INTERMEDIATE: [LearningLevel.BEGINNER, LearningLevel.INTERMEDIATE],
            LearningLevel.ADVANCED: [
                LearningLevel.BEGINNER,
                LearningLevel.INTERMEDIATE,
                LearningLevel.ADVANCED,
            ],
            LearningLevel.EXPERT: [
                LearningLevel.BEGINNER,
                LearningLevel.INTERMEDIATE,
                LearningLevel.ADVANCED,
                LearningLevel.EXPERT,
            ],
        }
        return self.learning_level in level_hierarchy.get(user_level, [])

    def is_quick_win(self) -> bool:
        """Short duration + low difficulty = great for momentum."""
        return self.estimated_time_minutes <= 10 and self.difficulty_rating <= 0.4

    def is_challenging(self) -> bool:
        return self.difficulty_rating >= 0.7

    def matches_time_available(self, minutes_available: int) -> bool:
        return self.estimated_time_minutes <= minutes_available

    def get_sel_context(self) -> dict[str, Any]:
        """Get SEL-specific context for adaptive curriculum delivery."""
        base: dict[str, Any] = {
            "learning_level": self.learning_level.value if self.learning_level else None,
            "estimated_time_minutes": self.estimated_time_minutes,
            "difficulty_rating": self.difficulty_rating,
            "is_beginner_friendly": self.is_beginner_level(),
            "is_quick_win": self.is_quick_win(),
            "is_challenging": self.is_challenging(),
        }
        if self.sel_category is None:
            base["sel_category"] = None
            base["sel_category_icon"] = ""
            base["sel_category_color"] = ""
            base["sel_category_description"] = ""
        else:
            base["sel_category"] = self.sel_category.value
            base["sel_category_icon"] = self.sel_category.get_icon()
            base["sel_category_color"] = self.sel_category.get_color()
            base["sel_category_description"] = self.sel_category.get_description()
        return base

    # =========================================================================
    # DISPLAY
    # =========================================================================

    def __str__(self) -> str:
        return f"Curriculum(uid={self.uid}, title='{self.title}')"

    def __repr__(self) -> str:
        return (
            f"Curriculum(uid='{self.uid}', title='{self.title}', "
            f"status={self.status}, domain={self.domain}, "
            f"complexity={self.complexity})"
        )
