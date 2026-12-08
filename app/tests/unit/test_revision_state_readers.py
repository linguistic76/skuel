"""Every reader of a revision's progress composes the one rule
===============================================================

A revision's state — to do, turned in, closed — is written once
(``build_revision_state``) and composed by each reader, so no two can disagree: the
`/search` card's row facts, the Progress choices, the user context's pending revisions
(newest first before the cut at five), the review queue's Waiting reads — the whole queue and
one student's named entries, through one tail — which alone of the queue's reads carry the
filter, and the revision page's standing read, through
``build_revision_standing`` — the same arms, yielding the entry the winning one matched. The
graph half — what each reader reads, per case — is pinned in
``tests/integration/test_revision_progress.py`` and ``tests/integration/test_revision_page.py``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import partial
from typing import Any
from unittest.mock import MagicMock

import pytest

from adapters.persistence.neo4j._user_entry_assessment_mixin import (
    _WAITING_FOR_A_REVISION,
    _UserEntryAssessmentMixin,
)
from adapters.persistence.neo4j._user_entry_report_query_mixin import _UserEntryReportQueryMixin
from adapters.persistence.neo4j.backends.exercise_backends import RevisedExerciseBackend
from adapters.persistence.neo4j.query.cypher.learning_loop_fragments import (
    exchange_authority,
    in_exchange,
)
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_addressee_turned_in,
    build_relationship_filter_fragments,
    build_revision_standing,
    build_revision_state,
    build_revision_successor,
    build_turn_in_standing,
)
from adapters.persistence.neo4j.user_context_queries import SUBMISSION_STATS_QUERY
from core.models.enums.entity_enums import EntityStatus
from core.models.enums.learning_enums import RevisionBasis
from core.models.relationship_filters import RelationshipFilters
from core.utils.result_simplified import Result

#: The builders that interpolate a caller's expression, each with its alias already given.
_TAKES_AN_EXPRESSION: dict[str, Callable[[str], str]] = {
    "in_exchange": partial(in_exchange, "e"),
    "build_revision_successor": partial(build_revision_successor, "r"),
    "build_turn_in_standing": partial(build_turn_in_standing, "r"),
}


class _Statements:
    """A fake ``execute_query`` that keeps each statement it is handed."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    # boundary: the executor's parameters and rows
    async def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Result[list[dict[str, Any]]]:
        self.statements.append(query)
        return Result.ok([])


class _Rows:
    """A fake ``execute_query`` that answers the rows it was given."""

    # boundary: the rows a raw read returns
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    # boundary: the executor's parameters and rows
    async def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Result[list[dict[str, Any]]]:
        return Result.ok(self.rows)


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

    @pytest.mark.asyncio
    async def test_the_revision_page(self) -> None:
        backend = object.__new__(RevisedExerciseBackend)
        fake = _Statements()
        backend.execute_query = fake.execute_query  # type: ignore[method-assign]

        await backend.get_revision_standing("re_0000000000000001")

        (statement,) = fake.statements
        assert f"{build_revision_standing('r')} AS standing" in statement


#: one arm's test, whatever its form (a match, or the revision's own stamp)
_ARM = re.compile(r"WHEN (.+?) THEN (?:'|\{state:)")


class TestTheArmsAreWrittenOnce:
    """The state word and what it rests on come from one list of arms, in one order."""

    def test_the_standing_tries_the_states_arms_in_its_order(self) -> None:
        state_arms = _ARM.findall(build_revision_state("r"))
        standing_arms = _ARM.findall(build_revision_standing("r"))

        assert len(state_arms) == 3
        assert standing_arms == state_arms

    def test_each_arm_gives_the_state_word_the_rule_gives(self) -> None:
        words = re.findall(r"THEN '(\w+)'", build_revision_state("r"))
        standing_words = re.findall(r"THEN \{state: '(\w+)'", build_revision_standing("r"))

        assert standing_words == words == ["turned_in", "closed", "turned_in"]

    def test_the_addressee_turned_in_is_the_first_arm(self) -> None:
        assert _ARM.findall(build_revision_state("r"))[0] == build_addressee_turned_in("r")

    def test_each_arm_names_its_basis_from_the_enum(self) -> None:
        bases = re.findall(r"basis: '(\w+)'", build_revision_standing("r"))

        assert bases == [
            RevisionBasis.TURN_IN.value,
            RevisionBasis.APPROVED.value,
            RevisionBasis.LATER_VERSION.value,
        ]

    def test_to_do_rests_on_nothing(self) -> None:
        assert build_revision_standing("r").endswith(
            "ELSE {state: 'to_do', basis: null, entry_uid: null} END"
        )


