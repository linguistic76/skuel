"""Mastered and in progress mean the edge, at both depths of the user context.

    mastered_knowledge_uids      the Kus the user holds a ``MASTERED`` edge to
    in_progress_knowledge_uids   the Kus the user holds an ``IN_PROGRESS`` edge to and no
                                 ``MASTERED`` edge

The score says how well, never whether: a ``MASTERED`` edge scored 0.4 is mastered, an
``IN_PROGRESS`` edge scored 0.9 is in progress. A Ku holding both edges is mastered and
only mastered, and its score, date and confidence on the rich context are the
``MASTERED`` edge's whatever order the rows arrive in. The rule is
``core/models/pathways/knowledge_standing.py``'s, tabled in
``tests/unit/models/test_knowledge_standing.py``; here it runs through both builders
over a faked executor, and through the readers that hand the mastered set on: the two
path-step reads behind "learn next" and the daily plan's learning slot, the Ku
substance result's ``mastery_level``, and the two counts of the activity snapshot an
admin reads.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import time_machine

from core.models.ku.ku import Ku
from core.models.user.user import User
from core.services.ku.ku_intelligence_service import KuIntelligenceService
from core.services.ps.ps_context_service import PsContextService
from core.services.report.activity_report_service import ActivityReportService
from core.services.user import UserContext
from core.services.user_service import UserService
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from core.ports.query_types import KnowledgeEdgeRow

NOW = datetime(2027, 1, 6, 20, 0, tzinfo=UTC)
DAY = timedelta(days=1)
USER = "user_one_meaning"
MASTERED = "MASTERED"
IN_PROGRESS = "IN_PROGRESS"


def _row(
    uid: str,
    edge: str,
    score: float,
    days_ago: float | None = None,
    confidence: float = 1.0,
) -> KnowledgeEdgeRow:
    """A knowledge row as the rich build's knowledge statement projects it."""
    return {
        "uid": uid,
        "edge": edge,
        "score": score,
        "mastered_at": None if days_ago is None else NOW - days_ago * DAY,
        "confidence": confidence,
    }


# One row per case only one line of the rule decides.
ROWS: list[KnowledgeEdgeRow] = [
    _row("ku.mastered_low", MASTERED, 0.4, 3, 0.6),
    _row("ku.mastered_high", MASTERED, 0.95, 4),
    # an edge holding no score projects the statement's default
    _row("ku.mastered_unscored", MASTERED, 1.0),
    _row("ku.studied_high", IN_PROGRESS, 0.9),
    _row("ku.studied_low", IN_PROGRESS, 0.1),
    # both edges: the in-progress row carries the higher score and its own stamp
    _row("ku.both", IN_PROGRESS, 0.9, 9, 0.2),
    _row("ku.both", MASTERED, 0.7, 2, 0.5),
    # both edges, the mastered one undated
    _row("ku.both_undated", MASTERED, 0.7),
    _row("ku.both_undated", IN_PROGRESS, 0.3, 9),
]
MASTERED_KUS = {
    "ku.mastered_low",
    "ku.mastered_high",
    "ku.mastered_unscored",
    "ku.both",
    "ku.both_undated",
}
IN_PROGRESS_KUS = {"ku.studied_high", "ku.studied_low"}
ORDERS = pytest.mark.parametrize(
    "rows", [ROWS, list(reversed(ROWS))], ids=["as-listed", "reversed"]
)


def _service(
    *,
    consolidated: dict[str, Any],  # boundary: the standard statement's reply
    uids: dict[str, Any],  # boundary: the rich statements' merged uids map
) -> UserService:
    """A UserService whose builder reads a faked executor: the two statements' replies
    as given, every other read beside them empty or failed."""
    executor = MagicMock()
    executor.execute_consolidated_query = AsyncMock(return_value=Result.ok(consolidated))
    executor.execute_mega_query = AsyncMock(
        return_value=Result.ok({"uids": uids, "entities": {}, "rich": {}})
    )
    executor.fetch_current_path_steps = AsyncMock(return_value=Result.ok([]))
    executor.fetch_mastered_path_steps = AsyncMock(
        return_value=Result.fail(Errors.system(message="not in this test"))
    )
    executor.fetch_user_groups = AsyncMock(
        return_value=Result.fail(Errors.system(message="not in this test"))
    )
    executor.fetch_submission_stats = AsyncMock(return_value=Result.ok({}))
    executor.fetch_entry_knowledge_applied = AsyncMock(return_value=Result.ok([]))
    repo = MagicMock()
    repo.get_user_by_uid = AsyncMock(
        return_value=Result.ok(User(uid=USER, title=USER, email="m@test.local"))
    )
    return UserService(user_repo=repo, query_executor=executor)


