"""What the mapper reads for every entity type, from a node holding the least it can.

``from_neo4j_node`` is the one reader of a stored entity. For every type in
``ENTITY_TYPE_CLASS_MAP``:

- an absent or null ``status`` reads as the type's default (``EntityType.default_status``);
- an absent or null ``visibility`` reads as the class's default: PRIVATE for a type a
  user owns, PUBLIC for every other;
- a user-owned type refuses a node with no owner, absent or null, and every other type
  reads one without;
- a curriculum type reads ``publication_state`` as its member, and an absent or null one
  as ``published``.

And a sequence field reads the forms a node holds it in: a native list, a JSON list, a
lone JSON object as one item, ``""`` and null as none; text that is not JSON, and an
item that is not the declared record, are refused.
"""

from __future__ import annotations

from typing import Any

import pytest

from adapters.persistence.neo4j.neo4j_mapper import UnreadableStoredValueError, from_neo4j_node
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.curriculum_enums import PublicationState
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.goal.goal import Goal
from core.models.goal.milestone import Milestone
from core.models.task.task import Task
from core.models.user_owned_entity import UserOwnedEntity

_OWNER = "user_0123456789abcdef"
_TYPES = sorted(ENTITY_TYPE_CLASS_MAP, key=str)
_OWNED = [t for t in _TYPES if issubclass(ENTITY_TYPE_CLASS_MAP[t], UserOwnedEntity)]
_NOT_OWNED = [t for t in _TYPES if t not in _OWNED]
_PUBLISHABLE = [
    t for t in _TYPES if "publication_state" in ENTITY_TYPE_CLASS_MAP[t].__dataclass_fields__
]


def _least(entity_type: EntityType, **properties: Any) -> dict[str, Any]:  # boundary: node
    """The fewest properties a node of ``entity_type`` reads from, with ``properties`` over them."""
    owner = {"user_uid": _OWNER} if entity_type in _OWNED else {}
    return {
        "uid": f"{entity_type.value}.probe",
        "title": "Probe",
        "entity_type": entity_type.value,
        **owner,
        **properties,
    }


def _read(node: dict[str, Any], entity_type: EntityType) -> Entity:  # boundary: node
    return from_neo4j_node(node, ENTITY_TYPE_CLASS_MAP[entity_type])


def test_the_groups_are_the_ones_the_rules_name() -> None:
    assert len(_TYPES) == len(EntityType)
    assert len(_OWNED) == 13
    assert set(_PUBLISHABLE) == {
        EntityType.KU,
        EntityType.PATH_STEP,
        EntityType.LEARNING_PATH,
        EntityType.EXERCISE,
    }


# ============================================================================
# Status
# ============================================================================


@pytest.mark.parametrize("entity_type", _TYPES, ids=str)
def test_an_absent_status_reads_as_the_types_default(entity_type: EntityType) -> None:
    entity = _read(_least(entity_type), entity_type)

    assert entity.status is entity_type.default_status()
    assert entity.status in entity_type.valid_statuses()


@pytest.mark.parametrize("entity_type", _TYPES, ids=str)
def test_a_null_status_reads_as_the_types_default(entity_type: EntityType) -> None:
    assert _read(_least(entity_type, status=None), entity_type).status is (
        entity_type.default_status()
    )


@pytest.mark.parametrize("entity_type", _TYPES, ids=str)
def test_a_stored_status_is_read_as_stored(entity_type: EntityType) -> None:
    other = next(s for s in EntityStatus if s is not entity_type.default_status())

    assert _read(_least(entity_type, status=other.value), entity_type).status is other


# ============================================================================
# Visibility
# ============================================================================


@pytest.mark.parametrize("entity_type", _TYPES, ids=str)
@pytest.mark.parametrize("stored", ["absent", None], ids=["absent", "null"])
def test_an_unstated_visibility_reads_as_the_classs_default(
    entity_type: EntityType, stored: str | None
) -> None:
    """PRIVATE for a type a user owns, PUBLIC for every other."""
    node = _least(entity_type) if stored == "absent" else _least(entity_type, visibility=None)
    expected = Visibility.PRIVATE if entity_type in _OWNED else Visibility.PUBLIC

    assert _read(node, entity_type).visibility is expected