class TestTheExchangeRulesAreComposed:
    """The page draws the exchange link where the thread would open: it composes the
    thread's own membership predicate and the teacher's exchange gate, as their reads do."""

    @pytest.mark.asyncio
    async def test_the_gates_own_read(self) -> None:
        fake = _Statements()
        reader = type(
            "Reader", (_UserEntryAssessmentMixin,), {"execute_query": fake.execute_query}
        )()

        await reader.verify_teacher_exchange_authority("user_teacher", "user_student")

        assert exchange_authority("teacher", "student") in fake.statements[0]

    @pytest.mark.asyncio
    async def test_the_threads_own_read(self) -> None:
        fake = _Statements()
        reader = type(
            "Reader", (_UserEntryReportQueryMixin,), {"execute_query": fake.execute_query}
        )()

        await reader.get_exchange_thread_raw("ex.a.b", "user_student")

        assert in_exchange("e", "$exercise_uid") in fake.statements[0]

    @pytest.mark.asyncio
    async def test_the_revision_page(self) -> None:
        backend = object.__new__(RevisedExerciseBackend)
        fake = _Statements()
        backend.execute_query = fake.execute_query  # type: ignore[method-assign]

        await backend.get_revision_standing("re_0000000000000001")

        assert exchange_authority("teacher", "student") in fake.statements[0]
        assert in_exchange("lineage_entry", "r.original_exercise_uid") in fake.statements[0]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("stored", "read"), [("turn_in", RevisionBasis.TURN_IN), (None, None)])
    async def test_the_read_turns_the_stored_basis_into_the_enum(
        self, stored: str | None, read: RevisionBasis | None
    ) -> None:
        backend = object.__new__(RevisedExerciseBackend)
        backend.execute_query = _Rows([{"basis": stored}]).execute_query  # type: ignore[method-assign]

        result = await backend.get_revision_standing("re_0000000000000001")

        assert result.is_ok and result.value is not None
        assert result.value["basis"] is read

    @pytest.mark.asyncio
    async def test_the_read_refuses_a_basis_the_rule_does_not_name(self) -> None:
        backend = object.__new__(RevisedExerciseBackend)
        backend.execute_query = _Rows([{"basis": "approved-ish"}]).execute_query  # type: ignore[method-assign]

        result = await backend.get_revision_standing("re_0000000000000001")

        assert result.is_error

    @pytest.mark.parametrize("builder", list(_TAKES_AN_EXPRESSION))
    @pytest.mark.parametrize(
        "expression",
        ["$x) OR true //", "r.a OR 1=1", "", "a.b.c", "x}) DETACH DELETE (y", "$a.b", "r.a "],
    )
    def test_a_builder_takes_a_parameter_or_a_property_only(
        self, builder: str, expression: str
    ) -> None:
        with pytest.raises(ValueError, match="not a parameter or a property"):
            _TAKES_AN_EXPRESSION[builder](expression)

    @pytest.mark.parametrize("builder", list(_TAKES_AN_EXPRESSION))
    @pytest.mark.parametrize(
        "expression",
        [
            "$exercise_uid",
            "$turn_in_owner_uid",
            "turn_in_standing.entry_uid",
            "rests_on.uid",
            "r.original_exercise_uid",
        ],
    )
    def test_a_builder_takes_what_its_callers_pass(self, builder: str, expression: str) -> None:
        assert expression in _TAKES_AN_EXPRESSION[builder](expression)


class TestThePendingRevisionsOrder:
    def test_newest_first_with_a_tie_broken_before_the_cut_at_five(self) -> None:
        order = SUBMISSION_STATS_QUERY.index("ORDER BY datetime(re.created_at) DESC, re.uid DESC")
        cut = SUBMISSION_STATS_QUERY.index("[0..5] AS pending_revised_exercises")
        to_do = SUBMISSION_STATS_QUERY.index(f"{build_revision_state('re')} = 'to_do'")

        assert to_do < order < cut


async def _the_whole_queue(queue: _Queue, statuses: list[str] | None) -> None:
    await queue.get_review_queue_by_groups("user_teacher", statuses)


async def _one_students_entries(queue: _Queue, statuses: list[str] | None) -> None:
    await queue.get_review_queue_for_student_entries(
        "user_teacher", "user_student", ["ue_0000000000000001"], statuses
    )


#: the queue's two reads: every request the teacher holds, and one student's named entries
_QUEUE_READS = {"the whole queue": _the_whole_queue, "one student's entries": _one_students_entries}


class TestTheWaitingFilterIsTheWaitingRead:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("read", list(_QUEUE_READS))
    async def test_the_revision_requested_read_carries_it(self, read: str) -> None:
        queue = _Queue()

        await _QUEUE_READS[read](queue, [EntityStatus.REVISION_REQUESTED.value])

        assert _WAITING_FOR_A_REVISION in queue.statements[0]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("read", list(_QUEUE_READS))
    @pytest.mark.parametrize("statuses", [None, ["submitted"], ["submitted", "active"]])
    async def test_every_other_read_does_not(self, read: str, statuses: list[str] | None) -> None:
        queue = _Queue()

        await _QUEUE_READS[read](queue, statuses)

        assert "RevisedExercise" not in queue.statements[0]

    def test_an_entry_with_no_revision_still_waits(self) -> None:
        no_revision, open_revision = _WAITING_FOR_A_REVISION.split(" OR ", 1)

        assert no_revision.startswith("AND (NOT EXISTS {")
        assert "{submission_uid: entry.uid}" in no_revision
        assert open_revision.startswith("EXISTS {") and open_revision.endswith("= 'to_do' })")
