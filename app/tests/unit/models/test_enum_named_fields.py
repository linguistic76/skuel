"""Every enum-valued field is typed as its enum.

A field whose name ``ENUM_FIELD_TYPES`` registers is annotated with the registry's enum
on every ``Entity`` subclass, so the persistence mapper, which reads an enum field by its
annotation, reads it as that enum. The classes are found by importing every module under
``core.models``, so a new model is held without being listed here.
"""

from __future__ import annotations

import annotationlib
import importlib
import inspect
import pkgutil
import types
import typing
from enum import Enum
from typing import Any

import pytest

import core.models
from core.models.entity import Entity
from core.models.enum_field_registry import ENUM_FIELD_TYPES


def _pair_id(pair: tuple[type, str]) -> str:
    return f"{pair[0].__name__}.{pair[1]}"


def _import_every_model_module() -> None:
    for module in pkgutil.walk_packages(core.models.__path__, "core.models."):
        importlib.import_module(module.name)


def _first_party_subclasses(root: type) -> set[type]:
    found: set[type] = set()
    pending = [root]
    while pending:
        cls = pending.pop()
        if cls.__module__.startswith("core.") and cls not in found:
            found.add(cls)
            pending.extend(cls.__subclasses__())
    return found


def _annotated_classes() -> list[type]:
    _import_every_model_module()
    return sorted(_first_party_subclasses(Entity), key=lambda cls: cls.__name__)


def _hints(cls: type) -> dict[str, Any]:  # boundary: resolved annotations of any type
    return typing.get_type_hints(cls, format=annotationlib.Format.FORWARDREF)


def _enum_of(hint: Any) -> type[Enum] | None:  # boundary: a resolved annotation
    """The enum an annotation names, alone or as ``X | None``; ``None`` for any other type."""
    if inspect.isclass(hint) and issubclass(hint, Enum):
        return hint
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        members = [arg for arg in typing.get_args(hint) if arg is not type(None)]
        if len(members) == 1:
            return _enum_of(members[0])
    return None


def _own_enum_named_fields() -> list[tuple[type, str]]:
    """(class, field) for each field a class declares itself whose name the registry names."""
    pairs: list[tuple[type, str]] = []
    for cls in _annotated_classes():
        own = annotationlib.get_annotations(cls, format=annotationlib.Format.FORWARDREF)
        pairs.extend((cls, name) for name in sorted(own) if name in ENUM_FIELD_TYPES)
    return pairs


_ENUM_NAMED = _own_enum_named_fields()


class TestTheWalkReachesEveryClass:
    def test_it_finds_the_models_it_holds(self) -> None:
        names = {cls.__name__ for cls in _annotated_classes()}

        assert {"Curriculum", "UserOwnedEntity", "EventTemplate", "Ku", "Task"} <= names

    def test_no_two_classes_share_a_name(self) -> None:
        names = [cls.__name__ for cls in _annotated_classes()]

        assert len(names) == len(set(names))


@pytest.mark.parametrize(("cls", "name"), _ENUM_NAMED, ids=[_pair_id(p) for p in _ENUM_NAMED])
def test_an_enum_named_field_is_typed_as_its_registered_enum(cls: type, name: str) -> None:
    typed_as = _enum_of(_hints(cls)[name])
    registered = ENUM_FIELD_TYPES[name]

    assert typed_as is registered, (
        f"{cls.__name__}.{name} is not typed as {registered.__name__}, the enum "
        f"ENUM_FIELD_TYPES registers for '{name}'"
    )
