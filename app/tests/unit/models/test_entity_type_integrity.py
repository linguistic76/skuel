"""entity_type integrity.

A DTO or model never carries a type it was not given or does not declare:

- base + intermediate DTOs REQUIRE entity_type (TypeError without it), and every
  call that names one passes it,
- every leaf DTO defaults to the type its class header names, the one its
  model declares,
- frozen leaf models default to their own type and RAISE on a mismatch.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from core.models.curriculum_dto import CurriculumDTO
from core.models.entity_dto import EntityDTO
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.goal.goal import Goal
from core.models.goal.goal_dto import GoalDTO
from core.models.habit.habit import Habit
from core.models.habit.habit_dto import HabitDTO
from core.models.ku.ku import Ku
from core.models.task.task import Task
from core.models.user_owned_dto import UserOwnedDTO

APP_ROOT = Path(__file__).resolve().parents[3]

# Every tree that constructs DTOs: the ones a type checker reads, and scripts.
_PYTHON_TREES = ("core", "adapters", "ui", "services_bootstrap", "scripts", "tests")

# The DTOs that carry any type, and so have no default of their own.
_CARRY_ANY_TYPE = frozenset(cls.__name__ for cls in (EntityDTO, UserOwnedDTO, CurriculumDTO))


def _constructions_naming_no_type(source: str) -> list[int]:
    """The line of each call that constructs a carry-any-type DTO and names no type.

    A ``**mapping`` argument may carry the type, so a call that spreads one is passed.
    """
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        called = (
            func.id
            if isinstance(func, ast.Name)
            else func.attr
            if isinstance(func, ast.Attribute)
            else None
        )
        if called in _CARRY_ANY_TYPE and not any(
            keyword.arg in (None, "entity_type") for keyword in node.keywords
        ):
            lines.append(node.lineno)
    return lines


def _leaf_dto(entity_type: EntityType) -> type[EntityDTO]:
    """The DTO registered for a type, read from the module beside its model's."""
    model = ENTITY_TYPE_CLASS_MAP[entity_type]
    importlib.import_module(f"{model.__module__}_dto")
    return EntityDTO.registered_types()[entity_type]


class TestDTOTier:
    @pytest.mark.parametrize("dto_class", [EntityDTO, UserOwnedDTO, CurriculumDTO])
    def test_base_and_intermediate_dtos_require_entity_type(self, dto_class):
        with pytest.raises(TypeError, match="entity_type"):
            dto_class(uid="x", title="t")

    def test_the_census_reads_a_construction_that_names_no_type(self):
        source = (
            'EntityDTO(uid="a", title="t")\n'
            'models.UserOwnedDTO(uid="b", title="t")\n'
            'CurriculumDTO(uid="c", title="t", entity_type=EntityType.EXERCISE)\n'
            "EntityDTO(**stored)\n"
            'TaskDTO(uid="d", title="t")\n'
        )
        assert _constructions_naming_no_type(source) == [1, 2]

    def test_every_construction_of_a_dto_that_carries_any_type_names_it(self):
        """A type checker is shown a default on every DTO, so it cannot ask this.

        Read: every call that names one of the three. Not read: a call through
        another name, and what a ``**mapping`` holds; the constructor's
        ``TypeError`` is the only check on those.
        """
        constructions = 0
        strays: dict[str, list[int]] = {}
        for tree in _PYTHON_TREES:
            for path in sorted((APP_ROOT / tree).rglob("*.py")):
                source = path.read_text(encoding="utf-8")
                if not any(name in source for name in _CARRY_ANY_TYPE):
                    continue
                constructions += sum(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in _CARRY_ANY_TYPE
                    for node in ast.walk(ast.parse(source))
                )
                lines = _constructions_naming_no_type(source)
                if lines:
                    strays[path.relative_to(APP_ROOT).as_posix()] = lines
        assert strays == {}, f"name entity_type at each construction: {strays}"
        assert constructions > 0, "the census read no construction at all"

    def test_base_dto_accepts_explicit_entity_type(self):
        dto = EntityDTO(uid="x", title="t", entity_type=EntityType.KU)
        assert dto.entity_type is EntityType.KU

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_leaf_dto_defaults_to_its_own_type(self, entity_type):
        dto_class = _leaf_dto(entity_type)
        assert dto_class.__name__ == f"{ENTITY_TYPE_CLASS_MAP[entity_type].__name__}DTO"
        assert dto_class(uid="x", title="t").entity_type is entity_type

    def test_habit_dto_dict_round_trip_carries_honest_type(self):
        """The write path: dto.to_dict() is what gets persisted."""
        dto = HabitDTO(uid="habit_x", title="t", user_uid="user_x")
        assert dto.to_dict()["entity_type"] == "habit"

    def test_goal_dto_dict_round_trip_carries_honest_type(self):
        dto = GoalDTO(uid="goal_x", title="t", user_uid="user_x")
        assert dto.to_dict()["entity_type"] == "goal"


class TestFrozenTier:
    @pytest.mark.parametrize(
        ("model", "kwargs", "expected"),
        [
            (Habit, {"uid": "habit_x", "title": "t", "user_uid": "u"}, EntityType.HABIT),
            (Goal, {"uid": "goal_x", "title": "t", "user_uid": "u"}, EntityType.GOAL),
            (Task, {"uid": "task_x", "title": "t", "user_uid": "u"}, EntityType.TASK),
            (Ku, {"uid": "ku_x", "title": "t"}, EntityType.KU),
        ],
    )
    def test_leaf_model_defaults_to_its_own_type(self, model, kwargs, expected):
        assert model(**kwargs).entity_type is expected

    @pytest.mark.parametrize(
        ("model", "kwargs"),
        [
            (Habit, {"uid": "habit_x", "title": "t", "user_uid": "u"}),
            (Goal, {"uid": "goal_x", "title": "t", "user_uid": "u"}),
            (Task, {"uid": "task_x", "title": "t", "user_uid": "u"}),
        ],
    )
    def test_leaf_model_raises_on_wrong_entity_type(self, model, kwargs):
        """A wrong persisted type fails loudly: no read corrects it."""
        with pytest.raises(ValueError, match="entity_type"):
            model(entity_type=EntityType.KU, **kwargs)

    def test_ku_model_raises_on_wrong_entity_type(self):
        with pytest.raises(ValueError, match="entity_type"):
            Ku(uid="ku_x", title="t", entity_type=EntityType.HABIT)
