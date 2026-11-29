"""Drift test for the semantic-annotation authority rule (roadmap Phase 1).

`RelationshipName` owns every string that reaches Neo4j. `SemanticRelationshipType`
is a semantic annotation layer over it: each of the 81 members maps to exactly one
`RelationshipName` via `to_neo4j_name()`, and the precise namespaced predicate is
kept as a reading in the edge's `semantic_types` at write time. These tests fail
closed if a future member is added without a mapping (KeyError) or if the mapping
ever emits a raw string that is not registered vocabulary.

See: docs/roadmap/semantic-relationship-layer.md
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

from core.config.unified_config import _default_relationship_type_weights
from core.infrastructure.relationships.semantic_relationships import (
    SEMANTIC_TO_RELATIONSHIP_NAME,
    SemanticRelationshipType,
)
from core.models.relationship_names import RelationshipName


class TestSemanticToNeo4jNameDrift:
    def test_every_member_maps_to_a_relationship_name(self) -> None:
        """No SemanticRelationshipType may emit unregistered vocabulary."""
        for member in SemanticRelationshipType:
            emitted = member.to_neo4j_name()
            assert isinstance(emitted, RelationshipName), (
                f"{member.name}.to_neo4j_name() returned {emitted!r} "
                f"({type(emitted).__name__}), not a RelationshipName"
            )

    def test_mapping_covers_exactly_the_enum(self) -> None:
        """Mapping keys are exactly the 81 members — no gaps, no strays."""
        assert set(SEMANTIC_TO_RELATIONSHIP_NAME) == set(SemanticRelationshipType)

    def test_no_member_missing_from_mapping(self) -> None:
        """A member added without a mapping entry raises KeyError, not silent drift."""
        for member in SemanticRelationshipType:
            # Would raise KeyError if unmapped — the guard the whole rule rests on.
            assert member in SEMANTIC_TO_RELATIONSHIP_NAME

    def test_intra_enum_collisions_stay_distinguishable(self) -> None:
        """Members that collapse onto one edge name differ by their namespaced value.

        cross:related_to and moc:related_to both emit RELATED_TO; concept:child_of
        and moc:child_of both emit RELATED_TO. The reading in `semantic_types` (the
        enum .value) is what keeps them distinct in the graph.
        """
        s = SemanticRelationshipType
        for a, b in [
            (s.RELATED_TO, s.RELATED_MOC),
            (s.CHILD_OF, s.CHILD_MOC_OF),
        ]:
            assert a.to_neo4j_name() == b.to_neo4j_name()
            assert a.value != b.value

    def test_weight_keys_are_valid_semantic_values(self) -> None:
        """The vector-search weight table keys on namespaced predicate values.

        A typo would silently fall through to the 0.5 default, so pin the keys to
        real SemanticRelationshipType values.
        """
        valid = {m.value for m in SemanticRelationshipType}
        for key in _default_relationship_type_weights():
            assert key in valid, f"weight key {key!r} is not a SemanticRelationshipType value"


APP = Path(__file__).resolve().parents[2]
SINGULAR_READ = re.compile(r"\.semantic_type\b")
"""Cypher reading the retired one-predicate edge property: ``r.semantic_type``."""
SINGULAR_WRITE = re.compile(r"\bsemantic_type\s*:\s*['\"$\[]")
"""Cypher writing it, in a map: ``{semantic_type: …}``."""
SINGULAR_PROPERTY = re.compile(f"{SINGULAR_READ.pattern}|{SINGULAR_WRITE.pattern}")
"""Either: what no statement a builder emits may contain."""


def _string_lines(source: str) -> list[tuple[int, str]]:
    """Each line of every string literal in a Python module (Cypher, docstrings, f-string parts).

    A Python attribute read (``request.semantic_type``) is code, not a string, and is not here.
    """
    lines: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            lines.extend(
                (node.lineno + offset, line) for offset, line in enumerate(node.value.splitlines())
            )
    return lines


class TestSemanticPrecisionPreserved:
    """The collapse must not lose precision — the readings carry it."""

    def test_a_link_is_merged_on_the_pair_and_its_edge_type_and_gains_the_reading(self) -> None:
        """Two predicates collapsing onto one edge type are two readings of one link.

        The merge identity is the pair and the edge type, so a second predicate meets the
        first's link; the predicate is added to the readings already there, not set over
        them, so the first is not lost.
        """
        from adapters.persistence.neo4j.query.cypher.semantic_queries import (
            build_semantic_merge,
        )
        from core.infrastructure.relationships.semantic_relationships import (
            RelationshipMetadata,
            SemanticTriple,
        )

        cypher, params = build_semantic_merge(
            SemanticTriple(
                subject="a",
                predicate=SemanticRelationshipType.EXTENDS_PATTERN,
                object="b",
                metadata=RelationshipMetadata(confidence=0.9),
            )
        )
        # EXTENDS_PATTERN collapses onto RELATED_TO; the merge names no predicate.
        assert "MERGE (s)-[r:RELATED_TO]->(o)" in cypher
        assert "coalesce(r.semantic_types, []) + $predicate" in cypher
        assert params["predicate"] == "learn:extends_pattern"
        assert not SINGULAR_PROPERTY.search(cypher)

    def test_narrowed_reads_filter_by_the_readings(self) -> None:
        """Every builder that narrows by semantic type reads the link's readings."""
        from adapters.persistence.neo4j.query.cypher import semantic_queries as q
        from core.models.enums.neo_labels import NeoLabel

        s = SemanticRelationshipType
        context, cp = q.build_semantic_context("x", [s.EXTENDS_PATTERN], hop_scope="true")
        prereq, pp = q.build_prerequisite_chain("x", [s.REQUIRES_THEORETICAL_UNDERSTANDING])
        traversal, tp = q.build_semantic_traversal("a", "b", [s.IMPLEMENTS_VIA_TASK])
        hierarchy, hp = q.build_hierarchical_context("x", [s.SPECIALIZES], [s.GENERALIZES])
        bridges, bp = q.build_cross_domain_bridges("d", "e", [s.CONNECTS_DOMAINS])
        filt, fp = q.build_semantic_filter_query(NeoLabel.ENTITY, s.DEVELOPS_SKILL)

        for cypher in (context, prereq, traversal, hierarchy, bridges, filt):
            assert ".semantic_types" in cypher
            assert not SINGULAR_PROPERTY.search(cypher)

        assert cp["semantic_type_values"] == ["learn:extends_pattern"]
        assert pp["semantic_type_values"] == ["learn:requires_theoretical_understanding"]
        assert tp["semantic_type_values"] == ["cross:implements_via_task"]
        assert hp["parent_type_values"] == ["concept:specializes"]
        assert hp["child_type_values"] == ["concept:generalizes"]
        assert bp["semantic_type_values"] == ["cross:connects_domains"]
        assert fp["semantic_type_value"] == "skill:develops_skill"

    def test_no_tracked_file_reads_or_writes_the_retired_singular_property(self) -> None:
        """A link's readings are ``semantic_types``; no Cypher reads or writes ``semantic_type``.

        Read over every tracked source, test, script, doc and skill: Cypher that reads
        ``r.semantic_type`` or writes ``{semantic_type: …}`` would match no edge any writer
        stores (or store one no reader reads), and silently. In a Python module the read half
        is looked for in its string literals — where its Cypher, docstrings and f-string
        parts are — so a Python attribute of that name (a request field a door reads) is not
        a hit; the write half, and every other file, is read line by line.
        """
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", "*.py", "*.cypher", "*.md", "*.yaml"],
            cwd=APP,
            capture_output=True,
            check=True,
            text=True,
        ).stdout.split("\0")
        this_file = Path(__file__).resolve()
        hits: list[str] = []
        for name in filter(None, listed):
            path = APP / name
            if path.resolve() == this_file or not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            numbered = list(enumerate(text.splitlines(), 1))
            reads = _string_lines(text) if name.endswith(".py") else numbered
            hits.extend(
                f"{name}:{n}: {line.strip()}" for n, line in reads if SINGULAR_READ.search(line)
            )
            hits.extend(
                f"{name}:{n}: {line.strip()}" for n, line in numbered if SINGULAR_WRITE.search(line)
            )
        assert len(listed) > 500, "the census read no tracked files"
        assert not hits, (
            "the retired singular edge property is still read (x.semantic_type, in Cypher, a "
            "docstring or a doc) or written ({semantic_type: …}): a link's readings are "
            "semantic_types —\n" + "\n".join(sorted(set(hits)))
        )

    def test_the_census_reads_cypher_strings_and_not_python_attributes(self) -> None:
        """The read half's Python scope: a string literal hits, an attribute read does not."""
        cypher = 'q = "MATCH ()-[r]->() WHERE r.semantic_type = $p"\n'
        attribute = "predicate = request.semantic_type\n"
        assert [line for _, line in _string_lines(cypher) if SINGULAR_READ.search(line)]
        assert not [line for _, line in _string_lines(attribute) if SINGULAR_READ.search(line)]
