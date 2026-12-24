"""Three context fields about learning, written from what the builds read.

    recently_mastered_uids      the Kus of ``mastered_knowledge_uids`` whose mastery is
                                dated inside the rich build's window (rich build)
    completed_path_uids         the enrolled paths whose enrollment is marked completed
    current_learning_path_uid   the enrolled, uncompleted path holding the step most
                                recently put in progress; with none, the most recently
                                enrolled

The standard build and the rich build hand the populator the same enrollment row
(``EnrollmentRow``) and the same held-step row (``CurrentPathStepItem``); each path
test runs through both builders, over a faked executor. The current-path rule itself is
``core/models/pathways/enrollment.py``'s, tabled in
``tests/unit/models/test_enrollment_standing.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import time_machine

from adapters.persistence.neo4j import user_context_queries
from core.models.user.user import User
from core.services.user import UserContext
from core.services.user.user_context_populator import UserContextPopulator
from core.services.user_service import UserService
from core.services.user_stats_types import _compute_domain_stats_from_context
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from core.ports.query_types import CurrentPathStepItem, EnrollmentRow, KnowledgeEdgeRow

    Build = Callable[
        [list[EnrollmentRow], Result[list[CurrentPathStepItem]]], Awaitable[UserContext]
    ]

NOW = datetime(2027, 1, 6, 20, 0, tzinfo=UTC)
DAY = timedelta(days=1)
USER = "user_learning_fields"


def _enrolled(uid: str, days_ago: float, status: str | None = "active") -> EnrollmentRow:
    return {"uid": uid, "status": status, "enrolled_at": NOW - days_ago * DAY}


def _held(uid: str, days_ago: float, *path_uids: str) -> CurrentPathStepItem:
    return {
        "uid": uid,
        "title": uid,
        "started_at": NOW - days_ago * DAY,
        "path_uids": list(path_uids),
    }


def _service(
    *,
    consolidated: dict[str, Any],  # boundary: the standard statement's reply
    uids: dict[str, Any],  # boundary: the rich statements' merged uids map
    steps: Result[list[CurrentPathStepItem]],
) -> UserService:
    """A UserService whose builder reads a faked executor: the two statements' replies
    and the held steps as given, every other read beside them empty or failed."""
    executor = MagicMock()
    executor.execute_consolidated_query = AsyncMock(return_value=Result.ok(consolidated))
    executor.execute_mega_query = AsyncMock(
        return_value=Result.ok({"uids": uids, "entities": {}, "rich": {}})
    )
    executor.fetch_current_path_steps = AsyncMock(return_value=steps)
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
        return_value=Result.ok(User(uid=USER, title=USER, email="l@test.local"))
    )
    return UserService(user_repo=repo, query_executor=executor)


async def _standard(
    enrollments: list[EnrollmentRow], steps: Result[list[CurrentPathStepItem]]
) -> UserContext:
    service = _service(
        consolidated={
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": [], "pace": []},
            "knowledge": {
                "enrolled_path_uids": [row["uid"] for row in enrollments],
                "enrollments": enrollments,
            },
        },
        uids={},
        steps=steps,
    )
    assert service.context_builder is not None
    built = await service.context_builder.build(USER)
    assert built.is_ok, built
    return built.value


async def _rich(
    enrollments: list[EnrollmentRow], steps: Result[list[CurrentPathStepItem]]
) -> UserContext:
    service = _service(
        consolidated={},
        uids={
            "enrolled_path_uids": [row["uid"] for row in enrollments],
            "enrollments": enrollments,
            "goal_progress": [],
            "habit_adherence": [],
        },
        steps=steps,
    )
    assert service.context_builder is not None
    built = await service.context_builder.build_rich(USER)
    assert built.is_ok, built
    return built.value


BOTH_BUILDS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])


# --------------------------------------------------------------------------------------
# completed_path_uids and current_learning_path_uid, through both builders
# --------------------------------------------------------------------------------------


@BOTH_BUILDS
async def test_completed_is_every_enrollment_marked_completed(build: Build) -> None:
    enrollments = [
        _enrolled("lp.a", 60),
        _enrolled("lp.c", 45, "completed"),
        _enrolled("lp.none", 30, None),
        _enrolled("lp.e", 10, "completed"),
    ]

    context = await build(enrollments, Result.ok([]))

    assert context.completed_path_uids == {"lp.c", "lp.e"}
    # a completed enrollment is still an enrollment
    assert context.enrolled_path_uids == ["lp.a", "lp.c", "lp.none", "lp.e"]


@BOTH_BUILDS
async def test_the_current_path_holds_the_step_most_recently_put_in_progress(
    build: Build,
) -> None:
    # lp.d is the most recently enrolled; the held steps are in lp.a and lp.b
    enrollments = [_enrolled("lp.a", 60), _enrolled("lp.b", 50), _enrolled("lp.d", 40)]
    steps = [_held("ps.early", 30, "lp.b"), _held("ps.late", 10, "lp.a")]

    context = await build(enrollments, Result.ok(steps))

    assert context.current_learning_path_uid == "lp.a"
    assert context.current_ps_uids == {"ps.early", "ps.late"}


@BOTH_BUILDS
async def test_with_no_held_step_in_an_open_path_the_most_recently_enrolled(
    build: Build,
) -> None:
    enrollments = [_enrolled("lp.s", 40), _enrolled("lp.t", 5), _enrolled("lp.u", 2, "completed")]
    steps = [_held("ps.free", 1), _held("ps.done", 1, "lp.u")]

    context = await build(enrollments, Result.ok(steps))

    assert context.current_learning_path_uid == "lp.t"
    assert context.completed_path_uids == {"lp.u"}


@BOTH_BUILDS
async def test_no_enrollment_leaves_both_at_their_defaults(build: Build) -> None:
    context = await build([], Result.ok([_held("ps.free", 1, "lp.a")]))

    assert context.completed_path_uids == set()
    assert context.current_learning_path_uid is None


@BOTH_BUILDS
async def test_a_step_read_that_failed_leaves_the_most_recently_enrolled(build: Build) -> None:
    # the context holds no step in progress, and the current path follows what it holds
    enrollments = [_enrolled("lp.a", 60), _enrolled("lp.d", 40)]

    context = await build(enrollments, Result.fail(Errors.system(message="the read failed")))

    assert context.current_path_steps == []
    assert context.current_learning_path_uid == "lp.d"


async def test_a_reply_with_no_enrollment_rows_reads_as_no_enrollment() -> None:
    # the rich build's unknown-user reply holds no uids; a standard reply with no
    # knowledge section holds no enrollment either
    service = _service(
        consolidated={
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": [], "pace": []},
        },
        uids={},
        steps=Result.ok([_held("ps.free", 1, "lp.a")]),
    )
    assert service.context_builder is not None
    for built in (
        await service.context_builder.build(USER),
        await service.context_builder.build_rich(USER),
    ):
        assert built.is_ok, built
        assert built.value.completed_path_uids == set()
        assert built.value.current_learning_path_uid is None


# --------------------------------------------------------------------------------------
# recently_mastered_uids (rich build)
# --------------------------------------------------------------------------------------


def _mastery(
    uid: str, score: float, days_ago: float | None, edge: str = "MASTERED"
) -> KnowledgeEdgeRow:
    """A knowledge row as the rich build's knowledge statement projects it."""
    return {
        "uid": uid,
        "edge": edge,
        "score": score,
        "mastered_at": None if days_ago is None else NOW - days_ago * DAY,
        "confidence": 1.0,
    }


