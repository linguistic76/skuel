"""
Hierarchy Read Mixin
====================

The typed parent/child/hierarchy reads shared by the 6 activity domain core
services (Tasks, Goals, Habits, Events, Choices, Principles): one trio
(``get_subentities`` / ``get_parent_entity`` / ``get_entity_hierarchy``) for all six.

These return the domain models the backend's hierarchy reads build
(``get_children`` / ``get_parent`` / ``get_hierarchy``) and are DISTINCT from
``RelationshipOperationsMixin.get_hierarchy``, which returns raw parent/child dicts
via ``hierarchy_query_raw``.

REQUIRES (Mixin Dependencies, provided at runtime via BaseService MRO):
    - backend: B (a HierarchicalBackendOperations — CRUD + the hierarchy reads)
    - _dto_class / _model_class: the DomainConfig's classes, copied at init
    - get: from CrudOperationsMixin

Scoped to hierarchy-capable services only: its backend bound is
``HierarchicalBackendOperations`` (not plain ``BackendOperations``, which lacks
the hierarchy reads), so it is mixed into the 6 activity core services directly
rather than into ``BaseService`` (whose backends are not all hierarchy-capable).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models.protocols import DomainModelProtocol, DTOProtocol
from core.models.type_hints import EntityUID
from core.ports import HierarchicalBackendOperations
from core.ports.query_types import EntityHierarchy
from core.utils.decorators import with_error_handling
from core.utils.result_simplified import Errors, Result


class HierarchyReadMixin[B: HierarchicalBackendOperations, T: DomainModelProtocol]:
    """Shared typed hierarchy reads for the activity domains."""

    # Attributes provided by the composing class / sibling mixins at runtime.
    backend: B
    _dto_class: type[DTOProtocol] | None
    _model_class: type[T] | None

    if TYPE_CHECKING:
        # Provided at runtime by CrudOperationsMixin (via BaseService MRO). The
        # signature must match that method exactly (an incompatible declaration
        # would be an MRO override error).
        async def get(self, uid: str) -> Result[T]: ...

    def _ensure_conversion_classes(self) -> Result[tuple[type[DTOProtocol], type[T]]]:
        """Return the configured ``(dto_class, model_class)``, narrowed non-None.

        Both are copied from the service's ``DomainConfig`` by ``BaseService.__init__``;
        a ``None`` here is a service with no DomainConfig, surfaced as a validation
        failure instead of an ``AttributeError`` deeper in the call.
        """
        dto_class = self._dto_class
        model_class = self._model_class
        if dto_class is None or model_class is None:
            return Result.fail(
                Errors.validation(
                    message="dto_class/model_class not configured for this domain",
                    field="configuration",
                )
            )
        return Result.ok((dto_class, model_class))

    @with_error_handling("get_subentities", error_type="database", uid_param="parent_uid")
    async def get_subentities(self, parent_uid: str, depth: int = 1) -> Result[list[T]]:
        """Get child entities of a parent at the given depth (typed domain models).

        Backend: ``HierarchyOperations.get_children``.
        """
        classes = self._ensure_conversion_classes()
        if classes.is_error:
            return Result.fail(classes)

        result = await self.backend.get_children(parent_uid, depth)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value)

    @with_error_handling("get_parent_entity", error_type="database", uid_param="child_uid")
    async def get_parent_entity(self, child_uid: str) -> Result[T | None]:
        """Get the immediate parent of a child entity, if any (typed domain model).

        Backend: ``HierarchyOperations.get_parent``.
        """
        classes = self._ensure_conversion_classes()
        if classes.is_error:
            return Result.fail(classes)

        result = await self.backend.get_parent(child_uid)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value)

    @with_error_handling("get_entity_hierarchy", error_type="database", uid_param="uid")
    async def get_entity_hierarchy(self, uid: str) -> Result[EntityHierarchy[T]]:
        """Full hierarchy context: ancestors, current, siblings, children, depth.

        Returns not-found when ``uid`` does not exist, and a validation error
        when ``uid`` is empty (via ``CrudOperationsMixin.get``).

        Backend: ``HierarchyOperations.get_hierarchy`` (typed models — not to be
        confused with ``RelationshipOperationsMixin.get_hierarchy``).
        """
        classes = self._ensure_conversion_classes()
        if classes.is_error:
            return Result.fail(classes)

        current_result = await self.get(uid)
        if current_result.is_error:
            return Result.fail(current_result)
        current = current_result.value

        hierarchy_result = await self.backend.get_hierarchy(EntityUID(uid))
        if hierarchy_result.is_error:
            return Result.fail(hierarchy_result)

        context = hierarchy_result.value
        return Result.ok(
            {
                "ancestors": context["ancestors"],
                "current": current,
                "siblings": context["siblings"],
                "children": context["children"],
                "depth": len(context["ancestors"]),
            }
        )
