"""One choice holds one link to a principle: the statements that write either delete the other.

A principle informs a choice (``INFORMS_CHOICE``, principle → choice) or the choice
went against it (``CONFLICTS_WITH_PRINCIPLE``, choice → principle), never both. Each
type names the other as the link its edge takes the place of
(``RelationshipName.replaces_reverse``), and the three statements that write an edge
from outside — the guarded link write the app's doors share, the vault's relationship
template and the Edge file's writer — read that: they take every node's lock in uid
order first, and delete the other link in the statement that merges their own. These
tests read the statements; the doors are walked on a graph in
``tests/integration/routes/test_choice_against_principle_doors.py``.
"""

from __future__ import annotations

import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from adapters.persistence.neo4j.batch_cypher_builder import BatchCypherBuilder
from adapters.persistence.neo4j.bulk_upsert_backend import build_relationship_template
from adapters.persistence.neo4j.endpoint_queries import (
    build_guarded_link_query,
    build_reverse_delete,
    build_uid_ordered_lock,
)
from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType
from core.ingestion.ingestion_types import RelationshipConfig
from core.models.relationship_names import RelationshipName
from core.models.relationship_registry import (
    CHOICES_CONFIG,
    PRINCIPLES_CONFIG,
    DomainRelationshipConfig,
    get_relationship_metadata,
)
from core.utils.result_simplified import Result
from tests.helpers.production_backends import build_production_backends

INFORMS = RelationshipName.INFORMS_CHOICE
AGAINST = RelationshipName.CONFLICTS_WITH_PRINCIPLE
PAIR = {INFORMS: AGAINST, AGAINST: INFORMS}


def test_each_of_the_two_links_takes_the_others_place_and_no_other_type_does() -> None:
    assert {name: name.replaces_reverse() for name in PAIR} == PAIR
    assert [name for name in RelationshipName if name not in PAIR and name.replaces_reverse()] == []


def _flat(statement: str) -> str:
    """The statement on one line, as the server reads it: no ``//`` comment."""
    return " ".join(re.sub(r"//[^\n]*", "", statement).split())


LOCK = "MATCH (_lock:Entity) WHERE _lock.uid IN {uids} WITH _lock ORDER BY _lock.uid SET _lock.uid = _lock.uid WITH count(_lock) AS _locked"


def test_the_lock_is_taken_in_uid_order_before_anything_else_is_read() -> None:
    assert _flat(build_uid_ordered_lock("$uids")) == LOCK.format(uids="$uids")


@pytest.mark.parametrize(
    ("relationship", "anchor_is_source", "merge", "delete"),
    [
        # the choice's doors: the choice is the anchor of both views
        (
            AGAINST,
            True,
            "(a)-[r:CONFLICTS_WITH_PRINCIPLE]->(f)",
            "(f)-[_reverse:INFORMS_CHOICE]->(a)",
        ),
        (
            INFORMS,
            False,
            "(f)-[r:INFORMS_CHOICE]->(a)",
            "(a)-[_reverse:CONFLICTS_WITH_PRINCIPLE]->(f)",
        ),
        # the principle's door: the principle is the anchor
        (
            INFORMS,
            True,
            "(a)-[r:INFORMS_CHOICE]->(f)",
            "(f)-[_reverse:CONFLICTS_WITH_PRINCIPLE]->(a)",
        ),
        (
            AGAINST,
            False,
            "(f)-[r:CONFLICTS_WITH_PRINCIPLE]->(a)",
            "(a)-[_reverse:INFORMS_CHOICE]->(f)",
        ),
    ],
    ids=[
        "choice marks against",
        "choice links informing",
        "principle informs",
        "principle's against view",
    ],
)
def test_the_guarded_write_locks_in_uid_order_and_deletes_the_other_link_where_it_merges(
    relationship: RelationshipName, anchor_is_source: bool, merge: str, delete: str
) -> None:
    statement = _flat(
        build_guarded_link_query(
            relationship, anchor_is_source=anchor_is_source, replace=False, replace_label=None
        )
    )

    assert statement.startswith(LOCK.format(uids="$far_uids + [$anchor_uid]") + " MATCH (a:Entity")
    # inside the loop that merges, so only for a far end the write admitted
    loop = statement[statement.index("FOREACH (f IN fars |") :]
    assert f"MERGE {merge}" in loop
    assert loop.index(f"MERGE {merge}") < loop.index(
        f"FOREACH (_gone IN [{delete} | _reverse] | DELETE _gone))"
    )
    assert statement.count("DELETE") == 1


