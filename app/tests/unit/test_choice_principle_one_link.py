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

A choice file has a key for each link. One that names a principle under both says two
things of one pair, so it is refused before anything of it is written; the vault's doors
are walked in ``tests/integration/test_personal_vault_doors.py``.
"""

from __future__ import annotations

import re
from pathlib import Path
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
from core.models.enums.entity_enums import EntityType
from core.models.relationship_names import RelationshipName
from core.models.relationship_registry import (
    CHOICES_CONFIG,
    PRINCIPLES_CONFIG,
    DomainRelationshipConfig,
    get_lateral_spec,
    get_relationship_metadata,
)
from core.models.type_hints import UserUID
from core.services.ingestion.validator import validate_entity_data, validate_file
from core.services.ingestion.vault_policy import principle_under_both_keys_refusal
from core.utils.result_simplified import ErrorCategory, Result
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
            "Choice",
            CHOICES_CONFIG,
            "principles_gone_against",
            "MERGE (n)-[_r:CONFLICTS_WITH_PRINCIPLE]->(target)",
            "(target)-[_reverse:INFORMS_CHOICE]->(n)",
        ),
        (
            "Principle",
            PRINCIPLES_CONFIG,
            "informed_choices",
            "MERGE (n)-[_r:INFORMS_CHOICE]->(target)",
            "(target)-[_reverse:CONFLICTS_WITH_PRINCIPLE]->(n)",
        ),
    ],
    ids=["a choice file, informed by", "a choice file, went against", "a principle file"],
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
    # a target the file already named is passed over while the other link is there
    held = f"EXISTS {{ {delete.replace('_reverse', '')} }}"
    named = f"_target_uid IN coalesce(item.already_named.`{key}`, [])"
    assert f"{{uid: _target_uid}}) WHERE NOT ({named} AND {held}) {merge}" in statement
    # the other field's edge replaces nothing
    assert statement.count("DELETE") == statement.count("already_named") == 1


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


async def _keyed_write_statement(rel_type: RelationshipName, direction: str) -> str:
    """The statement ``create_relationship_with_properties`` sends."""
    backend = build_production_backends(MagicMock())["choices_backend"]
    with patch.object(type(backend), "_run_single", AsyncMock(return_value=None)) as sent:
        written = await backend.create_relationship_with_properties(
            "a.uid", "b.uid", rel_type, direction, {}
        )
    assert written.is_ok, written
    return _flat(sent.call_args.args[0])


@pytest.mark.parametrize(
    ("rel_type", "direction", "merged", "source", "target"),
    [
        (INFORMS, "incoming", "MERGE (a)<-[r:INFORMS_CHOICE]-(b)", "b", "a"),
        (INFORMS, "outgoing", "MERGE (a)-[r:INFORMS_CHOICE]->(b)", "a", "b"),
        (AGAINST, "outgoing", "MERGE (a)-[r:CONFLICTS_WITH_PRINCIPLE]->(b)", "a", "b"),
        (AGAINST, "incoming", "MERGE (a)<-[r:CONFLICTS_WITH_PRINCIPLE]-(b)", "b", "a"),
    ],
    ids=["informs, from the choice", "informs", "went against", "went against, from the far end"],
)
async def test_the_keyed_write_locks_both_ends_in_uid_order_and_deletes_the_other_link(
    rel_type: RelationshipName, direction: str, merged: str, source: str, target: str
) -> None:
    statement = await _keyed_write_statement(rel_type, direction)

    assert statement.startswith(
        LOCK.format(uids="[$from_uid, $to_uid]") + " CALL () { MATCH (a:Entity {uid: $from_uid})"
    )
    deleted = statement.index(
        f"FOREACH (_gone IN [({target})-[_reverse:{PAIR[rel_type].value}]->({source}) | _reverse]"
        " | DELETE _gone)"
    )
    assert statement.index(merged) < deleted < statement.rindex("RETURN r IS NOT NULL")


async def test_the_keyed_write_of_any_other_link_is_the_statement_it_was() -> None:
    statement = await _keyed_write_statement(RelationshipName.AFFECTS_GOAL, "outgoing")

    assert "_lock" not in statement
    assert "DELETE" not in statement


# A statement that merges an edge whose type it is handed: the file and the type's name in
# it, and how the statement keeps one link per pair. ``RULE`` composes the reverse delete
# (its text is read above and its write on a real graph in
# tests/integration/routes/test_choice_against_principle_doors.py); every other entry says
# why the statement is never handed either link.
RULE = "composes build_reverse_delete"
VARIABLE_TYPED_MERGES = {
    ("_relationship_crud_mixin.py", "relationship_type"): RULE,
    ("_relationship_ordered_mixin.py", "direction_clause"): RULE,
    ("batch_cypher_builder.py", "rel_type"): RULE,
    ("ingestion_write_backend.py", "rel_type"): RULE,
    ("endpoint_queries.py", "link"): RULE,
    ("bulk_upsert_backend.py", "rel_pattern"): RULE,
    ("_hierarchy_mixin.py", "cfg.forward_rel"): "a HierarchyConfig's parent and child types",
    ("_hierarchy_mixin.py", "cfg.inverse_rel"): "a HierarchyConfig's parent and child types",
    ("user_backend.py", "rel_type"): "its source is a :User node",
    ("backends/collab_backends.py", "relationship_type"): "lateral types only",
    ("query/cypher/semantic_queries.py", "rel_label"): "a semantic predicate's name",
}
_EDGE_MERGE = re.compile(
    r"MERGE \([a-z_]*\)<?-\[[a-z_]*:\{([a-z_.]+)\}"  # MERGE (a)-[r:{rel_type}]->(b)
    r"|MERGE \([a-z_]*\)\{(direction_clause)"  # MERGE (a){direction_clause(...)}(b)
    r"|MERGE \{([a-z_]+)\}"  # MERGE {pattern}
)


def test_every_statement_that_merges_an_edge_of_a_type_it_is_handed_is_accounted_for() -> None:
    """A new statement of this shape either composes the reverse delete or is shown
    unable to write either link, and says which here."""
    root = Path(__file__).parents[2] / "adapters" / "persistence" / "neo4j"
    found = {
        (str(path.relative_to(root)), next(group for group in match.groups() if group))
        for path in root.rglob("*.py")
        for match in _EDGE_MERGE.finditer(path.read_text())
    }

    assert found == set(VARIABLE_TYPED_MERGES)
    for (file, _), how in VARIABLE_TYPED_MERGES.items():
        composes = "build_reverse_delete(" in (root / file).read_text()
        assert composes == (how == RULE), file


def test_the_statements_that_do_not_compose_the_rule_are_never_handed_either_link() -> None:
    """A hierarchy statement merges its config's two types, and every config names them
    as enum members; the lateral service refuses a type with no lateral spec."""
    root = Path(__file__).parents[2] / "adapters" / "persistence" / "neo4j"
    source = "".join(path.read_text() for path in root.rglob("*.py"))
    configured = re.findall(
        r"(?:forward|inverse)_rel=(RelationshipName\.([A-Z_]+)\.value)?", source
    )
    hierarchy = {RelationshipName[name] for _, name in configured if name}

    assert len(configured) == len(hierarchy) == 12, configured
    for name in (INFORMS, AGAINST):
        assert name not in hierarchy
        assert not name.is_lateral_relationship()
        assert get_lateral_spec(name) is None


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


# --------------------------------------------------------------------------------------
# A choice file names a principle under one key
# --------------------------------------------------------------------------------------

INFORMING_KEY, AGAINST_KEY = "connections.informing_principles", "connections.went_against"
FIRST, SECOND, THIRD = "principle_a1", "principle_b2", "principle_c3"


def _reason(principle: str) -> str:
    return (
        f"'{principle}' is under both '{INFORMING_KEY}' and '{AGAINST_KEY}': a principle "
        "informed this choice or the choice went against it, not both. Remove it from one"
    )


@pytest.mark.parametrize(
    ("informing", "against"),
    [
        ([FIRST], [FIRST]),
        (FIRST, FIRST),
        (FIRST, [FIRST]),
        ([FIRST], FIRST),
        ([SECOND, FIRST], [THIRD, FIRST]),
        ([FIRST, FIRST], [FIRST]),
        ([None, FIRST], ["", FIRST]),
    ],
    ids=["lists", "text", "text-and-list", "list-and-text", "among-others", "twice", "with-blanks"],
)
def test_a_choice_file_naming_a_principle_under_both_keys_is_refused(
    informing: object, against: object
) -> None:
    data = {"title": "Where to live", INFORMING_KEY: informing, AGAINST_KEY: against}

    refused = validate_entity_data(EntityType.CHOICE, data, Path("Where to live.md"))

    assert refused.is_error
    error = refused.expect_error()
    assert error.category is ErrorCategory.VALIDATION
    assert error.message == _reason(FIRST)
    assert error.details["field"] == AGAINST_KEY
    assert error.display_message == f"File Where to live.md (choice): {_reason(FIRST)}."


def test_the_refusal_names_the_first_such_principle_of_the_went_against_line() -> None:
    data = {INFORMING_KEY: [FIRST, SECOND, THIRD], AGAINST_KEY: [THIRD, SECOND], "title": "x"}

    refused = validate_entity_data(EntityType.CHOICE, data, Path("x.md"))

    assert refused.expect_error().message == _reason(THIRD)


@pytest.mark.parametrize(
    "connections",
    [
        {},
        {INFORMING_KEY: [FIRST]},
        {AGAINST_KEY: [FIRST]},
        {INFORMING_KEY: [FIRST], AGAINST_KEY: [SECOND]},
        {INFORMING_KEY: FIRST, AGAINST_KEY: f"{FIRST}0"},
        {INFORMING_KEY: f"{FIRST}0", AGAINST_KEY: FIRST},
        {INFORMING_KEY: [None], AGAINST_KEY: [None]},
    ],
    ids=[
        "neither",
        "informing",
        "against",
        "one-each",
        "a-longer-uid",
        "a-shorter-uid",
        "blank-items",
    ],
)
def test_a_choice_file_naming_each_principle_under_one_key_is_admitted(
    connections: dict[str, object],
) -> None:
    data = {"title": "Where to live", **connections}

    assert validate_entity_data(EntityType.CHOICE, data, Path("Where to live.md")).is_ok


@pytest.mark.parametrize(
    "entity_type", [member for member in EntityType if member is not EntityType.CHOICE]
)
def test_the_rule_reads_a_choice_file_alone(entity_type: EntityType) -> None:
    """No other type has the two keys: a file of one that spells them is refused at the
    write, as naming no field of its own."""
    data = {"title": "x", INFORMING_KEY: [FIRST], AGAINST_KEY: [FIRST]}

    assert principle_under_both_keys_refusal(entity_type, data) is None


async def test_the_dry_run_validator_reports_a_principle_under_both_keys(tmp_path: Path) -> None:
    path = tmp_path / "where-to-live.md"
    head = "---\ntype: choice\ntitle: Where to live\nconnections:\n"
    path.write_text(
        f"{head}  informing_principles: [{FIRST}]\n  went_against: [{FIRST}]\n---\n\nCity.\n"
    )
    owner = UserUID("user_0123456789abcdef")

    refused = await validate_file(path, owner)
    path.write_text(
        f"{head}  informing_principles: [{FIRST}]\n  went_against: [{SECOND}]\n---\n\nCity.\n"
    )
    admitted = await validate_file(path, owner)

    assert refused.is_ok and admitted.is_ok
    assert refused.value.valid is False
    assert refused.value.errors == [f"File where-to-live.md (choice): {_reason(FIRST)}."]
    assert admitted.value.valid is True, admitted.value.errors
    assert admitted.value.relationship_targets == {INFORMING_KEY: [FIRST], AGAINST_KEY: [SECOND]}
