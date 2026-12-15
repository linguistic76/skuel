"""
DTO Converters - Generic Data Transfer Object Conversion
========================================================

Reads a node's property map as a domain model, through the DTO tier.

Three-Tier Type System (CLAUDE.md):
    External (Pydantic) → Transfer (DTO) → Core (Domain Models)

A read that hands back the model already (the mapper's ``from_neo4j_node``)
needs no conversion. These functions take a property map only, so mypy
refuses a model or a DTO handed to them.

Used by services (directly, or through the ``ConversionHelpersMixin`` wrappers)
and tests. The protocols (``DTOProtocol``, ``DomainModelProtocol``) let MyPy
check that ``dto_class`` has ``from_dict`` and ``model_class`` has ``from_dto``.
"""

from __future__ import annotations

from collections.abc import Sequence

from core.models.protocols import DomainModelProtocol, DTOProtocol
from core.models.type_hints import Neo4jProperties


def to_domain_model[D: DTOProtocol, T: DomainModelProtocol](
    data: Neo4jProperties, dto_class: type[D], model_class: type[T]
) -> T:
    """
    Read a node's property map as a domain model. The map is not modified.

    The map is read through ``dto_class.from_dict``, then ``model_class.from_dto``.

    Args:
        data: A node's property map: a dict of the DTO's fields
        dto_class: DTO class (e.g., TaskDTO, GoalDTO)
        model_class: Domain model class (e.g., Task, Goal)

    Returns:
        Domain model instance

    Raises:
        TypeError: ``data`` is not a dict.

    Example:
        goal = to_domain_model(properties, GoalDTO, Goal)
    """
    if isinstance(data, dict):
        return model_class.from_dto(dto_class.from_dict(data))
    raise TypeError(
        f"to_domain_model reads a dict of a node's properties, not {type(data).__name__}"
    )


def to_domain_models[D: DTOProtocol, T: DomainModelProtocol](
    data_list: Sequence[Neo4jProperties], dto_class: type[D], model_class: type[T]
) -> list[T]:
    """
    Read a list of property maps as domain models, each through ``to_domain_model``.

    Args:
        data_list: Property maps, each a dict of the DTO's fields; not modified
        dto_class: DTO class
        model_class: Domain model class

    Returns:
        List of domain model instances, in the order given

    Example:
        goals = to_domain_models(rows, GoalDTO, Goal)
    """
    return [to_domain_model(data, dto_class, model_class) for data in data_list]
