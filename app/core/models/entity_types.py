"""
Entity Type Aliases and Class Dispatch Map
==========================================

Type aliases and the EntityType→class map for all 25 entity types.

For construction: Use the specific subclass (Task, Ku, Goal, etc.)
For reading a node of a type known only at run time: ENTITY_TYPE_CLASS_MAP[entity_type]
For type annotations: Use Entity (base type for all domain models)
For domain-specific annotations: Use ActivityEntity, CurriculumEntity, ReportEntity

Importing this module loads all 25 leaf subclasses so ``Entity.__init_subclass__``
registers each one. ``ENTITY_TYPE_CLASS_MAP`` exposes that registry directly.

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from collections.abc import Mapping

from core.models.choice.choice import Choice
from core.models.entity import Entity
from core.models.enums.entity_enums import EntityType
from core.models.event.event import Event
from core.models.exercises.exercise import Exercise
from core.models.exercises.revised_exercise import RevisedExercise
from core.models.forms.form_submission import FormSubmission
from core.models.forms.form_template import FormTemplate
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.interaction.interaction import Interaction
from core.models.ku.ku import Ku
from core.models.life_path.life_path import LifePath
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.principle.principle import Principle
from core.models.report.activity_report import ActivityReport
from core.models.report.entry_report import EntryReport
from core.models.resource.resource import Resource
from core.models.task.task import Task
from core.models.templates.choice_template import ChoiceTemplate
from core.models.templates.event_template import EventTemplate
from core.models.templates.goal_template import GoalTemplate
from core.models.templates.habit_template import HabitTemplate
from core.models.templates.principle_template import PrincipleTemplate
from core.models.templates.task_template import TaskTemplate
from core.models.user_entry.user_entry import UserEntry

# =============================================================================
# NARROWER TYPE ALIASES — for services that handle a subset of entity types
#
# Use these instead of Entity when a service only handles a specific domain group.
# =============================================================================

# Activity entities — user-owned entities with user_uid and priority
ActivityEntity = Task | Goal | Habit | Event | Choice | Principle

# Curriculum entities — carry learning_level, quality_score, sel_category, etc.
# PathStep is THE curriculum content entity; Curriculum is the base class.
CurriculumEntity = PathStep | LearningPath | Exercise

# Report entities — report output (no file fields, report-specific fields)
ReportEntity = ActivityReport | EntryReport

# =============================================================================
# TYPE CLASS MAP — derived from Entity.__init_subclass__ registrations
#
# Maps EntityType to domain-specific subclass. Used by a read that learns a
# node's type at run time (the sharing backend) and by the per-type checks.
# =============================================================================
ENTITY_TYPE_CLASS_MAP: Mapping[EntityType, type[Entity]] = Entity.registered_types()

__all__ = [
    "ENTITY_TYPE_CLASS_MAP",
    "ActivityEntity",
    "ActivityReport",
    "Choice",
    "ChoiceTemplate",
    "CurriculumEntity",
    "EntryReport",
    "Event",
    "EventTemplate",
    "Exercise",
    "FormSubmission",
    "FormTemplate",
    "Goal",
    "GoalTemplate",
    "Habit",
    "HabitTemplate",
    "Interaction",
    "Ku",
    "LearningPath",
    "LifePath",
    "PathStep",
    "Principle",
    "PrincipleTemplate",
    "ReportEntity",
    "Resource",
    "RevisedExercise",
    "Task",
    "TaskTemplate",
    "UserEntry",
]