async def _rich(rows: list[KnowledgeEdgeRow]) -> UserContext:
    service = _service(
        consolidated={},
        uids={"knowledge_mastery": rows, "goal_progress": [], "habit_adherence": []},
    )
    assert service.context_builder is not None
    with time_machine.travel(NOW, tick=False):
        built = await service.context_builder.build_rich(USER)
    assert built.is_ok, built
    return built.value


async def _standard(rows: list[KnowledgeEdgeRow]) -> UserContext:
    """The standard build, handed what its executor makes of the same edges: one
    ``(uid, edge)`` pair per edge, and the mastered edges' scores."""
    service = _service(
        consolidated={
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": [], "pace": []},
            "knowledge": {
                "knowledge_edges": [(row["uid"], row["edge"]) for row in rows],
                "knowledge_mastery": {
                    row["uid"]: row["score"] for row in rows if row["edge"] == MASTERED
                },
            },
        },
        uids={},
    )
    assert service.context_builder is not None
    built = await service.context_builder.build(USER)
    assert built.is_ok, built
    return built.value


BOTH_BUILDS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])


# --------------------------------------------------------------------------------------
# the two sets, at both depths
# --------------------------------------------------------------------------------------


@BOTH_BUILDS
@ORDERS
async def test_mastered_is_the_mastered_edge_whatever_its_score(
    build: Any,  # boundary: one of the two build helpers
    rows: list[KnowledgeEdgeRow],
) -> None:
    context = await build(rows)

    assert context.mastered_knowledge_uids == MASTERED_KUS


@BOTH_BUILDS
@ORDERS
async def test_in_progress_is_the_in_progress_edge_with_no_mastered_edge(
    build: Any,  # boundary: one of the two build helpers
    rows: list[KnowledgeEdgeRow],
) -> None:
    context = await build(rows)

    assert context.in_progress_knowledge_uids == IN_PROGRESS_KUS
    assert context.mastered_knowledge_uids & context.in_progress_knowledge_uids == set()


@ORDERS
async def test_the_two_depths_hold_the_same_two_sets(rows: list[KnowledgeEdgeRow]) -> None:
    standard, rich = await _standard(rows), await _rich(rows)

    assert standard.mastered_knowledge_uids == rich.mastered_knowledge_uids
    assert standard.in_progress_knowledge_uids == rich.in_progress_knowledge_uids


@BOTH_BUILDS
async def test_no_knowledge_edge_is_two_empty_sets(
    build: Any,  # boundary: one of the two build helpers
) -> None:
    context = await build([])

    assert context.mastered_knowledge_uids == set()
    assert context.in_progress_knowledge_uids == set()
    assert context.knowledge_mastery == {}


async def test_a_reply_with_no_knowledge_section_is_two_empty_sets() -> None:
    service = _service(
        consolidated={
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": [], "pace": []},
        },
        uids={},
    )
    assert service.context_builder is not None
    for built in (
        await service.context_builder.build(USER),
        await service.context_builder.build_rich(USER),
    ):
        assert built.is_ok, built
        assert built.value.mastered_knowledge_uids == set()
        assert built.value.in_progress_knowledge_uids == set()


# --------------------------------------------------------------------------------------
# how well: the score, the date and the confidence (rich build)
# --------------------------------------------------------------------------------------


@ORDERS
async def test_the_score_map_holds_each_ku_once_a_both_edge_ku_by_its_mastered_edge(
    rows: list[KnowledgeEdgeRow],
) -> None:
    context = await _rich(rows)

    assert context.knowledge_mastery == {
        "ku.mastered_low": 0.4,
        "ku.mastered_high": 0.95,
        "ku.mastered_unscored": 1.0,
        "ku.studied_high": 0.9,
        "ku.studied_low": 0.1,
        "ku.both": 0.7,
        "ku.both_undated": 0.7,
    }


