"""
Curriculum Hierarchy Tests
=============================

Tests for the Curriculum base class and leaf class hierarchy. Verifies:

1. Curriculum base class field inheritance from Entity (it names no type: it holds
   the one it is given)
2. PathStep leaf class defaults to EntityType.PATH_STEP and rejects a mismatch (G6)
3. PathStep and LearningPath inherit from Curriculum (not Entity)
4. A PathStep's substance methods work with real data
5. Learning methods (complexity, SEL, level) work correctly
6. An unauthored complexity or level is stored and read back as none
"""

from datetime import datetime, timedelta

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.curriculum import Curriculum
from core.models.entity import Entity
from core.models.enums import Domain, KuComplexity, LearningLevel, SELCategory
from core.models.enums.entity_enums import EntityType
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from tests.helpers.stored_node import STAMPS


def _curriculum(**fields: object) -> Curriculum:
    """The intermediate itself, given a type: it names none and has no default."""
    return Curriculum(entity_type=EntityType.PATH_STEP, **fields)  # type: ignore[arg-type]


def _step(**fields: object) -> PathStep:
    """A path step: the curriculum type that holds the substance counters."""
    return PathStep(**fields)  # type: ignore[arg-type]


# =========================================================================
# Curriculum creation and field defaults
# =========================================================================


