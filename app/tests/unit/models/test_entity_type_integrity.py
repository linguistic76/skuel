"""entity_type integrity.

A DTO or model never carries a type it was not given or does not declare:

- base + intermediate DTOs REQUIRE entity_type (TypeError without it), and every
  call that names one passes it,
- every leaf DTO defaults to the type its class header names, the one its
  model declares, and RAISES on anything else (``ValueError``), from its
  constructor and from ``from_dict``: another type, and a value that only equals
  its own (the plain string, another enum's member),
- frozen leaf models default to their own type and RAISE on the same things, so a
  model never holds a type its DTO would refuse,
- nothing sets ``entity_type`` on an object after it is built: a DTO is mutable,
  so an assignment would pass the constructor's refusal.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from core.models.curriculum_dto import CurriculumDTO
from core.models.entity_dto import EntityDTO
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.activity_enums import ActivityType
from core.models.enums.entity_enums import EntityType
from core.models.goal.goal import Goal
from core.models.goal.goal_dto import GoalDTO
from core.models.habit.habit import Habit
from core.models.habit.habit_dto import HabitDTO
from core.models.ku.ku import Ku
from core.models.task.task import Task
from core.models.user_owned_dto import UserOwnedDTO
from core.models.user_owned_entity import UserOwnedEntity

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


# Each file that sets an attribute named ``entity_type``, and how many statements do.
# Neither sets it on a DTO.
_ENTITY_TYPE_WRITES = {
    # The leaf's dataclass field, set on the class while it is created.
    "core/models/entity_type_declaration.py": 1,
    # A batch executor keeps the model class it was given under that name.
    "adapters/persistence/neo4j/cypher_executor.py": 1,
}


def _writes_to_entity_type(source: str) -> list[int]:
    """The line of each statement that sets or deletes an ``entity_type`` attribute.

    Read: an assignment of any form to ``<object>.entity_type``, and a ``setattr`` /
    ``__setattr__`` / ``delattr`` call that names the attribute in a literal. Not
    read: such a call whose name is computed.
    """
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute):
            if node.attr == "entity_type" and isinstance(node.ctx, ast.Store | ast.Del):
                lines.append(node.lineno)
        elif isinstance(node, ast.Call):
            func = node.func
            called = (
                func.id
                if isinstance(func, ast.Name)
                else func.attr
                if isinstance(func, ast.Attribute)
                else None
            )
            if called in ("setattr", "__setattr__", "delattr") and any(
                isinstance(arg, ast.Constant) and arg.value == "entity_type" for arg in node.args
            ):
                lines.append(node.lineno)
    return sorted(lines)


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

    @pytest.mark.parametrize("dto_class", [EntityDTO, UserOwnedDTO, CurriculumDTO])
    def test_base_and_intermediate_dtos_carry_the_type_they_are_given(self, dto_class):
        """They name no type of their own, so none is refused."""
        for entity_type in EntityType:
            dto = dto_class(uid="x", title="t", entity_type=entity_type)
            assert dto.entity_type is entity_type

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_leaf_dto_defaults_to_its_own_type(self, entity_type):
        dto_class = _leaf_dto(entity_type)
        assert dto_class.__name__ == f"{ENTITY_TYPE_CLASS_MAP[entity_type].__name__}DTO"
        assert dto_class(uid="x", title="t").entity_type is entity_type

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_leaf_dto_refuses_a_type_that_is_not_its_own(self, entity_type):
        """The model's refusal, held one tier out: no leaf DTO holds another leaf's type."""
        dto_class = _leaf_dto(entity_type)
        refusal = f"{dto_class.__name__} constructed with entity_type="
        for foreign in EntityType:
            if foreign is entity_type:
                continue
            with pytest.raises(ValueError, match=refusal):
                dto_class(uid="x", title="t", entity_type=foreign)
            with pytest.raises(ValueError, match=refusal):
                dto_class.from_dict({"uid": "x", "title": "t", "entity_type": foreign.value})

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_leaf_dto_reads_its_own_type_from_stored_properties(self, entity_type):
        dto_class = _leaf_dto(entity_type)
        named = dto_class(uid="x", title="t", entity_type=entity_type)
        stored = dto_class.from_dict({"uid": "x", "title": "t", "entity_type": entity_type.value})
        assert named.entity_type is stored.entity_type is entity_type

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_leaf_dto_refuses_a_value_that_equals_its_type_without_being_it(self, entity_type):
        """``EntityType`` is a ``StrEnum``: its value as a plain string compares equal to it."""
        dto_class = _leaf_dto(entity_type)
        assert entity_type.value == entity_type
        for status in (None, entity_type.default_status()):
            with pytest.raises(ValueError, match=f"{dto_class.__name__} constructed with"):
                dto_class(uid="x", title="t", entity_type=entity_type.value, status=status)

    def test_leaf_dto_refuses_another_enums_member_of_the_same_value(self):
        # Both are StrEnums, so one value makes the two members compare equal.
        assert ActivityType.TASK.value == EntityType.TASK.value
        with pytest.raises(ValueError, match="TaskDTO constructed with entity_type="):
            _leaf_dto(EntityType.TASK)(uid="task_x", title="t", entity_type=ActivityType.TASK)

    @pytest.mark.parametrize(
        "not_its_own",
        [EntityType.HABIT, "habit", "task", ActivityType.TASK],
        ids=["another type", "another type's string", "its own string", "another enum's member"],
    )
    def test_a_leaf_dto_and_its_model_refuse_the_same_type(self, not_its_own):
        """Both tiers raise ``ValueError`` and name the class, the type and the one expected."""
        with pytest.raises(ValueError, match="constructed with entity_type=") as from_dto:
            _leaf_dto(EntityType.TASK)(uid="task_x", title="t", entity_type=not_its_own)
        with pytest.raises(ValueError, match="constructed with entity_type=") as from_model:
            Task(uid="task_x", title="t", user_uid="u", entity_type=not_its_own)
        assert str(from_dto.value) == str(from_model.value).replace("Task ", "TaskDTO ", 1)

    def test_the_census_reads_a_write_to_entity_type(self):
        source = (
            "dto.entity_type = EntityType.GOAL\n"
            "kind = dto.entity_type\n"
            "first.entity_type, second = pair\n"
            'setattr(dto, "entity_type", kind)\n'
            'object.__setattr__(dto, "entity_type", kind)\n'
            "setattr(dto, name, kind)\n"
            "del dto.entity_type\n"
            "dto.entity_type.label = kind\n"
            "if dto.entity_type == kind: pass\n"
        )
        assert _writes_to_entity_type(source) == [1, 3, 4, 5, 7]

    def test_nothing_sets_entity_type_after_construction(self):
        """A DTO is mutable, so the constructor's refusal holds only while nothing assigns."""
        found: dict[str, int] = {}
        for tree in _PYTHON_TREES:
            for path in sorted((APP_ROOT / tree).rglob("*.py")):
                source = path.read_text(encoding="utf-8")
                if "entity_type" not in source:
                    continue
                lines = _writes_to_entity_type(source)
                if lines:
                    found[path.relative_to(APP_ROOT).as_posix()] = len(lines)
        assert found == _ENTITY_TYPE_WRITES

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

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_leaf_model_refuses_everything_but_its_own_member(self, entity_type):
        """Another type, and a value that only equals its own: what its DTO refuses."""
        model = ENTITY_TYPE_CLASS_MAP[entity_type]
        kwargs = {"uid": "x", "title": "t"}
        if issubclass(model, UserOwnedEntity):
            kwargs["user_uid"] = "u"
        assert model(**kwargs, entity_type=entity_type).entity_type is entity_type
        refusal = f"{model.__name__} constructed with entity_type="
        foreign = [other for other in EntityType if other is not entity_type]
        for not_its_own in (*foreign, entity_type.value):
            for status in (None, entity_type.default_status()):
                with pytest.raises(ValueError, match=refusal):
                    model(**kwargs, entity_type=not_its_own, status=status)

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_every_leaf_model_converts_to_its_dto_and_back(self, entity_type):
        """What a model holds, its DTO accepts: the two tiers refuse the same things."""
        model = ENTITY_TYPE_CLASS_MAP[entity_type]
        kwargs = {"uid": "x", "title": "t"}
        if issubclass(model, UserOwnedEntity):
            kwargs["user_uid"] = "u"
        dto = model(**kwargs).to_dto()
        assert type(dto) is _leaf_dto(entity_type)
        assert dto.entity_type is entity_type
        assert model.from_dto(dto).entity_type is entity_type
