"""
PathStep - THE Curriculum Content Entity
=========================================

Frozen dataclass for path step entities (EntityType.PATH_STEP).
A PathStep is THE unit for learning — it composes atomic Kus into coherent
learning content and sits within a LearningPath.

3-level hierarchy: LearningPath -> PathStep -> Ku

Inherits common fields from Entity via Curriculum. Adds its own:
- Intent (1): intent
- Body (1): word_count
- NOUS membership (2): nous, nous_subtopic
- Knowledge references (1): knowledge_uids (graph-native, reconstructed from CONTAINS_KNOWLEDGE)
- Path relationship (2): learning_path_uid, sequence
- Mastery (3): mastery_threshold, estimated_hours, step_difficulty
- Substance (12): the five credit counters, the stamp of each one's latest credit, and
  the score's cache pair

Key relationships:
- USES_KU -> Ku (content composition)
- CONTAINS_KNOWLEDGE -> Ku (knowledge reference)
- TRAINS_KU -> Ku (learning objectives)
- ORGANIZES -> PathStep (emergent MOC identity)
- Activity Templates: HAS_TASK_TEMPLATE, HAS_HABIT_TEMPLATE, … (a learner's own
  Activities spawn from them on engagement and carry ``source_path_step_uid``)
- Learning states: VIEWED, IN_PROGRESS, MASTERED, BOOKMARKED (on user relationships)

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from math import exp, log
from types import MappingProxyType
from typing import Any, ClassVar

from core.models.curriculum import Curriculum
from core.models.enums.curriculum_enums import StepDifficulty
from core.models.enums.entity_enums import EntityType
from core.utils.timestamp_helpers import as_utc, now_utc


@dataclass(frozen=True, kw_only=True)
class PathStep(Curriculum, entity_type=EntityType.PATH_STEP):
    """
    THE curriculum content entity (EntityType.PATH_STEP).

    A PathStep composes atomic Kus into coherent learning content and sits
    within a LearningPath. Adds its intent, knowledge references, path relationship,
    authored mastery metadata and the substance counters to what it inherits from
    Curriculum.

    Substance: how the step's knowledge is LIVED — applied in tasks, practiced in
    events, built into habits, reflected in entries, informing choices. A credit names a
    Ku or a step; the backend's increment counts it on the node it names and on each step
    composing a named Ku. See: /docs/architecture/knowledge_substance_philosophy.md
    """

    # Node state: properties the node carries that the class does not declare
    # (core/models/node_state.py):
    # ``hub_score``, the cached degree centrality (``compute_hub_scores``, read by the
    # foundational-knowledge query).
    NODE_STATE: ClassVar[frozenset[str]] = frozenset({"hub_score"})

    # Activity-instance keys a step names no field for, each with the template key an
    # author who writes it means; the write gate refuses the file and suggests that key
    # (``nearest_field_names``). A step names Activities at the template grain only — a
    # template is nobody's, and a learner who engages the step gets their own Activity
    # from it — so no step names one user's Activity on shared curriculum.
    SUGGESTED_KEYS: ClassVar[Mapping[str, str]] = MappingProxyType(
        {
            "habit_uids": "habit_template_uids",
            "task_uids": "task_template_uids",
            "event_uids": "event_template_uids",
            "goal_uids": "goal_template_uids",
            "principle_uids": "principle_template_uids",
            "choice_uids": "choice_template_uids",
        }
    )

    def __post_init__(self) -> None:
        """Normalize list-authored NOUS fields to tuples, then delegate to Entity."""
        if isinstance(self.nous, list):
            object.__setattr__(self, "nous", tuple(self.nous))
        if isinstance(self.nous_subtopic, list):
            object.__setattr__(self, "nous_subtopic", tuple(self.nous_subtopic))
        super().__post_init__()

    # =========================================================================
    # INTENT
    # =========================================================================
    intent: str | None = None  # Learning intent for this step
    # The number of words in the lesson body, counted by the vault sync when it
    # moves the body into the step's content chunks.
    word_count: int = 0

    # =========================================================================
    # NOUS TOPIC MEMBERSHIP
    # =========================================================================
    # Which of the 11 official NOUS topic sections this PathStep belongs to
    # (stories, body, self-awareness, ...). Multi-topic allowed; empty =
    # deliberately unassigned (rawness principle). Authored in vault YAML
    # as `nous:`.
    nous: tuple[str, ...] = ()
    # NOUS sub-topic membership — 2nd taxonomy level beneath `nous` (mirrors Ku).
    # Multi-valued; empty = unassigned. Authored in vault YAML as `nous_subtopic:`.
    # Symmetric with `nous` so subtopic-scoped search/RAG includes PathStep content
    # (else the subtopic predicate would drop every PathStep card + body chunk).
    nous_subtopic: tuple[str, ...] = ()

    # =========================================================================
    # KNOWLEDGE REFERENCES (graph-native: reconstructed from CONTAINS_KNOWLEDGE)
    # =========================================================================
    knowledge_uids: tuple[str, ...] = ()  # KU references via CONTAINS_KNOWLEDGE

    # =========================================================================
    # PATH RELATIONSHIP
    # =========================================================================
    learning_path_uid: str | None = None  # PS → LP relationship
    sequence: int | None = None  # Order within learning path

    # =========================================================================
    # MASTERY
    # =========================================================================
    # Authored metadata on the shared step, the same for every learner — not
    # learner state. A learner's mastery of a step is their own
    # (User)-[:MASTERED]->(PathStep) edge (UserContext.mastered_path_steps).
    mastery_threshold: float = 0.7  # Target mastery level the author sets
    estimated_hours: float | None = None  # Estimated time to complete
    step_difficulty: StepDifficulty | None = None  # Difficulty rating

    # =========================================================================
    # SUBSTANCE TRACKING
    # "Applied knowledge, not pure theory"
    # Counted by the substance handlers' increment (KuBackend.increment_substance),
    # never by a vault file. The names are SUBSTANCE_COUNTERS and SUBSTANCE_TIMESTAMPS.
    # =========================================================================
    times_applied_in_tasks: int = 0
    times_practiced_in_events: int = 0
    times_built_into_habits: int = 0
    times_reflected_in_entries: int = 0
    choices_informed_count: int = 0

    last_applied_date: datetime | None = None
    last_practiced_date: datetime | None = None
    last_built_into_habit_date: datetime | None = None
    last_reflected_date: datetime | None = None
    last_choice_informed_date: datetime | None = None

    # Substance cache (lazy calculation with 1-hour TTL)
    _cached_substance_score: float | None = None
    _substance_cache_timestamp: datetime | None = None

    # =========================================================================
    # LEARNING-STEP-SPECIFIC METHODS
    # =========================================================================

    def get_combined_knowledge_uids(self) -> set[str]:
        """Get all knowledge UIDs related to this step."""
        return set(self.knowledge_uids)

    def get_all_knowledge_uids(self) -> set[str]:
        """Alias for get_combined_knowledge_uids."""
        return set(self.knowledge_uids)

    def calculate_learning_impact(self) -> float:
        """Calculate learning impact score (0.0-1.0)."""
        score = 0.0
        if self.knowledge_uids:
            score += min(0.7, len(self.knowledge_uids) * 0.1)
        score += self.difficulty_rating * 0.3
        return min(1.0, score)

    # =========================================================================
    # SUBSTANCE TRACKING
    # "Applied knowledge, not pure theory"
    # =========================================================================

    def substance_score(self, force_recalculate: bool = False) -> float:
        """
        Calculate substance score with time decay (spaced repetition).

        Weighting:
            Habits  0.10/habit  (max 0.30) — lifestyle integration
            Entries 0.07/entry (max 0.20) — metacognition (reflection)
            Events  0.05/event  (max 0.25) — dedicated practice
            Tasks   0.05/task   (max 0.25) — practical application
            Choices 0.07/choice (max 0.15) — decision wisdom

        Time decay: exponential with 30-day half-life, floor at 0.2.
        """
        if (
            not force_recalculate
            and self._cached_substance_score is not None
            and self._substance_cache_timestamp
        ):
            cache_age = now_utc() - as_utc(self._substance_cache_timestamp)
            if cache_age.total_seconds() < 3600:
                return self._cached_substance_score

        score = self._calculate_substance_with_decay()
        object.__setattr__(self, "_cached_substance_score", score)
        object.__setattr__(self, "_substance_cache_timestamp", datetime.now())
        return score

    def _calculate_substance_with_decay(self) -> float:
        """Internal calculation with time-based decay."""
        now = now_utc()
        half_life_days = 30.0
        score = 0.0

        if self.times_built_into_habits > 0:
            w = self._decay_weight(self.last_built_into_habit_date, now, half_life_days)
            score += min(0.30, self.times_built_into_habits * 0.10 * w)

        if self.times_reflected_in_entries > 0:
            w = self._decay_weight(self.last_reflected_date, now, half_life_days)
            score += min(0.20, self.times_reflected_in_entries * 0.07 * w)

        if self.times_practiced_in_events > 0:
            w = self._decay_weight(self.last_practiced_date, now, half_life_days)
            score += min(0.25, self.times_practiced_in_events * 0.05 * w)

        if self.times_applied_in_tasks > 0:
            w = self._decay_weight(self.last_applied_date, now, half_life_days)
            score += min(0.25, self.times_applied_in_tasks * 0.05 * w)

        if self.choices_informed_count > 0:
            w = self._decay_weight(self.last_choice_informed_date, now, half_life_days)
            score += min(0.15, self.choices_informed_count * 0.07 * w)

        return min(1.0, score)

    def _decay_weight(
        self, last_use_date: datetime | None, now: datetime, half_life_days: float
    ) -> float:
        """Exponential decay: e^(-days / half_life), floor at 0.2."""
        if not last_use_date:
            return 0.2
        days_since_use = (now - as_utc(last_use_date)).days
        return max(0.2, exp(-days_since_use / half_life_days))

    def is_theoretical_only(self) -> bool:
        """Substance < 0.2 = pure theory."""
        return self.substance_score() < 0.2

    def is_well_practiced(self) -> bool:
        """Substance >= 0.7 = deeply embedded."""
        return self.substance_score() >= 0.7

    def needs_more_practice(self) -> bool:
        return (
            self.times_applied_in_tasks < 3
            or self.times_practiced_in_events < 2
            or self.times_built_into_habits == 0
        )

    def get_substantiation_gaps(self) -> list[str]:
        """Identify missing substantiation types for UI recommendations."""
        gaps = []
        if self.times_applied_in_tasks == 0:
            gaps.append("No tasks apply this knowledge")
        if self.times_practiced_in_events == 0:
            gaps.append("No events practice this knowledge")
        if self.times_built_into_habits == 0:
            gaps.append("Not built into any habits")
        if self.times_reflected_in_entries == 0:
            gaps.append("No reflective entries")
        if self.choices_informed_count == 0:
            gaps.append("Has not informed any choices/decisions")
        return gaps

    def needs_review(self) -> bool:
        """Spaced repetition: once-substantiated knowledge decayed below 0.5."""
        return self.substance_score() < 0.5 and self._was_once_substantiated()

    def _was_once_substantiated(self) -> bool:
        return (
            self.times_applied_in_tasks > 2
            or self.times_practiced_in_events > 1
            or self.times_built_into_habits > 0
        )

    def days_until_review_needed(self) -> int | None:
        """Predict when substance drops below 0.5, or None if never substantiated."""
        if not self._was_once_substantiated():
            return None

        current_score = self.substance_score(force_recalculate=True)
        if current_score < 0.5:
            return 0

        # Read as instants before max(), not just before the subtraction: a mix
        # of zoned and naive timestamps makes the comparison itself raise.
        activity_dates = [
            as_utc(d)
            for d in [
                self.last_applied_date,
                self.last_practiced_date,
                self.last_built_into_habit_date,
                self.last_reflected_date,
                self.last_choice_informed_date,
            ]
            if d is not None
        ]
        if not activity_dates:
            return 0

        most_recent_date = max(activity_dates)
        half_life_days = 30
        threshold_days = -half_life_days * log(0.5)  # ~21 days
        days_since_use = (now_utc() - most_recent_date).days
        return max(0, int(threshold_days - days_since_use))

    def get_substantiation_summary(self) -> dict[str, Any]:
        """Comprehensive substantiation summary for UI display."""
        score = self.substance_score()
        gaps = self.get_substantiation_gaps()

        task_progress = min(1.0, (self.times_applied_in_tasks * 0.05) / 0.25)
        event_progress = min(1.0, (self.times_practiced_in_events * 0.05) / 0.25)
        habit_progress = min(1.0, (self.times_built_into_habits * 0.10) / 0.30)
        entry_progress = min(1.0, (self.times_reflected_in_entries * 0.07) / 0.20)
        choice_progress = min(1.0, (self.choices_informed_count * 0.07) / 0.15)

        recommendations = []
        if "No tasks apply this knowledge" in gaps:
            recommendations.append(
                {
                    "type": "task",
                    "message": f"Create a task that applies: {self.title}",
                    "impact": "+0.05 substance per task (max +0.25)",
                }
            )
        if "Not built into any habits" in gaps:
            recommendations.append(
                {
                    "type": "habit",
                    "message": f"Build a habit around: {self.title}",
                    "impact": "+0.10 substance per habit (max +0.30)",
                }
            )
        if "No reflective entries" in gaps:
            recommendations.append(
                {
                    "type": "entry",
                    "message": f"Reflect on your experience with: {self.title}",
                    "impact": "+0.07 substance per reflection (max +0.20)",
                }
            )

        if score >= 0.7:
            status = "Well practiced! Keep it up."
        elif score >= 0.5:
            status = "Solid foundation. Practice more to deepen mastery."
        elif score >= 0.3:
            status = "Applied but not yet integrated. Build habits."
        elif score > 0:
            status = "Theoretical knowledge. Apply in projects."
        else:
            status = "Pure theory. Create tasks and practice."

        return {
            "substance_score": round(score, 2),
            "breakdown": {
                "tasks": {
                    "count": self.times_applied_in_tasks,
                    "progress": round(task_progress, 2),
                    "max_score": 0.25,
                },
                "events": {
                    "count": self.times_practiced_in_events,
                    "progress": round(event_progress, 2),
                    "max_score": 0.25,
                },
                "habits": {
                    "count": self.times_built_into_habits,
                    "progress": round(habit_progress, 2),
                    "max_score": 0.30,
                },
                "entries": {
                    "count": self.times_reflected_in_entries,
                    "progress": round(entry_progress, 2),
                    "max_score": 0.20,
                },
                "choices": {
                    "count": self.choices_informed_count,
                    "progress": round(choice_progress, 2),
                    "max_score": 0.15,
                },
            },
            "gaps": gaps,
            "review_status": {
                "needs_review": self.needs_review(),
                "days_until_review": self.days_until_review_needed(),
            },
            "recommendations": recommendations,
            "status_message": status,
            "is_theoretical_only": self.is_theoretical_only(),
            "is_well_practiced": self.is_well_practiced(),
        }

    # =========================================================================
    # OVERRIDES
    # =========================================================================

    def get_summary(self, max_length: int = 200) -> str:
        """Get a summary of the path step."""
        text = self.intent or self.description or ""
        if len(text) <= max_length:
            return text
        return text[: max_length - 3] + "..."

    # =========================================================================
    # DISPLAY
    # =========================================================================

    def __str__(self) -> str:
        return f"PathStep(uid={self.uid}, sequence={self.sequence}, title='{self.title}')"

    def __repr__(self) -> str:
        return (
            f"PathStep(uid='{self.uid}', title='{self.title}', "
            f"status={self.status}, sequence={self.sequence}, "
            f"mastery_threshold={self.mastery_threshold})"
        )
