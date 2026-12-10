"""
Declared Types — one reader of plain data
=========================================

``read_as(value, declared)`` reads plain data — what ``asdict`` and a JSON
decode produce — as the type a dataclass field declares: a mapping as a
dataclass, an ISO string as a ``date``, ``datetime`` or ``time``, a value as
its enum member, a list as a declared tuple, each applied to what it holds. A
value that already is the declared type is returned as the same object, and
the input is never modified.

It reads plain data only. A node's stored forms (a nested value held as JSON
text, the driver's temporal types) are read by the persistence mapper, which
shares ``field_types`` — the one resolution of a dataclass's annotations.

A value the declared type cannot read raises ``ValueError``: no caller is
handed a model holding a value of another type.
"""

import dataclasses
import types
from collections.abc import Mapping
from datetime import date, datetime, time
from enum import Enum
from typing import Any, Final, Union, get_args, get_origin, get_type_hints

from core.utils.type_converters import read_enum_value

_ABSENT: Final = object()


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
_record_fields_by_class: dict[type, Mapping[str, Any]] = {}  # boundary: resolved annotations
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


def record_fields(cls: type) -> Mapping[str, Any]:  # boundary: resolved annotations
    """The fields of dataclass ``cls`` that hold records, each with its declared type.

    A field holds records when it declares a dataclass, an optional dataclass, or
    a tuple of dataclasses.
    """
    found = _record_fields_by_class.get(cls)
    if found is None:
        declared = field_types(cls)
        found = _record_fields_by_class[cls] = {
            field.name: declared[field.name]
            for field in _fields(cls)
            if _holds_records(declared[field.name])
        }
    return found


def _fields(cls: type) -> tuple[dataclasses.Field[Any], ...]:  # boundary: fields of any type
    if not dataclasses.is_dataclass(cls):
        raise TypeError(f"{cls.__name__} is not a dataclass")
    return dataclasses.fields(cls)


def _holds_records(declared: Any) -> bool:  # boundary: an annotation
    target, _ = without_none(declared)
    if _is_record_type(target):
        return True
    return get_origin(target) is tuple and any(_is_record_type(arg) for arg in get_args(target))


def _is_record_type(target: Any) -> bool:  # boundary: an annotation
    return isinstance(target, type) and dataclasses.is_dataclass(target)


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


def read_as(value: object, declared: Any) -> Any:  # boundary: an annotation in, its value out
    """``value`` read as the type ``declared`` names.

    - ``None`` is read where ``declared`` allows it.
    - A mapping is read as a dataclass: each field from its key, by the field's
      own declared type. A key that names no field is not read. An absent key
      takes the field's default, and so does a ``None`` the field cannot hold;
      a field with no default requires a value.
    - A list or tuple is read as a declared tuple or list, item by item.
    - A string is read as an enum member (``read_enum_value``) or as an ISO
      ``date``, ``datetime`` or ``time``. A date field takes the day of a
      datetime, given as text or as a value.
    - A value that already is the declared type is returned as the same object.
    - A type that is none of these (``str``, ``int``, ``dict``, a union of
      several types) reads its value as it is.

    Raises:
        ValueError: ``value`` cannot be read as ``declared``; the message names
            the record field or the item that could not be read.
    """
    target, optional = without_none(declared)
    if value is None and optional:
        return None

    origin = get_origin(target)
    if origin is tuple:
        return tuple(_read_items(value, get_args(target), "tuple"))
    if origin is list:
        return _read_items(value, (*get_args(target), ...), "list")
    if not isinstance(target, type):
        return value
    if dataclasses.is_dataclass(target):
        if isinstance(value, target):
            return value
        if isinstance(value, Mapping):
            return _read_record(value, target)
    elif issubclass(target, Enum):
        if isinstance(value, target):
            return value
        if isinstance(value, str):
            return read_enum_value(value, target, may_be_absent=optional)
        if value is not None:
            return target(value)
    elif issubclass(target, datetime):
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            return datetime.fromisoformat(value)
    elif issubclass(target, date):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            return date.fromisoformat(value[:10])
    elif issubclass(target, time):
        if isinstance(value, time):
            return value
        if isinstance(value, str):
            return time.fromisoformat(value)
    else:
        return value
    raise ValueError(_is_not_a(value, target.__name__))


def _is_not_a(value: object, expected: str) -> str:
    return f"{type(value).__name__} is not a {expected}"


def _read_items(
    value: object,
    item_types: tuple[Any, ...],  # boundary: a tuple's type arguments
    kind: str,
) -> list[Any]:  # boundary: one value per item, each its own type
    """The items of a list or tuple, each read as its declared type."""
    if not isinstance(value, list | tuple):
        raise ValueError(_is_not_a(value, kind))
    if not item_types:
        return list(value)
    if len(item_types) == 2 and item_types[1] is ...:
        item_types = (item_types[0],) * len(value)
    elif len(item_types) != len(value):
        raise ValueError(f"{len(value)} items are not the {len(item_types)} the {kind} declares")
    items = []
    for index, (item, item_type) in enumerate(zip(value, item_types, strict=True)):
        try:
            items.append(read_as(item, item_type))
        except ValueError as error:
            raise ValueError(f"item {index}: {error}") from error
    return items


def _allows_none(declared: Any) -> bool:  # boundary: an annotation
    target, optional = without_none(declared)
    return optional or target is Any or target is object


def _read_record[R](data: Mapping[str, object], cls: type[R]) -> R:
    """A mapping read as dataclass ``cls``, each field by its declared type."""
    declared = field_types(cls)
    kwargs: dict[str, Any] = {}  # boundary: one value per field, each its own type
    for field in _fields(cls):
        if not field.init:
            continue
        value = data.get(field.name, _ABSENT)
        has_default = (
            field.default is not dataclasses.MISSING
            or field.default_factory is not dataclasses.MISSING
        )
        if value is _ABSENT or (value is None and not _allows_none(declared[field.name])):
            if has_default:
                continue
            found = "absent" if value is _ABSENT else "None"
            raise ValueError(
                f"{cls.__name__}.{field.name}: {found}, and the field requires a value"
            )
        try:
            kwargs[field.name] = read_as(value, declared[field.name])
        except ValueError as error:
            raise ValueError(f"{cls.__name__}.{field.name}: {error}") from error
    return cls(**kwargs)
