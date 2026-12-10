"""Invariants for DTO equality inheritance, Subsystem mapping, and LLMDefaults."""

from __future__ import annotations

import html
import importlib
import inspect
from pathlib import Path

from fasthtml.common import to_xml

from adapters.external.llm.dsl_bridge_factory import create_llm_dsl_bridge
from core.config.unified_config import AskesisConfig
from core.constants import LLMDefaults
from core.models import entity_types
from core.models.entity_dto import EntityDTO
from core.models.enums import Domain, EntityType, NeoLabel, Subsystem
from core.models.exercises.exercise import Exercise
from core.models.exercises.exercise_dto import ExerciseDTO
from core.models.exercises.revised_exercise import RevisedExercise
from core.models.exercises.revised_exercise_dto import RevisedExerciseDTO
from core.models.goal.goal_dto import GoalDTO
from core.models.task.task_dto import TaskDTO
from core.models.user_owned_dto import UserOwnedDTO
from core.ports.output_generator_protocols import OutputInstruction
from core.services.knowledge_grounding_service import GroundingConfig
from core.services.llm_service import LLMConfig
from core.services.prereq_suggestion_service import PrereqSuggestionConfig
from ui.alpine import js_literal
from ui.askesis.chat import render_askesis_shell

APP_ROOT = Path(__file__).resolve().parents[3]


def _all_subclasses(cls: type[object]) -> list[type[object]]:
    found: list[type[object]] = []
    for sub in cls.__subclasses__():
        found.append(sub)
        found.extend(_all_subclasses(sub))
    return found


def test_all_entity_dto_subclasses_inherit_base_equality() -> None:
    """No EntityDTO subclass re-declares __eq__; all inherit EntityDTO.__eq__."""
    for path in sorted((APP_ROOT / "core/models").rglob("*dto*.py")):
        module = ".".join(path.relative_to(APP_ROOT).with_suffix("").parts)
        importlib.import_module(module)

    subclasses = _all_subclasses(EntityDTO)
    assert len(subclasses) >= 27
    redeclared = [cls.__name__ for cls in subclasses if "__eq__" in cls.__dict__]
    assert redeclared == [], f"EntityDTO subclasses re-declared __eq__: {redeclared}"


def test_entity_dto_equality_is_uid_based_and_exact_type() -> None:
    """DTO equality compares by UID within the same DTO class symmetrically."""
    task_a = TaskDTO(uid="task_1", title="First")
    task_a_copy = TaskDTO(uid="task_1", title="Renamed")
    task_b = TaskDTO(uid="task_2", title="First")
    goal_same_uid = GoalDTO(uid="task_1", title="First")
    base_same_uid = EntityDTO(uid="task_1", entity_type=EntityType.TASK)
    owned_a = UserOwnedDTO(uid="uo_1", entity_type=EntityType.TASK)
    owned_a_copy = UserOwnedDTO(uid="uo_1", entity_type=EntityType.TASK, title="Other")

    assert task_a == task_a_copy
    assert task_a != task_b
    assert task_a != goal_same_uid
    assert goal_same_uid != task_a
    assert task_a != base_same_uid
    assert base_same_uid != task_a
    assert owned_a == owned_a_copy


def test_every_entity_type_maps_to_a_subsystem() -> None:
    """All 25 EntityTypes map to their documented Subsystem (SEVEN_SUBSYSTEMS.md)."""
    for entity_type in EntityType:
        assert isinstance(entity_type.subsystem(), Subsystem)

    assert EntityType.KU.subsystem() == Subsystem.KU
    assert EntityType.RESOURCE.subsystem() == Subsystem.KU
    assert EntityType.PATH_STEP.subsystem() == Subsystem.CURRICULUM
    assert EntityType.EXERCISE.subsystem() == Subsystem.CURRICULUM
    for template_type in (
        EntityType.TASK_TEMPLATE,
        EntityType.GOAL_TEMPLATE,
        EntityType.HABIT_TEMPLATE,
        EntityType.EVENT_TEMPLATE,
        EntityType.CHOICE_TEMPLATE,
        EntityType.PRINCIPLE_TEMPLATE,
    ):
        assert template_type.subsystem() == Subsystem.CURRICULUM

    assert EntityType.TASK.subsystem() == Subsystem.ACTIVITY
    assert EntityType.LIFE_PATH.subsystem() == Subsystem.ACTIVITY
    assert EntityType.USER_ENTRY.subsystem() == Subsystem.LEARNING_LOOP
    assert EntityType.ENTRY_REPORT.subsystem() == Subsystem.LEARNING_LOOP
    assert EntityType.ACTIVITY_REPORT.subsystem() == Subsystem.LEARNING_LOOP
    assert EntityType.REVISED_EXERCISE.subsystem() == Subsystem.LEARNING_LOOP
    assert EntityType.INTERACTION.subsystem() == Subsystem.LEARNING_LOOP
    assert EntityType.FORM_TEMPLATE.subsystem() == Subsystem.GROUPS
    assert EntityType.FORM_SUBMISSION.subsystem() == Subsystem.GROUPS

    # Exercise belongs to both Curriculum and Learning Loop (SEVEN_SUBSYSTEMS.md)
    assert EntityType.EXERCISE.subsystems() == frozenset(
        {Subsystem.CURRICULUM, Subsystem.LEARNING_LOOP}
    )
    for entity_type in EntityType:
        if entity_type is EntityType.EXERCISE:
            continue
        assert entity_type.subsystems() == frozenset({entity_type.subsystem()})
    learning_loop_members = {t for t in EntityType if Subsystem.LEARNING_LOOP in t.subsystems()}
    assert EntityType.EXERCISE in learning_loop_members


def test_removed_dead_vocabulary_stays_absent() -> None:
    """Deleted dead aliases and enum members do not reappear."""
    for dead_alias in ("SubmissionEntity", "JournalEntity", "KuEntity"):
        assert dead_alias not in entity_types.__dict__
    assert "is_journal" not in EntityType.__dict__
    assert "JOURNALS" not in Domain.__members__
    assert "REPORT_PROJECT" not in NeoLabel.__members__


def test_domain_and_service_defaults_use_llm_defaults() -> None:
    """Models and configs default to centralized LLMDefaults constants."""
    assert Exercise(uid="ex.test.one", title="Ex").model == LLMDefaults.EXERCISE_MODEL
    assert ExerciseDTO(uid="ex.test.one").model == LLMDefaults.EXERCISE_MODEL
    assert (
        RevisedExercise(uid="re_1", title="Rev", user_uid="user_t").model
        == LLMDefaults.EXERCISE_MODEL
    )
    assert RevisedExerciseDTO(uid="re_1").model == LLMDefaults.EXERCISE_MODEL
    assert OutputInstruction(prompt_text="x").model == LLMDefaults.LIGHTWEIGHT_MODEL
    assert LLMConfig().model_name == LLMDefaults.LIGHTWEIGHT_MODEL
    assert GroundingConfig().judge_model == LLMDefaults.LIGHTWEIGHT_MODEL
    assert PrereqSuggestionConfig().judge_model == LLMDefaults.LIGHTWEIGHT_MODEL
    assert AskesisConfig().llm_model == LLMDefaults.CHAT_MODEL
    assert (
        inspect.signature(create_llm_dsl_bridge).parameters["model"].default
        == LLMDefaults.LIGHTWEIGHT_MODEL
    )
    shell_html = html.unescape(to_xml(render_askesis_shell()))
    assert f"|| {js_literal(LLMDefaults.CHAT_MODEL)}" in shell_html
    assert f"selectedModel = {js_literal(LLMDefaults.CHAT_MODEL)};" in shell_html
