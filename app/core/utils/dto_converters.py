"""
DTO Converters - Generic Data Transfer Object Conversion
========================================================

Reads backend data as domain models, through the DTO tier where the data is
not a model yet.

Three-Tier Type System (CLAUDE.md):
    External (Pydantic) → Transfer (DTO) → Core (Domain Models)

Used by services (through the ``ConversionHelpersMixin`` wrappers), adapters
and tests. The protocols (``DTOProtocol``, ``DomainModelProtocol``) let MyPy
check that ``dto_class`` has ``from_dict`` and ``model_class`` has ``from_dto``.
"""

from __future__ import annotations

from collections.abc import Sequence

from core.models.protocols import DomainModelProtocol, DTOProtocol


def to_domain_model[D: DTOProtocol, T: DomainModelProtocol](
    data: object, dto_class: type[D], model_class: type[T]
) -> T:
    """
    Read backend data as a domain model. The data is not modified.

    Three forms are read:
    1. A ``model_class`` instance: returned as it is, the same object.
    2. A ``dto_class`` instance: read through ``model_class.from_dto``.
    3. A dict: read through ``dto_class.from_dict``, then ``model_class.from_dto``.

    Args:
        data: A domain model, a DTO, or a dict of the DTO's fields
        dto_class: DTO class (e.g., TaskDTO, GoalDTO)
        model_class: Domain model class (e.g., Task, Goal)

    Returns:
        Domain model instance

    Raises:
        TypeError: ``data`` is none of the three forms.

    Example:
        goal = to_domain_model(result.value, GoalDTO, Goal)
    """
    if isinstance(data, model_class):
        return data
    if isinstance(data, dto_class):
        return model_class.from_dto(data)
    if isinstance(data, dict):
        return model_class.from_dto(dto_class.from_dict(data))
    raise TypeError(
        f"to_domain_model reads a {model_class.__name__}, a {dto_class.__name__} or a dict, "
        f"not {type(data).__name__}"
    )


def to_domain_models[D: DTOProtocol, T: DomainModelProtocol](
    data_list: Sequence[object], dto_class: type[D], model_class: type[T]
) -> list[T]:
    """
    Read a list of backend data as domain models, each through ``to_domain_model``.

    Args:
        data_list: Domain models, DTOs, or dicts of the DTO's fields; not modified
        dto_class: DTO class
        model_class: Domain model class

    Returns:
        List of domain model instances, in the order given

    Example:
        goals = to_domain_models(result.value, GoalDTO, Goal)
    """
    return [to_domain_model(data, dto_class, model_class) for data in data_list]
