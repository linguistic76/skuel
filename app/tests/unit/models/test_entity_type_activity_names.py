"""An Activity Domain's names come from its ``EntityType``.

``plural_slug()`` ("tasks") and ``get_plural_display_name()`` ("Tasks") sit beside
``get_display_name()`` ("Task"), and ``activity_types()`` lists the six in
declaration order. The route configs, the UI config and the filter bars read
their names from these methods; the tests below hold each reader to them.
"""

from __future__ import annotations

from typing import get_args

import pytest

from core.models.enums.entity_enums import ActivitySlug, Domain, EntityType
from core.models.enums.neo_labels import NeoLabel

_SIX = (
    EntityType.TASK,
    EntityType.GOAL,
    EntityType.HABIT,
    EntityType.EVENT,
    EntityType.CHOICE,
    EntityType.PRINCIPLE,
)
_OTHERS = [entity_type for entity_type in EntityType if entity_type not in _SIX]


def test_activity_types_are_the_six_in_declaration_order() -> None:
    assert EntityType.activity_types() == _SIX
    assert all(entity_type.is_activity() for entity_type in _SIX)
    assert not any(entity_type.is_activity() for entity_type in _OTHERS)


@pytest.mark.parametrize(
    ("entity_type", "slug", "title"),
    [
        (EntityType.TASK, "tasks", "Tasks"),
        (EntityType.GOAL, "goals", "Goals"),
        (EntityType.HABIT, "habits", "Habits"),
        (EntityType.EVENT, "events", "Events"),
        (EntityType.CHOICE, "choices", "Choices"),
        (EntityType.PRINCIPLE, "principles", "Principles"),
    ],
)
def test_each_activity_names_its_plural(entity_type: EntityType, slug: str, title: str) -> None:
    assert entity_type.plural_slug() == slug
    assert entity_type.get_plural_display_name() == title
    # The singular title and the plural title name the same thing.
    assert title == f"{entity_type.get_display_name()}s"


@pytest.mark.parametrize("entity_type", _OTHERS)
def test_no_other_type_has_a_plural(entity_type: EntityType) -> None:
    """Another type's route segment, service field and wire name are not one word,
    so it has no slug to answer."""
    with pytest.raises(ValueError, match="not an Activity Domain"):
        entity_type.plural_slug()
    with pytest.raises(ValueError, match="not an Activity Domain"):
        entity_type.get_plural_display_name()


def test_the_slug_type_names_exactly_the_six_slugs() -> None:
    assert get_args(ActivitySlug.__value__) == tuple(t.plural_slug() for t in _SIX)


@pytest.mark.parametrize("entity_type", _SIX)
def test_the_slug_is_the_kind_domains_value(entity_type: EntityType) -> None:
    """The search router reads a ``Domain`` value as a ``Services`` field and a
    route segment: for an Activity Domain the three are one word."""
    assert entity_type.kind_domain() == Domain(entity_type.plural_slug())


# ---------------------------------------------------------------------------
# The readers
# ---------------------------------------------------------------------------


def _route_configs() -> list[tuple[EntityType, object]]:
    from adapters.inbound.choices_routes import CHOICES_CONFIG
    from adapters.inbound.events_routes import EVENTS_CONFIG
    from adapters.inbound.goals_routes import GOALS_CONFIG
    from adapters.inbound.habits_routes import HABITS_CONFIG
    from adapters.inbound.principles_routes import PRINCIPLES_CONFIG
    from adapters.inbound.tasks_routes import TASKS_CONFIG

    return [
        (EntityType.TASK, TASKS_CONFIG),
        (EntityType.GOAL, GOALS_CONFIG),
        (EntityType.HABIT, HABITS_CONFIG),
        (EntityType.EVENT, EVENTS_CONFIG),
        (EntityType.CHOICE, CHOICES_CONFIG),
        (EntityType.PRINCIPLE, PRINCIPLES_CONFIG),
    ]


def test_each_route_config_registers_its_slug() -> None:
    from adapters.inbound.route_factories.domain_route_factory import DomainRouteConfig

    for entity_type, config in _route_configs():
        assert isinstance(config, DomainRouteConfig)
        assert config.domain_name == entity_type.plural_slug()
        assert config.primary_service_attr == entity_type.plural_slug()
        # The request door mints the uid; the entity path's prefix is never set.
        assert config.crud is not None
        assert config.crud.uid_prefix is None


def test_each_filter_bar_targets_its_domains_routes() -> None:
    """The UI factory derives the list-fragment route and the list's id from the
    entity type; the filter bar it renders names the same two."""
    from ui.activities.filter_bar import FILTER_CONFIGS

    assert tuple(FILTER_CONFIGS) == _SIX
    for entity_type, bar in FILTER_CONFIGS.items():
        assert bar.fragment_url == f"/{entity_type.plural_slug()}/list-fragment"
        assert bar.list_target_id == f"{entity_type.value}-list"


@pytest.mark.parametrize("entity_type", _SIX)
def test_a_label_reads_back_as_its_domain(entity_type: EntityType) -> None:
    from core.services.relationships.path_aware_factory import get_domain_from_label

    label = NeoLabel.from_entity_type(entity_type).value
    assert get_domain_from_label(label) == entity_type.kind_domain()