@ORDERS
async def test_the_date_and_the_confidence_are_the_mastered_edges(
    rows: list[KnowledgeEdgeRow],
) -> None:
    context = await _rich(rows)

    assert context.mastery_timestamps == {
        "ku.mastered_low": NOW - 3 * DAY,
        "ku.mastered_high": NOW - 4 * DAY,
        "ku.both": NOW - 2 * DAY,
    }
    assert context.mastery_confidence_scores["ku.both"] == 0.5
    assert context.mastery_confidence_scores["ku.mastered_low"] == 0.6
    # mastered by the edge, so recently mastered by its date, at any score
    assert context.recently_mastered_uids == {"ku.mastered_low", "ku.mastered_high", "ku.both"}


@ORDERS
async def test_the_standard_score_map_holds_the_mastered_kus(
    rows: list[KnowledgeEdgeRow],
) -> None:
    context = await _standard(rows)

    assert set(context.knowledge_mastery) == MASTERED_KUS


async def test_a_row_naming_no_edge_is_a_reply_out_of_shape() -> None:
    row = dict(_row("ku.x", MASTERED, 0.9))
    del row["edge"]
    service = _service(
        consolidated={},
        uids={"knowledge_mastery": [row], "goal_progress": [], "habit_adherence": []},
    )
    assert service.context_builder is not None

    built = await service.context_builder.build_rich(USER)

    assert built.is_error
    assert "edge" in str(built.expect_error())


# --------------------------------------------------------------------------------------
# the readers that hand the mastered set on
# --------------------------------------------------------------------------------------


def _context() -> UserContext:
    """Scores that say the opposite of the sets: the sets decide."""
    context = UserContext(user_uid=USER)
    context.mastered_knowledge_uids = {"ku.z_mastered_low", "ku.a_mastered"}
    context.in_progress_knowledge_uids = {"ku.studied_high", "ku.studied_low"}
    context.knowledge_mastery = {
        "ku.z_mastered_low": 0.4,
        "ku.a_mastered": 0.95,
        "ku.studied_high": 0.9,
        "ku.studied_low": 0.2,
    }
    context.active_goal_uids = ["goal_one"]
    return context


async def test_ready_to_learn_leaves_out_the_mastered_set_and_offers_what_is_in_progress() -> None:
    repo = MagicMock()
    repo.find_ready_to_learn = AsyncMock(return_value=Result.ok([]))

    result = await PsContextService(repo).get_ready_to_learn_for_user(_context(), limit=7)

    assert result.is_ok, result
    repo.find_ready_to_learn.assert_awaited_once_with(
        ["ku.a_mastered", "ku.z_mastered_low"], None, 7
    )


async def test_learning_gaps_count_a_goals_knowledge_met_by_the_mastered_set() -> None:
    repo = MagicMock()
    repo.find_learning_gaps = AsyncMock(return_value=Result.ok([]))

    result = await PsContextService(repo).get_learning_gaps_for_user(_context(), limit=7)

    assert result.is_ok, result
    repo.find_learning_gaps.assert_awaited_once_with(
        ["goal_one"], ["ku.a_mastered", "ku.z_mastered_low"], 7
    )


@pytest.mark.parametrize(
    ("ku_uid", "level"),
    [
        ("ku.z_mastered_low", "mastered"),
        ("ku.a_mastered", "mastered"),
        ("ku.studied_high", "in_progress"),
        ("ku.studied_low", "in_progress"),
        ("ku.untouched", "unstarted"),
    ],
)
async def test_the_substance_result_says_where_the_learner_stands_by_the_sets(
    ku_uid: str, level: str
) -> None:
    backend = MagicMock()
    backend.get = AsyncMock(return_value=Result.ok(Ku(uid=ku_uid, title="A unit")))

    result = await KuIntelligenceService(backend).calculate_user_substance(ku_uid, _context())

    assert result.is_ok, result
    assert result.value["mastery_level"] == level


async def test_the_activity_snapshot_counts_the_two_sets_not_a_cut_of_the_score() -> None:
    context = _context()
    context.mastered_knowledge_uids.add("ku.mastered_mid")
    context.knowledge_mastery["ku.mastered_mid"] = 0.5
    service = ActivityReportService(
        backend=MagicMock(),
        context_builder=MagicMock(),
        event_bus=None,
        sharing_service=MagicMock(),
    )

    result = await service.create_snapshot(context, domains=["knowledge"])

    assert result.is_ok, result
    knowledge = result.value["domains"]["knowledge"]
    assert (knowledge["mastered_count"], knowledge["in_progress_count"]) == (3, 2)
    assert {
        item["title"]: item["score"] for item in knowledge["items"]
    } == context.knowledge_mastery
