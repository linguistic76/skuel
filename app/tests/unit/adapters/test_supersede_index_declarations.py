"""The indexes the supersede rule and the revision rule name are declared where the graph gets
its indexes.

The supersede rule (``SUPERSEDED_COPY``) names three composite indexes in its reads, and the
revision state's later-version arm (``build_revision_state``) names the first of them
(``USING INDEX SEEK``). The app creates the graph's domain indexes at bootstrap
(``Neo4jSchemaManager.sync_domain_indexes``); ``scripts/indexes.cypher`` declares the same set
for a database provisioned by hand. The test reads the schema manager's declaration as it would
send it (every statement ``sync_domain_indexes`` runs, over a driver that records them) and the
script's text, and holds that each of the three is declared in both with one label and one key
list, and that each hint in either rule names a label and key list the schema manager declares.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from adapters.persistence.neo4j.neo4j_schema_manager import Neo4jSchemaManager
from adapters.persistence.neo4j.query.cypher.learning_loop_fragments import SUPERSEDED_COPY
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_revision_standing,
    build_revision_state,
    build_turn_in_standing,
)

#: the composites the rule's three reads seek
SUPERSEDE_INDEXES = (
    "user_entry_user_lineage_revision_idx",
    "user_entry_user_lineage_idx",
    "user_entry_user_note_idx",
)

#: the composite the revision rule's later-version arm seeks
REVISION_RULE_INDEX = "user_entry_user_lineage_revision_idx"

#: each text of the revision rule: the state, the standing, and the turn-in door's standing
REVISION_RULE = {
    "build_revision_state": build_revision_state("r"),
    "build_revision_standing": build_revision_standing("r"),
    "build_turn_in_standing": build_turn_in_standing("exercise", "$turn_in_owner_uid"),
}

#: the later-version arm's own predicate, once in each place the arm is composed
_LATER_VERSION_ARM = "later_version.turn_in_revision > answered_entry.turn_in_revision"

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "indexes.cypher"

_CREATE_INDEX = re.compile(
    r"CREATE INDEX (\w+) IF NOT EXISTS\s+FOR \(n:(\w+)\) ON \(([^)]*)\)", re.MULTILINE
)
_HINT = re.compile(r"USING INDEX SEEK \w+:(\w+)\(([^)]*)\)")

type Declared = dict[str, tuple[str, tuple[str, ...]]]


def _keys(text: str) -> tuple[str, ...]:
    """``n.a, n.b`` or ``a, b``: the key names, in order."""
    return tuple(part.strip().removeprefix("n.") for part in text.split(","))


def _declared(statements: str) -> Declared:
    """Every ``CREATE INDEX`` in ``statements``: name to (label, keys)."""
    return {name: (label, _keys(keys)) for name, label, keys in _CREATE_INDEX.findall(statements)}


class _Session:
    def __init__(self, sent: list[str]) -> None:
        self._sent = sent

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def run(self, query: str, *_args: Any, **_params: Any) -> None:  # boundary: driver args
        self._sent.append(query)


class _RecordingDriver:
    """Records every statement sent through a session; answers nothing."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def session(self, **_config: Any) -> _Session:  # boundary: the driver's session config
        return _Session(self.sent)


async def _schema_manager_declaration() -> Declared:
    driver = _RecordingDriver()
    result = await Neo4jSchemaManager(driver).sync_domain_indexes()  # type: ignore[arg-type]
    assert result.is_ok and not result.value["failed"], result
    return _declared("\n".join(driver.sent))


async def test_the_supersede_indexes_are_declared_alike_and_are_what_the_rule_names() -> None:
    schema_manager = await _schema_manager_declaration()
    script = _declared(_SCRIPT.read_text())

    for name in SUPERSEDE_INDEXES:
        assert name in schema_manager, sorted(schema_manager)
        assert script.get(name) == schema_manager[name], (name, script.get(name))

    hints = [(label, _keys(keys)) for label, keys in _HINT.findall(SUPERSEDED_COPY)]
    assert len(hints) == 3, hints
    declared = {schema_manager[name]: name for name in SUPERSEDE_INDEXES}
    assert sorted(declared[hint] for hint in hints if hint in declared) == sorted(
        SUPERSEDE_INDEXES
    ), (hints, declared)


@pytest.mark.parametrize("rule", list(REVISION_RULE))
async def test_the_revision_rule_names_the_lineage_composite_in_each_of_its_texts(
    rule: str,
) -> None:
    """The revision state's later-version arm seeks the student's copies in the answered entry's
    lineage from its revision up: each text of the rule names that composite, and only it."""
    schema_manager = await _schema_manager_declaration()
    text = REVISION_RULE[rule]

    hints = [(label, _keys(keys)) for label, keys in _HINT.findall(text)]
    arms = text.count(_LATER_VERSION_ARM)
    assert arms, text
    assert hints == [schema_manager[REVISION_RULE_INDEX]] * arms, hints