def test_a_link_that_replaces_nothing_is_written_by_the_statement_it_always_was() -> None:
    statement = build_guarded_link_query(
        RelationshipName.SUPPORTS_GOAL, anchor_is_source=False, replace=False, replace_label=None
    )

    assert "_lock" not in statement
    assert "DELETE" not in statement
    assert _flat(statement).startswith("MATCH (a:Entity {uid: $anchor_uid}) SET a.uid = a.uid")
    assert build_reverse_delete(RelationshipName.SUPPORTS_GOAL, "a", "b") == ""


def _vault_field(config: DomainRelationshipConfig, key: str) -> dict[str, RelationshipConfig]:
    spec = config.get_relationship_by_method(key)
    assert spec is not None, key
    return {
        key: {
            "rel_type": spec.relationship.value,
            "target_label": spec.target_label,
            "direction": spec.direction,
        }
    }


@pytest.mark.parametrize(
    ("label", "config", "key", "merge", "delete"),
    [
        (
            "Choice",
            CHOICES_CONFIG,
            "informing_principles",
            "MERGE (n)<-[_r:INFORMS_CHOICE]-(target)",
            "(n)-[_reverse:CONFLICTS_WITH_PRINCIPLE]->(target)",
        ),
        (
            "Principle",
            PRINCIPLES_CONFIG,
            "informed_choices",
            "MERGE (n)-[_r:INFORMS_CHOICE]->(target)",
            "(target)-[_reverse:CONFLICTS_WITH_PRINCIPLE]->(n)",
        ),
    ],
    ids=["a choice file", "a principle file"],
)
def test_a_vault_file_locks_the_batch_in_uid_order_and_deletes_the_other_link(
    label: str, config: DomainRelationshipConfig, key: str, merge: str, delete: str
) -> None:
    fields: dict[str, RelationshipConfig] = {
        **_vault_field(config, key),
        "goals": {"rel_type": "AFFECTS_GOAL", "target_label": "Goal", "direction": "outgoing"},
    }
    statement = _flat(build_relationship_template(label, "Entity", fields).template)

    uids = (
        f"reduce(_uids = [], _item IN $items | _uids + [_item.uid] + coalesce(_item.`{key}`, []))"
    )
    assert LOCK.format(uids=uids) + " UNWIND $items AS item" in statement
    assert statement.index("_lock.uid = _lock.uid") < statement.index("MERGE")
    assert statement.index(merge) < statement.index(
        f"FOREACH (_gone IN [{delete} | _reverse] | DELETE _gone)"
    )
    # the other field's edge replaces nothing
    assert statement.count("DELETE") == 1


def test_a_vault_file_whose_links_replace_nothing_takes_no_lock_of_its_own() -> None:
    fields: dict[str, RelationshipConfig] = {
        "goals": {"rel_type": "AFFECTS_GOAL", "target_label": "Goal", "direction": "outgoing"}
    }
    statement = build_relationship_template("Choice", "Entity", fields).template

    assert "_lock" not in statement
    assert "DELETE" not in statement
    # a type the registry does not name is written as before
    odd: dict[str, RelationshipConfig] = {
        "x": {"rel_type": "NOT_A_REGISTERED_TYPE", "target_label": "Goal"}
    }
    assert "DELETE" not in build_relationship_template("Choice", "Entity", odd).template


async def _edge_statement(rel_type: RelationshipName) -> str:
    driver = AsyncMock()
    driver.execute_query.return_value = ([], None, None)
    backend = build_production_backends(driver)["ingestion_write_backend"]
    await backend.ingest_edge("a.uid", "b.uid", rel_type, {})
    return _flat(driver.execute_query.call_args.args[0])


@pytest.mark.parametrize("rel_type", [INFORMS, AGAINST])
async def test_an_edge_file_locks_both_ends_in_uid_order_and_deletes_the_other_link(
    rel_type: RelationshipName,
) -> None:
    statement = await _edge_statement(rel_type)

    assert statement.startswith(LOCK.format(uids="[$from_uid, $to_uid]") + " MATCH (a:Entity")
    merged = statement.index(f"MERGE (a)-[r:{rel_type.value}]->(b)")
    deleted = statement.index(
        f"FOREACH (_gone IN [(b)-[_reverse:{PAIR[rel_type].value}]->(a) | _reverse] | DELETE _gone)"
    )
    assert merged < deleted < statement.index("RETURN")


async def test_an_edge_file_of_any_other_type_is_written_as_before() -> None:
    statement = await _edge_statement(RelationshipName.SUPPORTS_GOAL)

    assert statement.startswith("MATCH (a:Entity {uid: $from_uid})")
    assert "DELETE" not in statement


