"""Curriculum-only fields live on the curriculum types, not on ``Entity`` or an Activity.

The learning metadata is declared on ``Curriculum`` and the substance counters on
``PathStep``; a Task has none of them, and ``Entity`` answers for no type.
"""

import dataclasses
from datetime import datetime

from core.models.curriculum import SUBSTANCE_COUNTERS, SUBSTANCE_TIMESTAMPS, Curriculum
from core.models.entity import Entity
from core.models.exercises.exercise import Exercise
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.principle.principle import Principle
from core.models.task.task import Task


class TestCurriculumFieldSeparation:
    """Verify curriculum-only fields live on Curriculum, not Entity/Task."""

    def test_task_ku_lacks_curriculum_fields(self):
        """Task must NOT have the curriculum types' fields (complexity, substance, etc.)."""
        task_field_names = {f.name for f in dataclasses.fields(Task)}
        curriculum_only = {
            "complexity",
            "learning_level",
            "sel_category",
            "quality_score",
            "estimated_time_minutes",
            "difficulty_rating",
            "semantic_links",
            "target_age_range",
            "learning_objectives",
            "times_applied_in_tasks",
            "times_practiced_in_events",
            "times_built_into_habits",
            "times_reflected_in_entries",
            "choices_informed_count",
            "last_applied_date",
            "last_practiced_date",
            "last_built_into_habit_date",
            "last_reflected_date",
            "last_choice_informed_date",
        }
        overlap = task_field_names & curriculum_only
        assert overlap == set(), f"Task should NOT have curriculum fields: {overlap}"

    def test_curriculum_has_the_learning_metadata(self):
        """Curriculum declares the nine learning-metadata fields its leaves share."""
        curriculum_field_names = {f.name for f in dataclasses.fields(Curriculum)}
        expected = {
            "complexity",
            "learning_level",
            "sel_category",
            "quality_score",
            "estimated_time_minutes",
            "difficulty_rating",
            "semantic_links",
            "target_age_range",
            "learning_objectives",
        }
        missing = expected - curriculum_field_names
        assert missing == set(), f"Curriculum missing fields: {missing}"

    def test_the_substance_counters_are_a_path_steps_fields_only(self):
        """A step is credited; a path, an exercise and the intermediate hold no counter."""
        substance = SUBSTANCE_COUNTERS | SUBSTANCE_TIMESTAMPS
        assert substance <= {f.name for f in dataclasses.fields(PathStep)}
        for model in (Curriculum, LearningPath, Exercise):
            assert not substance & {f.name for f in dataclasses.fields(model)}, model.__name__

    def test_substance_and_review_belong_to_the_types_that_have_them(self):
        """The base answers for no type: a Task has neither method, a PathStep both."""
        task = Task(uid="task_test", title="Test Task", user_uid="user_test")
        for name in ("substance_score", "needs_review"):
            assert name not in vars(Entity), name
            assert all(name not in vars(cls) for cls in type(task).__mro__), name
            assert name not in vars(Curriculum), name
            assert name in vars(PathStep), name
            assert all(name not in vars(cls) for cls in LearningPath.__mro__), name
            assert all(name not in vars(cls) for cls in Exercise.__mro__), name
        # A Principle's review is its own rule, declared on Principle.
        assert "needs_review" in vars(Principle)

    def test_the_base_holds_no_predicate_true_of_one_type_only(self):
        """Only a UserEntry can be ``processing``; sharing's rule is the sharing service's."""
        for name in ("is_processing", "is_shareable"):
            assert name not in vars(Entity), name

    def test_a_credited_step_scores_its_substance(self):
        """A PathStep computes its score from its own counters."""
        cu = PathStep(
            uid="ps.test.step",
            title="Test",
            times_applied_in_tasks=5,
            times_practiced_in_events=3,
            times_built_into_habits=2,
            last_applied_date=datetime.now(),
            last_practiced_date=datetime.now(),
            last_built_into_habit_date=datetime.now(),
        )
        score = cu.substance_score()
        assert score > 0.0, "A step with activity should have substance > 0"
        # needs_review depends on decay — just verify it returns bool
        assert isinstance(cu.needs_review(), bool)
