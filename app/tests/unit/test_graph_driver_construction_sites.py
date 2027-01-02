"""Outside the tests, only ``Neo4jConnection`` constructs a Neo4j driver.

``Neo4jConnection.connect`` builds the driver, waits for the server, and runs the
data-version check (``adapters/persistence/neo4j/data_version_guard.py``): a graph
that holds data and lacks a migration's record is refused. A production opener that
built its own driver would go round that check, so this test reads every tracked
Python source and lists each one that names a driver constructor. A test fixture may
build a driver directly: it opens a container of its own.

See: /docs/roadmap/done/utc-instants-arc.md § Migration contract (PR 4)
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2]

#: The one production file that constructs a driver.
CONNECTION = "adapters/persistence/neo4j/neo4j_connection.py"

#: The neo4j names that construct a driver.
CONSTRUCTORS = frozenset(
    {
        "AsyncGraphDatabase",
        "GraphDatabase",
        "AsyncBoltDriver",
        "AsyncNeo4jDriver",
        "BoltDriver",
        "Neo4jDriver",
    }
)


def _production_sources() -> dict[str, str]:
    """Every tracked Python source outside the tests, by path."""
    tracked = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=APP, capture_output=True, text=True, check=True
    ).stdout
    return {
        path: (APP / path).read_text()
        for path in sorted(set(tracked.split()))
        if not path.startswith("tests/")
    }


def _constructor_uses(source: str) -> list[int]:
    """Lines that import a driver constructor from neo4j or reach one as ``neo4j.X``."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "neo4j":
            if any(alias.name in CONSTRUCTORS for alias in node.names):
                lines.append(node.lineno)
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in CONSTRUCTORS
            and isinstance(node.value, ast.Name)
            and node.value.id == "neo4j"
        ):
            lines.append(node.lineno)
    return lines


def test_outside_the_tests_only_the_connection_constructs_a_driver() -> None:
    sources = _production_sources()
    assert len(sources) > 1000, f"the scan read only {len(sources)} production sources"
    constructing = {
        path: lines for path, src in sources.items() if (lines := _constructor_uses(src))
    }
    assert set(constructing) == {CONNECTION}, (
        "A Neo4j driver is constructed outside Neo4jConnection, so the graph's data-version check "
        "does not run on it. Open the graph with Neo4jConnection "
        f"({CONNECTION}): {constructing}"
    )


@pytest.mark.parametrize(
    "source",
    [
        "from neo4j import AsyncGraphDatabase\n",
        "from neo4j import GraphDatabase as G\n",
        "from neo4j._async.driver import AsyncBoltDriver\n",
        "import neo4j\n\ndriver = neo4j.GraphDatabase.driver('bolt://x')\n",
    ],
)
def test_the_scan_finds_every_spelling(source: str) -> None:
    assert _constructor_uses(source)