KNOWLEDGE = [
    _mastery("ku.high_recent", 0.95, 5),
    _mastery("ku.high_ten", 0.8, 10),
    _mastery("ku.high_old", 0.95, 45),
    _mastery("ku.high_undated", 0.9, None),
    _mastery("ku.low_twenty", 0.4, 20),
    _mastery("ku.studied_recent", 0.9, 5, edge="IN_PROGRESS"),
]


async def _rich_with_knowledge(window: str = "30d") -> UserContext:
    service = _service(
        consolidated={},
        uids={"knowledge_mastery": KNOWLEDGE, "goal_progress": [], "habit_adherence": []},
        steps=Result.ok([]),
    )
    assert service.context_builder is not None
    with time_machine.travel(NOW, tick=False):
        built = await service.context_builder.build_rich(USER, window=window)
    assert built.is_ok, built
    return built.value


async def test_recently_mastered_is_the_mastered_set_dated_inside_the_window() -> None:
    context = await _rich_with_knowledge()

    assert context.mastered_knowledge_uids == {
        "ku.high_recent",
        "ku.high_ten",
        "ku.high_old",
        "ku.high_undated",
        "ku.low_twenty",
    }
    # stamped in the window and not in the mastered set: not recently mastered
    assert context.mastery_timestamps["ku.studied_recent"] == NOW - 5 * DAY
    assert context.recently_mastered_uids == {"ku.high_recent", "ku.high_ten", "ku.low_twenty"}


async def test_the_window_is_the_one_the_rich_build_was_asked_for() -> None:
    assert (await _rich_with_knowledge("7d")).recently_mastered_uids == {"ku.high_recent"}
    assert (await _rich_with_knowledge("14d")).recently_mastered_uids == {
        "ku.high_recent",
        "ku.high_ten",
    }
    assert (await _rich_with_knowledge("90d")).recently_mastered_uids == {
        "ku.high_recent",
        "ku.high_ten",
        "ku.high_old",
        "ku.low_twenty",
    }


