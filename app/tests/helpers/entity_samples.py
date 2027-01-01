"""One entity of each type, built from what its class declares.

``required_fields`` is the least a model takes. ``record_field_values`` fills every
field whose declared type holds a dataclass — a milestone, an option, an offset —
with a value built from that dataclass's own annotations, so a test over
``ENTITY_TYPE_CLASS_MAP`` covers a new entity type, a new record type and a new
record field without being told about any of them. A declared type the sampler has
no value for raises: the sampler learns it, or the field goes unexercised.
"""

import dataclasses
import types
import typing
from datetime import UTC, date, datetime, time
from enum import Enum
from typing import Any

from core.models.entity import Entity
from core.models.enums.entity_enums import EntityType
from core.models.type_hints import UserUID
from core.models.user_owned_entity import UserOwnedEntity

OWNER = UserUID("user_0123456789abcdef")


def required_fields(
    entity_type: EntityType, model: type[Entity]
) -> dict[str, Any]:  # boundary: kwargs
    """The fields ``model`` cannot be built without."""
    owner = {"user_uid": OWNER} if issubclass(model, UserOwnedEntity) else {}
    return {"uid": f"{entity_type.value}.probe", "title": "Probe", **owner}


def fields_holding_records(model: type) -> dict[str, Any]:  # boundary: resolved annotations
    """Each field of ``model`` whose declared type holds a dataclass, with that type."""
    hints = typing.get_type_hints(model)
    return {
        field.name: hints[field.name]
        for field in dataclasses.fields(model)
        if _holds_a_record(hints[field.name])
    }


def record_field_values(model: type, *, sparse: bool = False) -> dict[str, Any]:  # boundary: kwargs
    """A value for each field of ``model`` that holds records.

    Every field of every record holds a value; with ``sparse``, a record is given
    only the fields it requires, so its dates are ``None`` and its collections empty.
    """
    return {
        name: _field_value(declared, sparse=sparse)
        for name, declared in fields_holding_records(model).items()
    }


def _holds_a_record(declared: Any) -> bool:  # boundary: an annotation
    if _is_record(declared):
        return True
    return any(_holds_a_record(arg) for arg in typing.get_args(declared))


def _is_record(declared: Any) -> bool:  # boundary: an annotation
    return isinstance(declared, type) and dataclasses.is_dataclass(declared)


def _field_value(declared: Any, *, sparse: bool) -> Any:  # boundary: an annotation in, a value out
    """The field's own collection or record, holding one record."""
    if typing.get_origin(declared) in (typing.Union, types.UnionType):
        holding = next(arm for arm in typing.get_args(declared) if _holds_a_record(arm))
        return _field_value(holding, sparse=sparse)
    if typing.get_origin(declared) is tuple:
        return (_record(typing.get_args(declared)[0], sparse=sparse),)
    return _record(declared, sparse=sparse)


def _record(cls: Any, *, sparse: bool) -> Any:  # boundary: a dataclass type in, an instance out
    hints = typing.get_type_hints(cls)
    return cls(
        **{
            field.name: _value(hints[field.name])
            for field in dataclasses.fields(cls)
            if not (sparse and _has_default(field))
        }
    )


def _has_default(field: dataclasses.Field[Any]) -> bool:  # boundary: a field of any type
    return (
        field.default is not dataclasses.MISSING or field.default_factory is not dataclasses.MISSING
    )


def _value(declared: Any) -> Any:  # boundary: an annotation in, a value of it out
    origin = typing.get_origin(declared)
    if origin in (typing.Union, types.UnionType):
        return _value(next(arm for arm in typing.get_args(declared) if arm is not type(None)))
    if origin is tuple:
        item = _value(typing.get_args(declared)[0])
        return (f"{item}.a", f"{item}.b") if isinstance(item, str) else (item,)
    if _is_record(declared):
        return _record(declared, sparse=False)
    if isinstance(declared, type) and issubclass(declared, Enum):
        return list(declared)[-1]
    for kind, value in _PLAIN_VALUES.items():
        if declared is kind:
            return value
    raise NotImplementedError(f"entity_samples has no value for a field declared {declared!r}")


_PLAIN_VALUES: dict[type, object] = {
    str: "probe",
    int: 3,
    float: 0.25,
    bool: True,
    datetime: datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC),
    date: date(2027, 1, 2),
    time: time(9, 30),
}
