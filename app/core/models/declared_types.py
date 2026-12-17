"""
Declared Types — one resolution of a dataclass's annotations
============================================================

``field_types(cls)`` resolves a dataclass's annotations once per class, and
refuses a class whose annotations name something that does not resolve at
runtime. The persistence mapper reads every node through it, with
``without_none`` taking ``| None`` off a declared type.

``plain_data_fields`` and ``copy_plain_data`` let ``Entity.__post_init__`` own
the plain nested data a model is built with, so a caller's later edit cannot
reach the model.
"""

import dataclasses
import types
from collections.abc import Mapping
from typing import Any, Union, get_args, get_origin, get_type_hints


class UnresolvedAnnotationError(Exception):
    """A dataclass whose annotations name something its module does not hold at runtime.

    Raised by ``field_types``. A reader that cannot resolve a class's annotations
    cannot know what its fields hold, so the class is refused rather than read
    untyped. Not a ``TypeError``: the readers answer a data-conversion error as an
    unreadable value, and this is a defect in the class, not in the data.
    """

    def __init__(self, cls: type, name: str | None) -> None:
        self.cls = cls
        self.name = name
        super().__init__(
            f"{cls.__module__}.{cls.__qualname__}: an annotation names {name!r}, which does "
            "not resolve at runtime (a TYPE_CHECKING-only import cannot be read as a type)"
        )


_field_types_by_class: dict[type, Mapping[str, Any]] = {}  # boundary: resolved annotations
_plain_data_fields_by_class: dict[type, tuple[str, ...]] = {}


def field_types(cls: type) -> Mapping[str, Any]:  # boundary: resolved annotations
    """Each annotated name of dataclass ``cls`` and the type it resolves to.

    Kept per class: resolving costs more than the reads it drives.

    Raises:
        UnresolvedAnnotationError: an annotation names something that does not
            resolve at runtime; the error names the class and the name.
    """
    resolved = _field_types_by_class.get(cls)
    if resolved is None:
        try:
            resolved = get_type_hints(cls)
        except (NameError, AttributeError) as error:
            raise UnresolvedAnnotationError(cls, error.name) from error
        _field_types_by_class[cls] = resolved
    return resolved


def without_none(declared: Any) -> tuple[Any, bool]:  # boundary: an annotation in and out
    """``declared`` with ``| None`` taken off, and whether ``None`` was allowed.

    A union of several other types is returned whole: no one type reads it.
    """
    if get_origin(declared) in (Union, types.UnionType):
        arms = get_args(declared)
        others = [arm for arm in arms if arm is not type(None)]
        optional = len(others) < len(arms)
        return (others[0] if len(others) == 1 else declared), optional
    return declared, False


def _fields(cls: type) -> tuple[dataclasses.Field[Any], ...]:  # boundary: fields of any type
    if not dataclasses.is_dataclass(cls):
        raise TypeError(f"{cls.__name__} is not a dataclass")
    return dataclasses.fields(cls)


def plain_data_fields(cls: type) -> tuple[str, ...]:
    """The fields of dataclass ``cls`` whose declared type can hold plain mutable data.

    A field qualifies when its resolved annotation is or contains ``dict``,
    ``list``, ``set``, ``Mapping``, ``Any`` or ``object`` (directly, optionally,
    or inside a ``tuple``).
    """
    found = _plain_data_fields_by_class.get(cls)
    if found is None:
        declared = field_types(cls)
        found = _plain_data_fields_by_class[cls] = tuple(
            field.name for field in _fields(cls) if _holds_plain_mutable_data(declared[field.name])
        )
    return found


def _holds_plain_mutable_data(declared: Any) -> bool:  # boundary: an annotation
    if declared is Any or declared is object:
        return True
    origin = get_origin(declared)
    if origin in (Union, types.UnionType):
        return any(_holds_plain_mutable_data(arm) for arm in get_args(declared))
    if declared in (dict, list, set) or origin in (dict, list, set):
        return True
    if isinstance(declared, type) and issubclass(declared, Mapping):
        return True
    if isinstance(origin, type) and issubclass(origin, Mapping):
        return True
    if origin is tuple:
        args = get_args(declared)
        return not args or any(_holds_plain_mutable_data(arg) for arg in args if arg is not ...)
    return False


def copy_plain_data(value: Any) -> Any:  # boundary: plain nested data of any shape
    """An owned copy of plain nested data: mappings, lists, sets and tuples.

    Mappings (including ``MappingProxyType`` and ``UserDict``) become plain
    dicts, and nested mappings, lists, sets and tuples are copied recursively
    so the caller and the copy share no mutable container. Tuple subclasses
    (such as named tuples) keep their type and are rebuilt only when a child
    changes. Dataclass instances whose own fields hold plain mutable data are
    rebuilt with owned copies of those fields; dates, enums and other dataclass
    instances pass through as the same objects.
    """
    if isinstance(value, Mapping):
        return {key: copy_plain_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [copy_plain_data(item) for item in value]
    if isinstance(value, set):
        return {copy_plain_data(item) for item in value}
    if type(value) is tuple:
        return tuple(copy_plain_data(item) for item in value)
    if isinstance(value, tuple):
        copied_items = [copy_plain_data(item) for item in value]
        if all(copied is orig for copied, orig in zip(copied_items, value, strict=True)):
            return value
        make = getattr(type(value), "_make", None)
        if callable(make):
            return make(copied_items)
        return type(value)(copied_items)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        mutable = plain_data_fields(type(value))
        if not mutable:
            return value
        return dataclasses.replace(
            value, **{name: copy_plain_data(getattr(value, name)) for name in mutable}
        )
    return value
