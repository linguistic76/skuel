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
SINGULAR_PROPERTY = re.compile(r"\.semantic_type\b|\bsemantic_type\s*:\s*['\"$\[]")
"""The retired one-predicate edge property, read (``r.semantic_type``) or written (``{semantic_type: …}``)."""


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
        """A link's readings are ``semantic_types``; nothing reads or writes ``semantic_type``.

        Read over every tracked source, test, script, doc and skill: Cypher that reads
        ``r.semantic_type`` or writes ``{semantic_type: …}`` would match no edge any writer
        stores (or store one no reader reads), and silently.
        """
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", "*.py", "*.cypher", "*.md", "*.yaml"],
            cwd=APP,
            capture_output=True,
            check=True,
            text=True,
        ).stdout.split("\0")
        this_file = Path(__file__).resolve()
        hits = []
        for name in filter(None, listed):
            path = APP / name
            if path.resolve() == this_file or not path.exists():
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if SINGULAR_PROPERTY.search(line):
                    hits.append(f"{name}:{number}: {line.strip()}")
        assert len(listed) > 500, "the census read no tracked files"
        assert not hits, "the retired singular property is still read or written:\n" + "\n".join(
            hits
        )
