"""
Domain Configuration Dataclass
==============================

Centralized configuration for BaseService behavior.

A service sets one, as the class attribute ``_config``. An Activity Domain builds its
config once, in its own module, and the facade and every sub-service hold that object:

```python
# core/services/tasks/tasks_domain_config.py
TASKS_DOMAIN_CONFIG = create_activity_domain_config(
    dto_class=TaskDTO,
    model_class=Task,
    date_field="due_date",
    completed_statuses=(
        EntityStatus.COMPLETED.value,
        EntityStatus.CANCELLED.value,
    ),
)


class TasksSearchService(BaseService):
    _config = TASKS_DOMAIN_CONFIG
```

**Benefits:**
- ✅ Single source of truth for domain behavior (One Path Forward)
- ✅ Type-safe with IDE completion
- ✅ Easy to compare configurations across domains
- ✅ Centralized validation in DomainConfig.__post_init__
- ✅ Factory functions for Activity and Curriculum domains

See Also:
    - /core/services/base_service.py - Reads it (``_get_config_cls``, field by field)
    - /core/models/relationship_registry.py - THE single source of truth for relationships
    - /docs/migrations/BASESERVICE_IMPROVEMENTS_2026-01-29.md - Migration guide
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.models.enums import SearchVisibility
from core.models.protocols.domain_model_protocol import (
    DomainModelProtocol,
    DTOProtocol,
)
from core.models.relationship_names import RelationshipName
from core.models.relationship_registry import (
    LABEL_CONFIGS,
    generate_prerequisite_relationships,
)


@dataclass(frozen=True)
class DomainConfig:
    """
    Configuration for BaseService behavior.

    A service's class-level configuration in one immutable value.

    Internal Consistency (enforced via __post_init__):
        - prerequisite_relationships should be a tuple
        - search_fields should not be empty

    Required Fields:
        dto_class: The DTO class for this domain (e.g., TaskDTO)
        model_class: The domain model class (e.g., Task)

    Optional Fields (with sensible defaults):
        config_lookup_label: The domain's name and LABEL_CONFIGS registry key (e.g.,
            "Task", "PathStep"). Defaults to ``model_class.__name__``. What a domain's
            Cypher matches is not configured here: it is the label its backend is built
            with.
        date_field: Field for date range queries (default: "created_at")
        completed_statuses: Status values indicating completion
        search_fields: Fields for text search (default: ["title", "description"])
        search_order_by: Default sort field (default: "created_at")
        category_field: Field for category filtering (default: "category")
        graph_enrichment_patterns: The one-hop neighbours each faceted-search result
            carries as ``_graph_context`` — ``(relationship, target_label, context_name[,
            direction])``. Set by the services whose results carry them (Exercise,
            RevisedExercise); the factories set none.
        user_ownership_relationship: Relationship type for ownership (None for shared)
        ownership_property: Node property the OWNER_ONLY clause filters on
            (default "user_uid"; Group declares "owner_uid")
        read_visibility: Audience of the by-UID read ``get_visible_to_user``
            (default: the search declaration; UserEntry declares OWNER_OR_AUDIENCE)
        prerequisite_relationships: RelationshipName enums for prerequisite traversal

    Example:
        ```python
        from core.services.domain_config import DomainConfig
        from core.models.task.task import Task
        from core.models.task.task_dto import TaskDTO
        from core.models.relationship_registry import (
            generate_prerequisite_relationships,
        )

        TASKS_CONFIG = DomainConfig(
            dto_class=TaskDTO,
            model_class=Task,
            date_field="due_date",
            completed_statuses=("completed",),
            prerequisite_relationships=tuple(
                generate_prerequisite_relationships("Task")
            ),
        )
        ```
    """

    # Required: DTO and Model classes
    dto_class: type[DTOProtocol]
    model_class: type[DomainModelProtocol]

    # Domain identity
    config_lookup_label: str | None = None  # LABEL_CONFIGS registry key (e.g., "Task", "PathStep")

    # Date Range Queries
    date_field: str = "created_at"
    completed_statuses: tuple[str, ...] = ()

    # Text Search
    search_fields: tuple[str, ...] = ("title", "description")
    search_order_by: str = "created_at"
    category_field: str = "category"

    # Graph-Aware Search: the neighbours graph_aware_faceted_search attaches to each
    # result. A pattern without a direction is outgoing.
    graph_enrichment_patterns: tuple[tuple[str, str, str] | tuple[str, str, str, str], ...] = ()
    user_ownership_relationship: RelationshipName | None = (
        RelationshipName.OWNS
    )  # None for shared content (KU)

    # Search-result visibility (THE scoping declaration for every search
    # strategy — text, tags, graph traversal, faceted). None derives from
    # user_ownership_relationship via get_search_visibility(); set explicitly
    # only when the derivation is wrong.
    search_visibility: SearchVisibility | None = None

    # By-UID read visibility (the audience of ``get_visible_to_user``, ADR-085
    # §2 / ADR-088 §5). None means "the search declaration" — a direct read
    # and a search then agree by construction. Declared only where the two
    # differ deliberately: UserEntry opens for its audience (OWNER_OR_AUDIENCE)
    # while its search stays owner-only, because a search row carries the
    # teacher's verdict and the processed body (R6).
    read_visibility: SearchVisibility | None = None

    # The node property the OWNER_ONLY / OWNER_OR_AUDIENCE owner arm filters on
    # (``n.{ownership_property} = $user_uid`` — ADR-086 / ownership bundle).
    # Nearly every user-owned domain denormalizes ownership as ``user_uid``;
    # Group is the one domain that stores it as ``owner_uid``. Declared here so
    # the clause renders the property the domain actually writes — a wrong
    # declaration is a predicate that is null for every row (search silently
    # returns nothing). Validated as a Python identifier at construction;
    # ``build_search_visibility_clause`` re-validates before interpolation.
    ownership_property: str = "user_uid"

    # Temporal queries (get_upcoming / get_overdue / get_active)
    temporal_exclude_statuses: tuple[str, ...] = (
        "completed",
        "failed",
        "cancelled",
        "archived",
    )
    temporal_secondary_sort: str | None = None

    # Prerequisites & Curriculum
    prerequisite_relationships: tuple[RelationshipName, ...] = ()

    def __post_init__(self) -> None:
        """
        Validate internal consistency of configuration.

        Makes DomainConfig a truth enforcer, not just a container.
        Catches logical contradictions at configuration time.
        """
        # Validate: search_fields should not be empty
        if not self.search_fields or len(self.search_fields) == 0:
            raise ValueError(
                f"DomainConfig for {self._domain_name()}: search_fields cannot be empty. "
                f"Provide at least one field for text search."
            )

        # Validate: ownership_property is interpolated into Cypher (as an
        # identifier, never a value) by build_search_visibility_clause — a
        # non-identifier here can only be a typo or an injection attempt.
        if not self.ownership_property.isidentifier():
            raise ValueError(
                f"DomainConfig for {self._domain_name()}: ownership_property "
                f"{self.ownership_property!r} is not a valid identifier."
            )

        # Validate: OWNER_OR_AUDIENCE is a READ declaration. A search row carries
        # every search field (UserEntry: processed_content) plus status — the
        # teacher's verdict — which a recipient must never see (ADR-088 §5, R6).
        # Shared items are discovered on the Shared page, not by search.
        if self.search_visibility is SearchVisibility.OWNER_OR_AUDIENCE:
            raise ValueError(
                f"DomainConfig for {self._domain_name()}: OWNER_OR_AUDIENCE is a "
                "read_visibility, never a search_visibility (ADR-088 §5)."
            )

        # Validate: relationship fields should be tuples (enforce immutability)
        if self.prerequisite_relationships and not isinstance(
            self.prerequisite_relationships, tuple
        ):
            raise TypeError(
                f"DomainConfig for {self._domain_name()}: prerequisite_relationships must be a tuple, "
                f"got {type(self.prerequisite_relationships).__name__}"
            )

        if self.graph_enrichment_patterns and not isinstance(self.graph_enrichment_patterns, tuple):
            raise TypeError(
                f"DomainConfig for {self._domain_name()}: graph_enrichment_patterns must be a tuple, "
                f"got {type(self.graph_enrichment_patterns).__name__}"
            )

    def get_search_visibility(self) -> SearchVisibility:
        """
        Resolve who this domain's entities are visible to in search.

        Explicit ``search_visibility`` wins; otherwise derive from the
        ownership declaration: an ownership relationship means user-owned
        content (OWNER_ONLY), none means shared content (PUBLIC). The
        derivation keeps the two declarations from silently disagreeing —
        only a domain whose readers are more than its owner sets it
        explicitly (RevisedExercise: OWNER_OR_ADDRESSEE).
        """
        if self.search_visibility is not None:
            return self.search_visibility
        if self.user_ownership_relationship is not None:
            return SearchVisibility.OWNER_ONLY
        return SearchVisibility.PUBLIC

    def get_read_visibility(self) -> SearchVisibility:
        """
        Resolve who may open one of this domain's entities by UID.

        Explicit ``read_visibility`` wins; otherwise the search declaration
        (``get_search_visibility``), so a direct read and a search agree by
        construction unless a domain declares that they differ (ADR-088 §5).
        """
        if self.read_visibility is not None:
            return self.read_visibility
        return self.get_search_visibility()

    def _domain_name(self) -> str:
        """The domain a refusal names: ``config_lookup_label``, else the model class's name.

        The same name ``BaseService.config_lookup_label`` answers for a configured service.
        """
        return self.config_lookup_label or self.model_class.__name__

    def get_entity_type_value(self) -> str:
        """
        Resolve THE EntityType value this domain configures, from model_class.

        THE canonical vocabulary for search-result ``_domain`` stamping: every
        SearchRouter producer path stamps ``EntityType.value`` so consumers see
        one spelling — not the lowered-label / Services-attr / domain-name
        variants that #536 had to normalize at the render boundary.

        Derived from ``model_class`` via ENTITY_TYPE_CLASS_MAP (the canonical
        EntityType→class map) — never string-munged from a label, and never
        conflated with ``config_lookup_label`` — that lookup label has two jobs
        already; do not add a third.

        Returns:
            The EntityType value (e.g., "task", "path_step", "ku").

        Raises:
            ValueError: If ``model_class`` has no EntityType in the map.
        """
        from core.models.entity_types import ENTITY_TYPE_CLASS_MAP

        for entity_type, model_cls in ENTITY_TYPE_CLASS_MAP.items():
            if model_cls is self.model_class:
                return entity_type.value
        raise ValueError(
            f"DomainConfig model_class {self.model_class.__name__!r} has no "
            f"EntityType in ENTITY_TYPE_CLASS_MAP — cannot stamp search _domain."
        )


# ============================================================================
# PRE-DEFINED CONFIGURATIONS
# ============================================================================
# These can be imported by services instead of defining inline.
# Import relationship registries when defining these.


def create_activity_domain_config(
    dto_class: type[Any],
    model_class: type[Any],
    date_field: str = "created_at",
    completed_statuses: tuple[str, ...] = (),
    category_field: str = "category",
    search_fields: tuple[str, ...] | None = None,
    search_order_by: str | None = None,
    config_lookup_label: str | None = None,
    temporal_secondary_sort: str | None = None,
) -> DomainConfig:
    """
    Factory for creating Activity Domain configurations.

    Prerequisite relationships come from the relationship registry.

    **FAIL-FAST (2026-01-31):** Validates entity exists in all registries at configuration time.

    Args:
        dto_class: The DTO class
        model_class: The domain model class
        date_field: Field for date queries
        completed_statuses: Status values indicating completion
        category_field: Field for category filtering
        search_fields: Fields for text search (default: ["title", "description"])
        search_order_by: Default sort field (default: "created_at")
        config_lookup_label: LABEL_CONFIGS registry key. Defaults to ``model_class.__name__``
            (e.g., ``"Task"``).
        temporal_secondary_sort: Secondary sort field for get_upcoming/get_overdue
            (e.g., "start_time" for Events)

    Returns:
        Configured DomainConfig for the activity domain

    Raises:
        ValueError: If entity not found in required registries
    """
    config_lookup_label = config_lookup_label or model_class.__name__

    # FAIL-FAST: Validate lookup key exists in unified registry
    if config_lookup_label not in LABEL_CONFIGS:
        raise ValueError(
            f"Entity '{config_lookup_label}' not found in LABEL_CONFIGS. "
            f"Add to /core/models/relationship_registry.py before creating DomainConfig."
        )

    return DomainConfig(
        dto_class=dto_class,
        model_class=model_class,
        config_lookup_label=config_lookup_label,
        date_field=date_field,
        completed_statuses=completed_statuses,
        category_field=category_field,
        search_fields=search_fields or ("title", "description"),
        search_order_by=search_order_by or "created_at",
        prerequisite_relationships=tuple(generate_prerequisite_relationships(config_lookup_label)),
        user_ownership_relationship=RelationshipName.OWNS,
        temporal_secondary_sort=temporal_secondary_sort,
    )


def create_curriculum_domain_config(
    dto_class: type[Any],
    model_class: type[Any],
    search_fields: tuple[str, ...] | None = None,
    search_order_by: str = "updated_at",
    category_field: str = "domain",
    user_ownership_relationship: RelationshipName | None = None,
    prerequisite_relationships: tuple[RelationshipName, ...] | None = None,
    config_lookup_label: str | None = None,
) -> DomainConfig:
    """
    Factory for creating Curriculum Domain configurations.

    Its callers are the Ku, PathStep and LearningPath core and search services. Curriculum
    is shared content: ``user_ownership_relationship`` stays ``None`` unless passed, so the
    derived search visibility is ``PUBLIC``.

    **FAIL-FAST:** refuses a ``config_lookup_label`` that is not a ``LABEL_CONFIGS`` key.

    Args:
        dto_class: The DTO class
        model_class: The domain model class
        search_fields: Fields for text search (default: ["title", "description"])
        search_order_by: Default sort field (default: "updated_at" for curriculum)
        category_field: Field for category filtering (default: "domain")
        user_ownership_relationship: Ownership relationship type (default: None for shared)
        prerequisite_relationships: Override relationship types for prerequisites (default: from registry)
        config_lookup_label: LABEL_CONFIGS registry key. Defaults to ``model_class.__name__``
            (e.g., ``"PathStep"``, ``"LearningPath"``, ``"Ku"``).

    Returns:
        Configured DomainConfig for the curriculum domain

    Raises:
        ValueError: If ``config_lookup_label`` is not a ``LABEL_CONFIGS`` key
    """
    config_lookup_label = config_lookup_label or model_class.__name__

    # FAIL-FAST: Validate lookup key exists in unified registry
    if config_lookup_label not in LABEL_CONFIGS:
        raise ValueError(
            f"Entity '{config_lookup_label}' not found in LABEL_CONFIGS. "
            f"Add to /core/models/relationship_registry.py before creating DomainConfig."
        )

    # Use provided relationships or fall back to unified registry
    final_prerequisite_relationships = (
        prerequisite_relationships
        if prerequisite_relationships is not None
        else tuple(generate_prerequisite_relationships(config_lookup_label))
    )

    return DomainConfig(
        dto_class=dto_class,
        model_class=model_class,
        config_lookup_label=config_lookup_label,
        search_fields=search_fields or ("title", "description"),
        search_order_by=search_order_by,
        category_field=category_field,
        prerequisite_relationships=final_prerequisite_relationships,
        user_ownership_relationship=user_ownership_relationship,
    )
