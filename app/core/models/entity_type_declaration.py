"""
The Class-Header Declaration of a Leaf's EntityType
===================================================

A concrete leaf names its type once, on its class header, in both tiers:

    class Task(UserOwnedEntity, entity_type=EntityType.TASK): ...
    class TaskDTO(UserOwnedDTO, entity_type=EntityType.TASK): ...

``Entity`` and ``EntityDTO`` each pass every subclass through
``declare_leaf_entity_type`` from ``__init_subclass__``. It derives the leaf's
``entity_type`` dataclass field default, sets its ``ENTITY_TYPE`` and registers
the class under that type in the root's registry. A subclass that names no type
is an intermediate: it registers nothing and keeps what it inherits.

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

import annotationlib
import sys
from dataclasses import field
from typing import TYPE_CHECKING, Any

from core.models.enums.entity_enums import EntityType

if TYPE_CHECKING:
    from core.models.entity import Entity
    from core.models.entity_dto import EntityDTO


def declare_leaf_entity_type[C: (Entity, EntityDTO)](
    cls: type[C],
    entity_type: EntityType | None,
    registry: dict[EntityType, type[C]],
) -> None:
    """Hold a new subclass to the header declaration, and register it when it names a type.

    Called from the root's ``__init_subclass__``, before ``@dataclass`` reads the
    class. No subclass declares ``entity_type`` in its body, with or without the
    header keyword. One that passes ``entity_type=None`` is an intermediate and is
    left as it is.

    Args:
        cls: The subclass being created.
        entity_type: What its class header names, or ``None``.
        registry: The root's EntityType → leaf class registry.

    Raises:
        TypeError: the body declares ``entity_type``, the header names something
            that is no ``EntityType`` member, or the type belongs to another class.
    """
    own_annotations = annotationlib.get_annotations(cls, format=annotationlib.Format.STRING)
    if "entity_type" in cls.__dict__ or "entity_type" in own_annotations:
        raise TypeError(
            f"{cls.__name__} declares entity_type in its class body; "
            "declare entity_type=EntityType.<TYPE> on the class header only"
        )
    if entity_type is None:
        return
    if not isinstance(entity_type, EntityType):
        raise TypeError(
            f"{cls.__name__} entity_type must be an EntityType member, got {entity_type!r}"
        )
    existing = registry.get(entity_type)
    if existing is not None and existing is not cls:
        is_module_level = "<locals>" not in existing.__qualname__
        same_class_reload = (
            is_module_level
            and cls.__module__ == existing.__module__
            and cls.__qualname__ == existing.__qualname__
        )
        stale_failed_import = is_module_level and existing.__module__ not in sys.modules
        if not (same_class_reload or stale_failed_import):
            raise TypeError(
                f"EntityType.{entity_type.name} is already registered to {existing.__name__}; "
                f"cannot also register {cls.__name__}"
            )
    _annotate_entity_type(cls)
    # A plain class attribute here: @dataclass turns it into the field.
    cls.entity_type = field(default=entity_type, kw_only=True)
    cls.ENTITY_TYPE = entity_type
    registry[entity_type] = cls


def _annotate_entity_type[C: (Entity, EntityDTO)](cls: type[C]) -> None:
    """Annotate ``entity_type`` on a leaf, so ``@dataclass`` reads it as that class's field."""
    orig_annotate = annotationlib.get_annotate_from_class_namespace(cls.__dict__)
    if orig_annotate is not None:

        def _annotate(fmt: annotationlib.Format) -> dict[str, Any]:  # boundary: Python annotations
            ann = dict(annotationlib.call_annotate_function(orig_annotate, fmt, owner=cls))
            ann.setdefault(
                "entity_type",
                "EntityType" if fmt == annotationlib.Format.STRING else EntityType,
            )
            return ann

        cls.__annotate__ = _annotate
    else:
        existing_annotations = dict(annotationlib.get_annotations(cls))
        existing_annotations.setdefault("entity_type", EntityType)
        cls.__annotations__ = existing_annotations