# ============================================================================
# Owner
# ============================================================================


@pytest.mark.parametrize("entity_type", _OWNED, ids=str)
@pytest.mark.parametrize("stored", ["absent", None], ids=["absent", "null"])
def test_a_user_owned_type_refuses_a_node_with_no_owner(
    entity_type: EntityType, stored: str | None
) -> None:
    node = _least(entity_type)
    if stored == "absent":
        del node["user_uid"]
    else:
        node["user_uid"] = None

    with pytest.raises(UnreadableStoredValueError) as refused:
        _read(node, entity_type)

    assert refused.value.field == "user_uid"


@pytest.mark.parametrize("entity_type", _NOT_OWNED, ids=str)
def test_a_type_no_user_owns_reads_with_no_owner(entity_type: EntityType) -> None:
    assert _read(_least(entity_type), entity_type).uid == f"{entity_type.value}.probe"


# ============================================================================
# Publication state
# ============================================================================


@pytest.mark.parametrize("entity_type", _PUBLISHABLE, ids=str)
def test_publication_state_reads_as_its_member(entity_type: EntityType) -> None:
    for state in PublicationState:
        entity = _read(_least(entity_type, publication_state=state.value), entity_type)

        assert entity.publication_state is state  # type: ignore[attr-defined]  # each publishable type declares it


@pytest.mark.parametrize("entity_type", _PUBLISHABLE, ids=str)
@pytest.mark.parametrize("stored", ["absent", None], ids=["absent", "null"])
def test_an_unstated_publication_state_reads_as_published(
    entity_type: EntityType, stored: str | None
) -> None:
    node = (
        _least(entity_type) if stored == "absent" else _least(entity_type, publication_state=None)
    )

    assert _read(node, entity_type).publication_state is PublicationState.PUBLISHED  # type: ignore[attr-defined]  # as above


# ============================================================================
# A sequence field's stored forms
# ============================================================================

_GOAL = {"uid": "goal_0123456789abcdef", "title": "G", "entity_type": "goal", "user_uid": _OWNER}
_TASK = {"uid": "task_0123456789abcdef", "title": "T", "entity_type": "task", "user_uid": _OWNER}
_FIRST = Milestone(uid="m1", title="First")


@pytest.mark.parametrize(
    ("stored", "milestones"),
    [
        pytest.param('[{"uid": "m1", "title": "First"}]', (_FIRST,), id="json-list"),
        pytest.param('{"uid": "m1", "title": "First"}', (_FIRST,), id="lone-json-object"),
        pytest.param("", (), id="empty-text"),
        pytest.param(None, (), id="null"),
    ],
)
def test_a_record_list_reads_each_form_a_node_holds_it_in(
    stored: str | None, milestones: tuple[Milestone, ...]
) -> None:
    assert from_neo4j_node({**_GOAL, "milestones": stored}, Goal).milestones == milestones


@pytest.mark.parametrize(
    ("stored", "tags"),
    [
        pytest.param(["a", "b"], ("a", "b"), id="native-list"),
        pytest.param('["a", "b"]', ("a", "b"), id="json-list"),
        pytest.param('"a"', ("a",), id="lone-json-value"),
        pytest.param("", (), id="empty-text"),
        pytest.param(None, (), id="null"),
    ],
)
def test_a_text_list_reads_each_form_a_node_holds_it_in(
    stored: list[str | int | float] | str | None, tags: tuple[str, ...]
) -> None:
    assert from_neo4j_node({**_TASK, "tags": stored}, Task).tags == tags


@pytest.mark.parametrize("stored", ["abc", "[{"], ids=["not-json", "broken-json"])
def test_list_text_that_is_not_json_is_refused(stored: str) -> None:
    with pytest.raises(UnreadableStoredValueError) as refused:
        from_neo4j_node({**_GOAL, "milestones": stored}, Goal)

    assert refused.value.field == "milestones"


def test_an_item_that_is_not_the_declared_record_is_refused() -> None:
    with pytest.raises(UnreadableStoredValueError, match="an item is a str, not a Milestone"):
        from_neo4j_node({**_GOAL, "milestones": ["[", "{"]}, Goal)