@pytest.mark.parametrize("endpoint_label", ["Entity", None], ids=["entities", "mixed labels"])
@pytest.mark.parametrize("rel_type", [INFORMS, AGAINST])
def test_a_batch_write_locks_the_batch_in_uid_order_and_deletes_the_other_link(
    rel_type: RelationshipName, endpoint_label: str | None
) -> None:
    statement = _flat(
        BatchCypherBuilder.build_relationship_create_query(rel_type.value, endpoint_label)
    )

    uids = "reduce(_uids = [], _rel IN $rels | _uids + [_rel.from_uid, _rel.to_uid])"
    assert statement.startswith(LOCK.format(uids=uids) + " UNWIND $rels AS rel")
    merged = statement.index(f"MERGE (a)-[r:{rel_type.value}]->(b)")
    deleted = statement.index(
        f"FOREACH (_gone IN [(b)-[_reverse:{PAIR[rel_type].value}]->(a) | _reverse] | DELETE _gone)"
    )
    assert merged < deleted < statement.index("RETURN count(r) as created_count")


@pytest.mark.parametrize("endpoint_label", ["Entity", None], ids=["entities", "mixed labels"])
def test_a_batch_write_of_a_link_that_replaces_nothing_takes_no_lock_of_its_own(
    endpoint_label: str | None,
) -> None:
    statement = BatchCypherBuilder.build_relationship_create_query("AFFECTS_GOAL", endpoint_label)

    assert "_lock" not in statement
    assert "DELETE" not in statement
    # a type the registry does not name is written as before
    assert "DELETE" not in BatchCypherBuilder.build_relationship_create_query("NOT_REGISTERED")


async def _single_write_statement(rel_type: RelationshipName, labels: tuple[str, str]) -> str:
    """The statement ``create_relationship`` sends for a pair of nodes with these labels."""
    session = AsyncMock()
    driver = MagicMock()
    driver.session.return_value.__aenter__.return_value = session
    backend = build_production_backends(driver)["choices_backend"]
    source, target = (["Entity", label] for label in labels)
    with patch.object(
        type(backend), "_get_node_labels", AsyncMock(return_value=Result.ok((source, target)))
    ):
        written = await backend.create_relationship("a.uid", "b.uid", rel_type)
    assert written.is_ok, written
    return _flat(session.run.call_args.args[0])


@pytest.mark.parametrize(
    ("rel_type", "labels"),
    [(INFORMS, ("Principle", "Choice")), (AGAINST, ("Choice", "Principle"))],
    ids=["informs", "went against"],
)
async def test_the_backends_single_write_locks_both_ends_in_uid_order_and_deletes_the_other_link(
    rel_type: RelationshipName, labels: tuple[str, str]
) -> None:
    statement = await _single_write_statement(rel_type, labels)

    assert statement.startswith(
        LOCK.format(uids="[$from_uid, $to_uid]") + " CALL () { MATCH (a:Entity {uid: $from_uid})"
    )
    merged = statement.index(f"MERGE (a)-[r:{rel_type.value}]->(b)")
    deleted = statement.index(
        f"FOREACH (_gone IN [(b)-[_reverse:{PAIR[rel_type].value}]->(a) | _reverse] | DELETE _gone)"
    )
    assert merged < deleted < statement.rindex("RETURN r")


async def test_the_backends_single_write_of_any_other_link_is_the_statement_it_was() -> None:
    statement = await _single_write_statement(RelationshipName.AFFECTS_GOAL, ("Choice", "Goal"))

    assert "_lock" not in statement
    assert "DELETE" not in statement


def test_no_semantic_reading_is_written_as_either_link() -> None:
    """The semantic writer merges the edge its predicate names: none names either link."""
    written_as = {predicate.to_neo4j_name() for predicate in SemanticRelationshipType}

    assert len(written_as) > 10
    assert [name for name in written_as if name.replaces_reverse() is not None] == []


def test_a_principles_conflict_is_validated_as_principle_to_principle() -> None:
    """The type has two kinds of source on a principle's page. The generic writers' check
    reads the first view of a type: the one between two principles."""
    spec = get_relationship_metadata("Principle", AGAINST.value)
    assert spec is not None
    assert spec.target_labels == ["Principle"]

    from_a_choice = get_relationship_metadata("Choice", AGAINST.value)
    assert from_a_choice is not None
    assert from_a_choice.target_labels == ["Principle"]