class TestCurriculumKuCreation:
    """Test Curriculum instantiation and defaults."""

    def test_basic_creation(self):
        """Curriculum base class can be created with a uid, a title and a type."""
        cu = _curriculum(uid="ku_test_abc", title="Test Curriculum")
        assert cu.uid == "ku_test_abc"
        assert cu.title == "Test Curriculum"
        assert type(cu) is Curriculum
        assert cu.entity_type is EntityType.PATH_STEP

    def test_does_not_force_entity_type(self):
        """Curriculum base class does NOT force entity_type — only leaf classes do."""
        # Passing entity_type=TASK is preserved (Curriculum is a base class, not a leaf)
        cu = Curriculum(uid="ku_test", title="Test", entity_type=EntityType.TASK)
        assert cu.entity_type == EntityType.TASK  # Not overridden

    def test_path_step_leaf_rejects_wrong_type(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            PathStep(uid="ps:test", title="Test", entity_type=EntityType.TASK)

    def test_path_step_basic_creation(self):
        """PathStep can be created and is a Curriculum instance."""
        ps = PathStep(uid="ps:python_abc123", title="Python Basics")
        assert ps.uid == "ps:python_abc123"
        assert ps.entity_type == EntityType.PATH_STEP
        assert isinstance(ps, Curriculum)
        assert isinstance(ps, Entity)

    def test_learning_field_defaults(self):
        """Learning metadata fields have correct defaults."""
        cu = _curriculum(uid="ku_test", title="Test")
        assert cu.complexity is None
        assert cu.learning_level is None
        assert cu.sel_category is None
        assert cu.quality_score == 0.0
        assert cu.estimated_time_minutes == 15
        assert cu.difficulty_rating == 0.5
        assert cu.semantic_links == ()
        assert cu.target_age_range is None
        assert cu.learning_objectives == ()

    def test_substance_counter_defaults(self):
        """Substance counters default to 0, dates to None."""
        cu = _step(uid="ps.test.step", title="Test")
        assert cu.times_applied_in_tasks == 0
        assert cu.times_practiced_in_events == 0
        assert cu.times_built_into_habits == 0
        assert cu.times_reflected_in_entries == 0
        assert cu.choices_informed_count == 0
        assert cu.last_applied_date is None
        assert cu.last_practiced_date is None
        assert cu.last_built_into_habit_date is None
        assert cu.last_reflected_date is None
        assert cu.last_choice_informed_date is None

    def test_inherits_entity_fields(self):
        """Curriculum inherits Entity identity/status fields (no user_uid)."""
        cu = _curriculum(
            uid="ku_test",
            title="Test",
            domain=Domain.TECH,
            tags=("python", "testing"),
        )
        # Curriculum is a shared type — user_uid only exists on UserOwnedEntity subclasses
        assert not hasattr(cu, "user_uid")
        assert cu.domain == Domain.TECH
        assert cu.tags == ("python", "testing")


# =========================================================================
# Hierarchy: PathStep and LearningPath inherit Curriculum
# =========================================================================


class TestCurriculumKuHierarchy:
    """Verify PathStep and LearningPath inherit from Curriculum."""

    def test_path_step_is_curriculum_ku(self):
        """PathStep IS a Curriculum."""
        ls = PathStep(uid="ls_test", title="Step 1")
        assert isinstance(ls, Curriculum)
        assert isinstance(ls, Entity)

    def test_learning_path_is_curriculum_ku(self):
        """LearningPath IS a Curriculum."""
        lp = LearningPath(uid="lp_test", title="Path 1")
        assert isinstance(lp, Curriculum)
        assert isinstance(lp, Entity)

    def test_path_step_inherits_curriculum_fields(self):
        """PathStep has all Curriculum fields via inheritance."""
        ls = PathStep(
            uid="ls_test",
            title="Step",
            complexity=KuComplexity.ADVANCED,
            learning_level=LearningLevel.EXPERT,
            difficulty_rating=0.9,
            times_applied_in_tasks=3,
        )
        assert ls.complexity == KuComplexity.ADVANCED
        assert ls.learning_level == LearningLevel.EXPERT
        assert ls.difficulty_rating == 0.9
        assert ls.times_applied_in_tasks == 3

    def test_learning_path_inherits_curriculum_fields(self):
        """LearningPath has all Curriculum fields via inheritance."""
        lp = LearningPath(
            uid="lp_test",
            title="Path",
            complexity=KuComplexity.BASIC,
            estimated_time_minutes=60,
            semantic_links=("ku_a", "ku_b"),
        )
        assert lp.complexity == KuComplexity.BASIC
        assert lp.estimated_time_minutes == 60
        assert lp.semantic_links == ("ku_a", "ku_b")

    def test_path_step_scores_its_own_substance(self):
        """A PathStep computes its substance score from its own counters."""
        ls = PathStep(
            uid="ls_test",
            title="Step",
            times_applied_in_tasks=5,
            times_practiced_in_events=3,
            last_applied_date=datetime.now(),
            last_practiced_date=datetime.now(),
        )
        score = ls.substance_score()
        assert score > 0.0, "A credited step scores above zero"


# =========================================================================
# Curriculum learning methods
# =========================================================================


class TestCurriculumKuLearningMethods:
    """Test curriculum-specific learning methods."""

    def test_is_advanced(self):
        cu = _curriculum(uid="ku_test", title="Test", complexity=KuComplexity.ADVANCED)
        assert cu.is_advanced() is True
        assert cu.is_basic() is False

    def test_is_basic(self):
        cu = _curriculum(uid="ku_test", title="Test", complexity=KuComplexity.BASIC)
        assert cu.is_basic() is True
        assert cu.is_advanced() is False

    def test_complexity_score(self):
        basic = _curriculum(uid="ku_b", title="B", complexity=KuComplexity.BASIC)
        medium = _curriculum(uid="ku_m", title="M", complexity=KuComplexity.MEDIUM)
        advanced = _curriculum(uid="ku_a", title="A", complexity=KuComplexity.ADVANCED)
        assert basic.complexity_score() == 1
        assert medium.complexity_score() == 2
        assert advanced.complexity_score() == 3

    def test_unauthored_complexity_is_neither_level_nor_scored(self):
        """Curriculum that authored no complexity reads as no level, never a stand-in."""
        cu = _curriculum(uid="ku_n", title="N", domain=Domain.TECH)
        assert cu.complexity is None
        assert cu.complexity_score() is None
        assert cu.is_advanced() is False
        assert cu.is_basic() is False
        assert cu.requires_prerequisites() is False

    def test_unauthored_complexity_survives_the_mapper_round_trip(self):
        """A node with no complexity reads as a model with none, and is stored back so."""
        step = from_neo4j_node({"uid": "ps.test.n", "title": "N", **STAMPS}, PathStep)
        assert step.complexity is None
        assert from_neo4j_node(to_neo4j_node(step, PathStep), PathStep).complexity is None

    def test_unauthored_level_survives_the_mapper_round_trip(self):
        """A node with no learning level reads as a model with none, and is stored back so."""
        path = from_neo4j_node({"uid": "lp.test.n", "title": "N", **STAMPS}, LearningPath)
        assert path.learning_level is None
        stored = to_neo4j_node(path, LearningPath)
        assert from_neo4j_node(stored, LearningPath).learning_level is None
        assert (
            from_neo4j_node({"uid": "ps.test.n", "title": "N", **STAMPS}, PathStep).learning_level
            is None
        )

    def test_requires_prerequisites(self):
        """Advanced TECH knowledge requires prerequisites."""
        cu = _curriculum(
            uid="ku_test", title="Test", domain=Domain.TECH, complexity=KuComplexity.ADVANCED
        )
        assert cu.requires_prerequisites() is True

        # Non-TECH advanced doesn't require prerequisites
        cu2 = _curriculum(
            uid="ku_test2", title="Test2", domain=Domain.HEALTH, complexity=KuComplexity.ADVANCED
        )
        assert cu2.requires_prerequisites() is False

    def test_is_quick_win(self):
        """Short duration + low difficulty = quick win."""
        cu = _curriculum(
            uid="ku_test", title="Test", estimated_time_minutes=5, difficulty_rating=0.2
        )
        assert cu.is_quick_win() is True

        cu2 = _curriculum(
            uid="ku_test2", title="Test2", estimated_time_minutes=30, difficulty_rating=0.8
        )
        assert cu2.is_quick_win() is False

    def test_is_challenging(self):
        cu = _curriculum(uid="ku_test", title="Test", difficulty_rating=0.8)
        assert cu.is_challenging() is True

    def test_matches_time_available(self):
        cu = _curriculum(uid="ku_test", title="Test", estimated_time_minutes=15)
        assert cu.matches_time_available(20) is True
        assert cu.matches_time_available(10) is False

    @pytest.mark.parametrize("learner_level", list(LearningLevel))
    def test_unauthored_level_fits_every_learner(self, learner_level: LearningLevel):
        """Curriculum that authored no level holds no learner back, and claims no level."""
        cu = _curriculum(uid="ku_n", title="N")
        assert cu.is_appropriate_for_level(learner_level) is True
        assert cu.is_beginner_level() is False

    def test_unauthored_level_reads_none_in_the_sel_context(self):
        ctx = _curriculum(uid="ku_n", title="N").get_sel_context()
        assert ctx["learning_level"] is None
        assert ctx["is_beginner_friendly"] is False

    def test_is_appropriate_for_level(self):
        beginner = _curriculum(uid="ku_test", title="Test", learning_level=LearningLevel.BEGINNER)
        assert beginner.is_appropriate_for_level(LearningLevel.BEGINNER) is True
        assert beginner.is_appropriate_for_level(LearningLevel.EXPERT) is True

        expert = _curriculum(uid="ku_test2", title="Test2", learning_level=LearningLevel.EXPERT)
        assert expert.is_appropriate_for_level(LearningLevel.BEGINNER) is False
        assert expert.is_appropriate_for_level(LearningLevel.EXPERT) is True


# =========================================================================
# PathStep substance tracking
# =========================================================================


class TestCurriculumKuSubstance:
    """Test substance score calculation on a PathStep."""

    def test_zero_substance_when_no_activity(self):
        """No activity means substance score = 0."""
        cu = _step(uid="ku_test", title="Test")
        assert cu.substance_score() == 0.0

    def test_substance_increases_with_activity(self):
        """Activity counters increase substance score."""
        cu = _step(
            uid="ku_test",
            title="Test",
            times_applied_in_tasks=3,
            times_practiced_in_events=2,
            times_built_into_habits=1,
            last_applied_date=datetime.now(),
            last_practiced_date=datetime.now(),
            last_built_into_habit_date=datetime.now(),
        )
        score = cu.substance_score()
        assert score > 0.0

    def test_substance_capped_at_1(self):
        """Substance score cannot exceed 1.0."""
        cu = _step(
            uid="ku_test",
            title="Test",
            times_applied_in_tasks=100,
            times_practiced_in_events=100,
            times_built_into_habits=100,
            times_reflected_in_entries=100,
            choices_informed_count=100,
            last_applied_date=datetime.now(),
            last_practiced_date=datetime.now(),
            last_built_into_habit_date=datetime.now(),
            last_reflected_date=datetime.now(),
            last_choice_informed_date=datetime.now(),
        )
        assert cu.substance_score() <= 1.0

    def test_needs_review_for_decayed_substance(self):
        """Once-substantiated knowledge with old dates needs review."""
        old_date = datetime.now() - timedelta(days=90)
        cu = _step(
            uid="ku_test",
            title="Test",
            times_applied_in_tasks=5,
            times_practiced_in_events=3,
            times_built_into_habits=1,
            last_applied_date=old_date,
            last_practiced_date=old_date,
            last_built_into_habit_date=old_date,
        )
        assert cu.needs_review() is True

    def test_no_review_needed_for_fresh_substance(self):
        """Recently practiced knowledge doesn't need review."""
        cu = _step(
            uid="ku_test",
            title="Test",
            times_applied_in_tasks=5,
            times_practiced_in_events=3,
            times_built_into_habits=1,
            last_applied_date=datetime.now(),
            last_practiced_date=datetime.now(),
            last_built_into_habit_date=datetime.now(),
        )
        assert cu.needs_review() is False

    def test_get_substantiation_gaps(self):
        """Gaps identify missing substantiation types."""
        cu = _step(
            uid="ku_test",
            title="Test",
            times_applied_in_tasks=3,
            # Everything else is 0
        )
        gaps = cu.get_substantiation_gaps()
        assert "No tasks apply this knowledge" not in gaps  # tasks > 0
        assert "No events practice this knowledge" in gaps
        assert "Not built into any habits" in gaps
        assert "No reflective entries" in gaps
        assert "Has not informed any choices/decisions" in gaps

    def test_is_theoretical_only(self):
        """Substance < 0.2 = theoretical only."""
        cu = _step(uid="ku_test", title="Test")
        assert cu.is_theoretical_only() is True

    def test_substance_cache_used(self):
        """Substance score uses cache on second call."""
        cu = _step(
            uid="ku_test",
            title="Test",
            times_applied_in_tasks=3,
            last_applied_date=datetime.now(),
        )
        score1 = cu.substance_score()
        score2 = cu.substance_score()
        assert score1 == score2


# =========================================================================
# SEL framework integration
# =========================================================================


class TestCurriculumKuSEL:
    """Test SEL framework methods on Curriculum."""

    def test_get_sel_context_with_category(self):
        """get_sel_context returns SEL category details."""
        cu = _curriculum(
            uid="ku_test",
            title="Test",
            sel_category=SELCategory.SELF_AWARENESS,
            learning_level=LearningLevel.INTERMEDIATE,
        )
        ctx = cu.get_sel_context()
        assert ctx["sel_category"] == "self_awareness"
        assert ctx["learning_level"] == "intermediate"
        assert ctx["sel_category_icon"] != ""

    def test_get_sel_context_without_category(self):
        """get_sel_context handles None sel_category."""
        cu = _curriculum(uid="ku_test", title="Test")
        ctx = cu.get_sel_context()
        assert ctx["sel_category"] is None
        assert ctx["sel_category_icon"] == ""
