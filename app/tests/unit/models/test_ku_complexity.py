"""A Ku carries the complexity its curriculum file authored, or ``None``.

The persistence mapper (``from_neo4j_node``) turns a stored ``complexity`` into a
``KuComplexity`` and leaves an unauthored one ``None`` (never a stand-in such as
MEDIUM). A value outside the vocabulary is never read as absent: the mapper refuses it.
"""

from __future__ import annotations

from typing import Any

import pytest

from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    from_neo4j_node,
    to_neo4j_node,
)
from core.models.enums import KuComplexity
from core.models.ku.ku import Ku
from tests.helpers.stored_node import STAMPS

_ABSENT = object()


def _node(**properties: Any) -> dict[str, Any]:  # boundary: neo4j node properties
    return {
        "uid": "ku.test.complexity",
        "title": "Complexity",
        "entity_type": "ku",
        **STAMPS,
        **properties,
    }


class TestMapperPath:
    def test_a_stored_complexity_reads_as_the_enum(self) -> None:
        ku = from_neo4j_node(_node(complexity="basic"), Ku)

        assert getattr(ku, "complexity", _ABSENT) is KuComplexity.BASIC

    def test_an_unauthored_complexity_reads_as_none(self) -> None:
        ku = from_neo4j_node(_node(), Ku)

        assert getattr(ku, "complexity", _ABSENT) is None

    def test_a_value_outside_the_vocabulary_is_refused(self) -> None:
        with pytest.raises(UnreadableStoredValueError) as refused:
            from_neo4j_node(_node(complexity="bogus"), Ku)

        assert (refused.value.uid, refused.value.field) == ("ku.test.complexity", "complexity")

    def test_a_stored_complexity_round_trips(self) -> None:
        ku = from_neo4j_node(_node(complexity="medium"), Ku)

        stored = to_neo4j_node(ku, Ku)
        assert stored.get("complexity", _ABSENT) == "medium"

        back = from_neo4j_node(stored, Ku)
        assert getattr(back, "complexity", _ABSENT) is KuComplexity.MEDIUM
