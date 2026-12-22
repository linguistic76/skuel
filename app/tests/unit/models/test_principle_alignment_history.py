"""``AlignmentAssessment`` carries its kind and round-trips through the stored record.

A principle's ``alignment_history`` is stored as the JSON text of its records; the
persistence mapper reads each one back as the ``AlignmentAssessment`` it was.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from core.models.enums.principle_enums import AlignmentLevel
from core.models.principle.principle import Principle
from core.models.principle.principle_types import AlignmentAssessment
from tests.helpers.entity_samples import OWNER
from tests.helpers.stored_node import STAMPS


def _read_back(
    *records: dict[str, Any],
) -> tuple[AlignmentAssessment, ...]:  # boundary: stored records
    """A principle node holding ``records`` as its history, read by the mapper."""
    stored = {
        "uid": "principle.probe",
        "title": "Probe",
        "user_uid": OWNER,
        "entity_type": "principle",
        "alignment_history": json.dumps(list(records)),
        **STAMPS,
    }
    return from_neo4j_node(stored, Principle).alignment_history


@pytest.mark.parametrize("kind", ["assessment", "reflection", "seeded"])
@pytest.mark.parametrize("level", list(AlignmentLevel))
def test_every_kind_and_level_round_trips_through_the_stored_record(
    kind: str, level: AlignmentLevel
) -> None:
    """The three writers (self-assessment, reflection, the seed migration) and
    every level of the spectrum survive the record and back unchanged."""
    entry = AlignmentAssessment(
        assessed_date=date(2026, 9, 12),
        alignment_level=level,
        evidence="Some evidence",
        reflection="A note" if kind == "assessment" else None,
        kind=kind,
    )
    record = entry.to_record()
    assert record["kind"] == kind
    assert record["alignment_level"] == level.value
    assert _read_back(record) == (entry,)


def test_record_round_trips_with_its_kind() -> None:
    reflection = AlignmentAssessment(
        assessed_date=date(2026, 9, 12),
        alignment_level=AlignmentLevel.ALIGNED,
        evidence="Held the line in a hard meeting",
        kind="reflection",
    )
    record = reflection.to_record()
    assert record == {
        "assessed_date": "2026-09-12",
        "alignment_level": "aligned",
        "evidence": "Held the line in a hard meeting",
        "reflection": None,
        "kind": "reflection",
    }
    assert _read_back(record) == (reflection,)


def test_a_stored_record_without_a_kind_reads_as_an_assessment() -> None:
    stored = {
        "assessed_date": "2026-08-01",
        "alignment_level": "partial",
        "evidence": "Self-rated",
        "reflection": "Getting there",
    }
    (entry,) = _read_back(stored)
    assert entry.kind == "assessment"
    assert entry.alignment_level is AlignmentLevel.PARTIAL
