"""A stored ``entity_type`` that names another kind is the mapper's refusal, naming the field.

A leaf reads only the type its class header names (``Entity.ENTITY_TYPE``), the one its
construction admits. The mapper reads the stored value by its enum rule and refuses any other
member as a stored value (``UnreadableStoredValueError``, field ``entity_type``, both kinds
named), so no read reaches the construction's ``ValueError``. A class that names no type
(``Entity``, ``UserOwnedEntity``, ``Curriculum``) reads any member, as its construction does,
and refuses a node that stores none: it has no default to read one as.
The census (``unreadable_fields``) names what the read refuses, and the writers refuse to
store it (``UnstorableValueError``).
"""

from __future__ import annotations

from typing import Any

import pytest
from structlog.testing import capture_logs

from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    UnstorableValueError,
    from_neo4j_node,
    to_neo4j_node,
    to_neo4j_patch,
    unreadable_fields,
)
from core.models.curriculum import Curriculum
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.pathways.path_step import PathStep
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.models.templates.principle_template import PrincipleTemplate
from core.models.user_owned_entity import UserOwnedEntity
from tests.helpers.stored_node import STAMPS

_UID = "task_0123456789abcdef"
_NON_LEAVES = (Entity, UserOwnedEntity, Curriculum)


type _Props = dict[str, Any]  # boundary: a node's stored properties, or a model's fields


def _node(entity_class: type, **properties: object) -> _Props:
    node: _Props = {"uid": _UID, "title": "Probe", **STAMPS, **properties}
    if issubclass(entity_class, UserOwnedEntity):
        node["user_uid"] = "user_x"
    return node


def _model(entity_class: type[Entity], entity_type: EntityType) -> Entity:
    fields: _Props = {"uid": _UID, "title": "Probe", "entity_type": entity_type}
    if issubclass(entity_class, UserOwnedEntity):
        fields["user_uid"] = "user_x"
    return entity_class(**fields)


def _member_id(member: EntityType) -> str:
    return member.value


def _class_id(entity_class: type) -> str:
    return entity_class.__name__


def _constructs(entity_class: type, entity_type: EntityType) -> bool:
    try:
        _model(entity_class, entity_type)
    except ValueError:
        return False
    return True


class TestALeafReadsOnlyItsOwnKind:
    @pytest.mark.parametrize("own", list(EntityType), ids=_member_id)
    def test_another_kind_is_refused_naming_the_field_and_both_kinds(self, own: EntityType) -> None:
        leaf = ENTITY_TYPE_CLASS_MAP[own]
        for other in EntityType:
            if other is own:
                continue
            with pytest.raises(UnreadableStoredValueError) as refused:
                from_neo4j_node(_node(leaf, entity_type=other.value), leaf)
            refusal = refused.value
            assert (refusal.entity_class, refusal.uid, refusal.field, refusal.value) == (
                leaf.__name__,
                _UID,
                "entity_type",
                other.value,
            )
            assert refusal.reason == f"names the kind {other.value!r}, not {own.value!r}"

    @pytest.mark.parametrize("own", list(EntityType), ids=_member_id)
    def test_its_own_kind_reads(self, own: EntityType) -> None:
        leaf = ENTITY_TYPE_CLASS_MAP[own]
        assert from_neo4j_node(_node(leaf, entity_type=own.value), leaf).entity_type is own

    def test_its_own_kind_in_a_spelling_the_enum_rule_reads_is_its_own(self) -> None:
        for stored in ("TASK", "Task"):
            assert from_neo4j_node(_node(Task, entity_type=stored), Task).entity_type is (
                EntityType.TASK
            )
        assert from_neo4j_node(_node(PathStep, entity_type="ps"), PathStep).entity_type is (
            EntityType.PATH_STEP
        )

    def test_an_alias_of_another_kind_is_refused_by_the_kind_it_names(self) -> None:
        with pytest.raises(UnreadableStoredValueError) as refused:
            from_neo4j_node(_node(Task, entity_type="knowledge"), Task)
        assert refused.value.value == "knowledge"
        assert refused.value.reason == "names the kind 'ku', not 'task'"

    def test_the_refusal_is_logged_once_and_is_no_value_error(self) -> None:
        with capture_logs() as logs, pytest.raises(UnreadableStoredValueError) as refused:
            from_neo4j_node(_node(Task, entity_type="goal"), Task)
        assert not isinstance(refused.value, ValueError)
        assert [(line["event"], line["field"]) for line in logs] == [
            ("Unreadable stored value", "entity_type")
        ]


