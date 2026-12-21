"""entity_type integrity.

A model never carries a type it does not declare:

- a frozen leaf model defaults to the type its class header names and RAISES
  (``ValueError``) on anything else: another type, and a value that only equals its
  own (the plain string, another enum's member);
- a base class names no type: ``Entity``, ``UserOwnedEntity`` or ``Curriculum`` built
  with none is refused, and holds whichever one it is given;
- nothing sets ``entity_type`` on an object after it is built: a frozen model refuses
  a plain assignment, so the census also reads ``setattr`` and ``object.__setattr__``.
"""

from __future__ import annotations

import ast
from dataclasses import MISSING, fields
from pathlib import Path

import pytest

from core.models.curriculum import Curriculum
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.ku.ku import Ku
from core.models.task.task import Task
from core.models.user_owned_entity import UserOwnedEntity

APP_ROOT = Path(__file__).resolve().parents[3]

# Every first-party tree: the ones a type checker reads, scripts and tests.
_PYTHON_TREES = ("core", "adapters", "ui", "services_bootstrap", "scripts", "tests")

# Each file that sets an attribute named ``entity_type``, and how many statements do.
# Neither sets it on a model.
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


class TestNothingSetsEntityType:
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
        """The constructor's refusal holds only while nothing assigns afterwards."""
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
        """Another type, and a value that only equals its own."""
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


_BASES = [
    (Entity, {"uid": "x", "title": "t"}),
    (UserOwnedEntity, {"uid": "x", "title": "t", "user_uid": "u"}),
    (Curriculum, {"uid": "x", "title": "t"}),
]


class TestTheBaseNamesNoType:
    """A Ku is one type among 25: no base class is one by default."""

    @pytest.mark.parametrize(("base", "kwargs"), _BASES)
    def test_a_base_built_with_no_type_is_refused(self, base, kwargs):
        with pytest.raises(TypeError, match="entity_type"):
            base(**kwargs)

    @pytest.mark.parametrize(("base", "kwargs"), _BASES)
    @pytest.mark.parametrize("entity_type", [EntityType.KU, EntityType.TASK])
    def test_a_base_holds_the_type_it_is_given(self, base, kwargs, entity_type):
        assert base(**kwargs, entity_type=entity_type).entity_type is entity_type

    @pytest.mark.parametrize("base", [base for base, _ in _BASES])
    def test_a_base_declares_no_default(self, base):
        declared = {f.name: f for f in fields(base)}["entity_type"]
        assert declared.default is MISSING
        assert declared.default_factory is MISSING

    @pytest.mark.parametrize("entity_type", list(EntityType))
    def test_every_leaf_still_defaults_to_its_own_type(self, entity_type):
        declared = {f.name: f for f in fields(ENTITY_TYPE_CLASS_MAP[entity_type])}["entity_type"]
        assert declared.default is entity_type
