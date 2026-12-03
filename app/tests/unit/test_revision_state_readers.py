"""Every reader of a revision's progress composes the one rule
===============================================================

A revision's state — to do, turned in, closed — is written once
(``build_revision_state``) and composed by each reader, so no two can disagree: the
`/search` card's row facts, the Progress choices, the user context's pending revisions
(newest first before the cut at five) and the review queue's Waiting read, which alone of the
queue's reads carries the filter. The graph half — what each reader reads, per case — is
pinned in ``tests/integration/test_revision_progress.py``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from adapters.persistence.neo4j._user_entry_assessment_mixin import (
    _WAITING_FOR_A_REVISION,
    _UserEntryAssessmentMixin,
)
from adapters.persistence.neo4j.backends.exercise_backends import RevisedExerciseBackend
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_relationship_filter_fragments,
    build_revision_state,
)
from adapters.persistence.neo4j.user_context_queries import SUBMISSION_STATS_QUERY
from core.models.enums.entity_enums import EntityStatus
from core.models.relationship_filters import RelationshipFilters
from core.utils.result_simplified import Result


class _Queue(_UserEntryAssessmentMixin):
    """The mixin over a fake ``execute_query`` that keeps each statement it is handed."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    # boundary: the executor's parameters and rows
    async def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Result[list[dict[str, Any]]]:
        self.statements.append(query)
        return Result.ok([])


class TestEveryReaderComposesTheRule:
    def test_the_card(self) -> None:
        facts = RevisedExerciseBackend._faceted_row_facts(MagicMock(), "entity")

        assert facts is not None and build_revision_state("entity") in facts

    @pytest.mark.parametrize("flag", ["revision_to_do", "revision_turned_in"])
    def test_the_progress_choices(self, flag: str) -> None:
        (fragment,) = build_relationship_filter_fragments(RelationshipFilters(**{flag: True}))

        assert build_revision_state() in fragment

    def test_the_pending_revisions(self) -> None:
        assert f"WHERE {build_revision_state('re')} = 'to_do'" in SUBMISSION_STATS_QUERY
        assert "__REVISION" not in SUBMISSION_STATS_QUERY

    def test_the_waiting_read(self) -> None:
        assert f"WHERE {build_revision_state('answer')} = 'to_do'" in _WAITING_FOR_A_REVISION


class TestThePendingRevisionsOrder:
    def test_newest_first_with_a_tie_broken_before_the_cut_at_five(self) -> None:
        order = SUBMISSION_STATS_QUERY.index("ORDER BY datetime(re.created_at) DESC, re.uid DESC")
        cut = SUBMISSION_STATS_QUERY.index("[0..5] AS pending_revised_exercises")
        to_do = SUBMISSION_STATS_QUERY.index(f"{build_revision_state('re')} = 'to_do'")

        assert to_do < order < cut


class TestTheWaitingFilterIsTheWaitingRead:
    @pytest.mark.asyncio
    async def test_the_revision_requested_read_carries_it(self) -> None:
        queue = _Queue()

        await queue.get_review_queue_by_groups(
            "user_teacher", [EntityStatus.REVISION_REQUESTED.value]
        )

        assert _WAITING_FOR_A_REVISION in queue.statements[0]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("statuses", [None, ["submitted"], ["submitted", "active"]])
    async def test_every_other_read_does_not(self, statuses: list[str] | None) -> None:
        queue = _Queue()

        await queue.get_review_queue_by_groups("user_teacher", statuses)

        assert "RevisedExercise" not in queue.statements[0]

    def test_an_entry_with_no_revision_still_waits(self) -> None:
        no_revision, open_revision = _WAITING_FOR_A_REVISION.split(" OR ", 1)

        assert no_revision.startswith("AND (NOT EXISTS {")
        assert "{submission_uid: entry.uid}" in no_revision
        assert open_revision.startswith("EXISTS {") and open_revision.endswith("= 'to_do' })")