class TestTheOtherShapesReadAsBefore:
    def test_a_value_that_is_no_member_is_refused_by_the_enum_rule(self) -> None:
        with pytest.raises(UnreadableStoredValueError) as refused:
            from_neo4j_node(_node(Task, entity_type="bogus"), Task)
        assert refused.value.field == "entity_type"
        assert refused.value.reason.startswith("'bogus' is not a EntityType value")

    def test_a_node_without_one_reads_as_its_leafs_type(self) -> None:
        assert from_neo4j_node(_node(Task), Task).entity_type is EntityType.TASK

    @pytest.mark.parametrize("non_leaf", _NON_LEAVES, ids=_class_id)
    @pytest.mark.parametrize(
        ("stored", "reason"),
        [
            ({}, "is absent, and the field requires a value"),
            ({"entity_type": None}, "is null, and the field requires a value"),
        ],
        ids=["absent", "null"],
    )
    def test_a_node_without_one_is_refused_as_a_class_that_names_no_type(
        self, non_leaf: type, stored: _Props, reason: str
    ) -> None:
        """No type is assumed for it: a base class has no default."""
        with pytest.raises(UnreadableStoredValueError) as refused:
            from_neo4j_node(_node(non_leaf, **stored), non_leaf)
        assert refused.value.field == "entity_type"
        assert refused.value.reason == reason

    @pytest.mark.parametrize("non_leaf", _NON_LEAVES, ids=_class_id)
    def test_a_class_that_names_no_type_reads_every_member(self, non_leaf: type) -> None:
        for member in EntityType:
            assert from_neo4j_node(
                _node(non_leaf, entity_type=member.value), non_leaf
            ).entity_type is (member)


@pytest.mark.parametrize(
    "entity_class",
    [*ENTITY_TYPE_CLASS_MAP.values(), *_NON_LEAVES],
    ids=_class_id,
)
def test_the_read_admits_exactly_what_the_construction_admits(entity_class: type) -> None:
    for member in EntityType:
        node = _node(entity_class, entity_type=member.value)
        constructs = _constructs(entity_class, member)
        assert (not unreadable_fields(node, entity_class)) is constructs, member
        if constructs:
            assert from_neo4j_node(node, entity_class).entity_type is member
        else:
            with pytest.raises(UnreadableStoredValueError):
                from_neo4j_node(node, entity_class)


def test_the_census_names_the_field() -> None:
    (refusal,) = unreadable_fields(_node(Task, entity_type="goal"), Task)
    assert (refusal.field, refusal.reason) == ("entity_type", "names the kind 'goal', not 'task'")


class TestTheWritersRefuseWhatTheReadRefuses:
    @pytest.mark.parametrize("own", list(EntityType), ids=_member_id)
    def test_a_leaf_writes_its_own_kind(self, own: EntityType) -> None:
        leaf = ENTITY_TYPE_CLASS_MAP[own]
        assert to_neo4j_node(_model(leaf, own), leaf)["entity_type"] == own.value
        assert to_neo4j_patch({"entity_type": own}, leaf) == {"entity_type": own.value}

    @pytest.mark.parametrize("non_leaf", _NON_LEAVES, ids=_class_id)
    def test_a_class_that_names_no_type_writes_every_member(self, non_leaf: type) -> None:
        for member in EntityType:
            assert to_neo4j_node(_model(non_leaf, member), non_leaf)["entity_type"] == member.value
            assert to_neo4j_patch({"entity_type": member}, non_leaf) == {
                "entity_type": member.value
            }

    def test_a_patch_naming_another_kind_is_refused(self) -> None:
        with pytest.raises(UnstorableValueError) as refused:
            to_neo4j_patch({"entity_type": EntityType.GOAL}, Task, uid=_UID)
        assert (refused.value.field, refused.value.reason) == (
            "entity_type",
            "names the kind 'goal', not 'task'",
        )

    def test_a_model_of_another_kind_whose_fields_fit_is_refused(self) -> None:
        # Every stored field of a PrincipleTemplate is a Principle field, so the key check
        # passes it; its entity_type is what no Principle read would read.
        template = _model(PrincipleTemplate, EntityType.PRINCIPLE_TEMPLATE)
        with pytest.raises(UnstorableValueError) as refused:
            to_neo4j_node(template, Principle)
        assert (refused.value.field, refused.value.reason) == (
            "entity_type",
            "names the kind 'principle_template', not 'principle'",
        )