async def test_the_standard_build_writes_no_recently_mastered() -> None:
    service = _service(
        consolidated={
            "habits": {"active_uids": [], "habit_streaks": {}, "adherence": []},
            "goals": {"active_uids": [], "pace": []},
            "knowledge": {
                "knowledge_edges": [("ku.high_recent", "MASTERED")],
                "knowledge_mastery": {"ku.high_recent": 0.95},
            },
        },
        uids={},
        steps=Result.ok([]),
    )
    assert service.context_builder is not None

    built = await service.context_builder.build(USER)

    assert built.is_ok, built
    assert built.value.mastered_knowledge_uids == {"ku.high_recent"}
    assert built.value.recently_mastered_uids == set()


def _context_holding(
    mastered: set[str],
    stamps: dict[str, Any],  # boundary: a stamp in any shape it is stored in
) -> UserContext:
    context = UserContext(user_uid=USER)
    context.mastered_knowledge_uids = mastered
    context.mastery_timestamps = stamps
    return context


def test_recently_mastered_follows_the_mastered_set_as_the_context_holds_it() -> None:
    # the scores say the opposite of the set: the set decides
    context = _context_holding(
        {"ku.in_the_set"},
        {"ku.in_the_set": NOW - 5 * DAY, "ku.not_in_the_set": NOW - 5 * DAY},
    )
    context.knowledge_mastery = {"ku.in_the_set": 0.4, "ku.not_in_the_set": 0.95}

    UserContextPopulator().populate_recently_mastered(context, NOW - 30 * DAY)

    assert context.recently_mastered_uids == {"ku.in_the_set"}


def test_the_instant_the_window_opens_is_inside_it() -> None:
    opens = NOW - 30 * DAY
    context = _context_holding(
        {"ku.at", "ku.before", "ku.after"},
        {
            "ku.at": opens,
            "ku.before": opens - timedelta(microseconds=1),
            "ku.after": opens + timedelta(microseconds=1),
        },
    )

    UserContextPopulator().populate_recently_mastered(context, opens)

    assert context.recently_mastered_uids == {"ku.at", "ku.after"}


def test_a_stamp_is_read_in_whatever_shape_it_is_stored() -> None:
    context = _context_holding(
        {"ku.text", "ku.text_old", "ku.unreadable", "ku.none"},
        {
            "ku.text": (NOW - 5 * DAY).isoformat(),
            "ku.text_old": (NOW - 45 * DAY).isoformat(),
            "ku.unreadable": "not a stamp",
            "ku.none": None,
        },
    )

    UserContextPopulator().populate_recently_mastered(context, NOW - 30 * DAY)

    assert context.recently_mastered_uids == {"ku.text"}


def test_a_second_write_replaces_the_first() -> None:
    context = _context_holding({"ku.a"}, {"ku.a": NOW - 5 * DAY})
    populator = UserContextPopulator()
    populator.populate_recently_mastered(context, NOW - 30 * DAY)
    assert context.recently_mastered_uids == {"ku.a"}

    populator.populate_recently_mastered(context, NOW - 2 * DAY)

    assert context.recently_mastered_uids == set()


# --------------------------------------------------------------------------------------
# The statements
# --------------------------------------------------------------------------------------


def test_both_builds_statements_project_the_one_enrollment_row() -> None:
    fields = user_context_queries._ENROLLMENT_FIELDS
    assert fields == "uid: lp.uid, status: enrolled.status, enrolled_at: enrolled.enrolled_at"
    for statement in (
        user_context_queries.CONSOLIDATED_QUERY,
        user_context_queries.CURRICULUM_QUERY,
    ):
        assert statement.count("{" + fields + "}") == 1
        assert user_context_queries._ENROLLMENT_FIELDS_TOKEN not in statement
    others = [
        text
        for _, text in user_context_queries.RICH_CONTEXT_STATEMENTS
        if text is not user_context_queries.CURRICULUM_QUERY
    ]
    assert len(others) == len(user_context_queries.RICH_CONTEXT_STATEMENTS) - 1
    assert not any(fields in text for text in others)


def test_the_rich_statement_gives_an_owned_path_no_enrollment_row() -> None:
    # the rich statement matches the paths a user owns too; only an enrollment has a row
    assert (
        "collect(CASE WHEN type(enrolled) = 'ENROLLED_IN' THEN {"
        + user_context_queries._ENROLLMENT_FIELDS
        + "} END) as enrollments"
    ) in user_context_queries.CURRICULUM_QUERY


# --------------------------------------------------------------------------------------
# The profile hub's count
# --------------------------------------------------------------------------------------


def test_the_profile_hub_counts_the_completed_paths() -> None:
    context = UserContext(user_uid=USER)
    context.enrolled_path_uids = ["lp.a", "lp.b", "lp.c"]
    context.completed_path_uids = {"lp.b", "lp.c"}

    assert _compute_domain_stats_from_context(context).learning.paths_completed == 2


def test_the_profile_hub_counts_no_completed_path_for_a_learner_with_none() -> None:
    stats = _compute_domain_stats_from_context(UserContext(user_uid=USER))

    assert stats.learning.paths_completed == 0
