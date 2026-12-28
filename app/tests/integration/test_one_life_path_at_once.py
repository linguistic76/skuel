"""A learner has one life path, whatever two requests at once do: the statement.

The life path is one edge, ``(User)-[:ULTIMATE_PATH]->(LearningPath)``. One statement
moves it, ``LifePathBackend.designate_life_path``: it takes the user node's lock, deletes
the user's edges to every other path and merges the one to the path asked for. These
tests run it at once with itself and beside the writes that follow it, through the real
backend on the test container.

The driver here is the bare one, which sends nothing again: a statement the server ends
for a deadlock is a failed ``Result`` and fails the test. The app's driver, which sends
such a statement again, and the two doors are in
``tests/integration/routes/test_life_path_designation_doors.py``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.persistence.neo4j._learning_state_mixin import LOCK_LEARNER
from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from core.models.relationship_names import RelationshipName
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    seed_published_learning_path,
    seed_published_path_step,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from neo4j import AsyncDriver

    from adapters.persistence.neo4j.lifepath_backend import LifePathBackend
    from adapters.persistence.neo4j.user_backend import UserBackend
    from core.ports.query_types import LifePathDesignationRow

pytestmark = pytest.mark.asyncio(loop_scope="session")

USER = seed_user_uid("zzzonelifepath")
FIRST, SECOND, THIRD = (f"lp.zzzonelifepath.{name}" for name in ("first", "second", "third"))
STEP = "ps.zzzonelifepath.step"
ROUNDS = 25

HELD_AT = datetime.fromisoformat("2026-01-01T00:00:00+00:00")


def _stamp(request: int) -> datetime:
    """The date a round's request number ``request`` designates with."""
    return datetime.fromisoformat(f"2026-02-0{request + 1}T00:00:00+00:00")


async def _run(
    driver: AsyncDriver, query: str, **params: object
) -> list[dict[str, Any]]:  # boundary: raw rows
    async with driver.session() as session:
        result = await session.run(query, params)
        return [dict(row) async for row in result]


async def _held(driver: AsyncDriver) -> list[tuple[str, datetime]]:
    """Every life path the user holds: (the path's uid, the date on the edge)."""
    rows = await _run(
        driver,
        "MATCH (:User {uid: $user})-[r:ULTIMATE_PATH]->(p) "
        "RETURN p.uid AS path, r.designated_at AS at ORDER BY path",
        user=USER,
    )
    return [(row["path"], datetime.fromisoformat(row["at"])) for row in rows]


async def _hold(driver: AsyncDriver, *paths: str) -> None:
    """Leave the user holding exactly these paths, each dated ``HELD_AT``, with no snapshot
    and no enrolment: a write beside the designation has an edge to create again."""
    await _run(
        driver,
        "MATCH (:User {uid: $user})-[r:ULTIMATE_PATH|ALIGNMENT_SNAPSHOT|ENROLLED_IN]->() DELETE r",
        user=USER,
    )
    await _run(
        driver,
        "MATCH (u:User {uid: $user}) MATCH (p:LearningPath) WHERE p.uid IN $paths "
        "CREATE (u)-[:ULTIMATE_PATH {designated_at: $at}]->(p)",
        user=USER,
        paths=list(paths),
        at=HELD_AT.isoformat(),
    )


async def _wipe(driver: AsyncDriver) -> None:
    await _run(
        driver,
        "MATCH (n) WHERE n.uid IN $uids DETACH DELETE n",
        uids=[USER, FIRST, SECOND, THIRD, STEP],
    )


@pytest_asyncio.fixture(loop_scope="session")
async def graph(neo4j_driver: AsyncDriver) -> AsyncIterator[AsyncDriver]:
    await _wipe(neo4j_driver)
    await _run(neo4j_driver, "CREATE (:User {uid: $user, title: $user})", user=USER)
    for path in (FIRST, SECOND, THIRD):
        await seed_published_learning_path(neo4j_driver, path, path)
    await seed_published_path_step(neo4j_driver, STEP, STEP)
    yield neo4j_driver
    await _wipe(neo4j_driver)


@pytest.fixture
def backend(production_backends: dict[str, Any]) -> LifePathBackend:  # boundary: backends by name
    return production_backends["lifepath_backend"]


@pytest.fixture
def users(production_backends: dict[str, Any]) -> UserBackend:  # boundary: backends by name
    return production_backends["users_backend"]


def _answer(result: Result[LifePathDesignationRow | None]) -> tuple[str, datetime]:
    """What a designation answered: (the path, its date)."""
    assert result.is_ok, result
    row = result.value
    assert row is not None
    assert row["life_path_uid"] is not None and row["designated_at"] is not None, row
    return row["life_path_uid"], row["designated_at"]


# ---------------------------------------------------------------------------
# Designations at once
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("held", "asked"),
    [
        pytest.param((), (FIRST, SECOND), id="two paths, none held"),
        pytest.param((THIRD,), (FIRST, SECOND), id="two paths, a third held"),
        pytest.param((FIRST,), (FIRST, SECOND), id="two paths, one of them held"),
        pytest.param((), (FIRST, FIRST), id="one path twice, none held"),
        pytest.param((THIRD,), (FIRST, FIRST), id="one path twice, another held"),
        pytest.param((FIRST,), (FIRST, FIRST), id="one path twice, that path held"),
        pytest.param((), (FIRST, SECOND, THIRD, FIRST), id="three paths, one twice"),
    ],
)
async def test_designations_at_once_leave_one_life_path(
    graph: AsyncDriver, backend: LifePathBackend, held: tuple[str, ...], asked: tuple[str, ...]
) -> None:
    for round_number in range(ROUNDS):
        await _hold(graph, *held)

        answers = [
            _answer(result)
            for result in await asyncio.gather(
                *(
                    backend.designate_life_path(USER, path, _stamp(number).isoformat())
                    for number, path in enumerate(asked)
                )
            )
        ]

        assert [path for path, _ in answers] == list(asked), round_number
        left = await _held(graph)
        assert len(left) == 1, (round_number, left)
        # The answer is what its write left: the edge that stands is one of them, and
        # a path designated again answers the date it already had.
        assert left[0] in answers, (round_number, left, answers)
        if set(asked) == set(held):
            assert left == [(asked[0], HELD_AT)], round_number


async def _second_waits_for_first(
    graph: AsyncDriver, statement: str, params: dict[str, str]
) -> None:
    """Designate FIRST and hold its transaction open until SECOND's designation waits on
    a lock; then commit the first and let the second end."""

    async def designate_second() -> None:
        async with graph.session() as session:
            await (
                await session.run(
                    statement,
                    params | {"life_path_uid": SECOND, "designated_at": _stamp(1).isoformat()},
                )
            ).consume()

    async with graph.session() as session:
        first = await session.begin_transaction()
        await (
            await first.run(
                statement,
                params | {"life_path_uid": FIRST, "designated_at": _stamp(0).isoformat()},
            )
        ).consume()
        second = asyncio.ensure_future(designate_second())
        waiting = False
        for _ in range(200):
            rows = await _run(
                graph,
                "SHOW TRANSACTIONS YIELD currentQuery, status "
                "WHERE currentQuery CONTAINS 'MERGE (u)-[r:ULTIMATE_PATH]->(lp)' RETURN status",
            )
            waiting = any(str(row["status"]).startswith("Blocked") for row in rows)
            if waiting or second.done():
                break
            await asyncio.sleep(0.05)
        await first.commit()
        await second
    assert waiting, "the second designation never waited for the first"


async def _statement(backend: LifePathBackend) -> tuple[str, dict[str, str]]:
    """The text and parameters ``designate_life_path`` sends."""
    sent: dict[str, Any] = {}  # boundary: Cypher parameters

    async def record(
        query: str, params: dict[str, str], processor: Callable[..., object], operation: str
    ) -> Result[None]:
        sent.update(query=query, params=params)
        return Result.ok(None)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend._executor, "execute", record)
        await backend.designate_life_path(USER, FIRST, _stamp(0).isoformat())
    return sent["query"], sent["params"]


async def test_a_designation_that_waits_replaces_the_one_it_waited_for(
    graph: AsyncDriver, backend: LifePathBackend
) -> None:
    await _hold(graph)

    await _second_waits_for_first(graph, *await _statement(backend))

    assert await _held(graph) == [(SECOND, _stamp(1))]


async def test_without_the_users_lock_the_same_statement_leaves_two(
    graph: AsyncDriver, backend: LifePathBackend
) -> None:
    """The control: the statement less its lock has read the user's life paths before it
    waits, so it never sees the one the first designation left."""
    statement, params = await _statement(backend)
    assert statement.count(LOCK_LEARNER) == 1
    await _hold(graph)

    await _second_waits_for_first(graph, statement.replace(LOCK_LEARNER, "WITH u"), params)

    assert await _held(graph) == [(FIRST, _stamp(0)), (SECOND, _stamp(1))]


# ---------------------------------------------------------------------------
# One designation
# ---------------------------------------------------------------------------


async def test_designating_the_current_path_again_keeps_its_date(
    graph: AsyncDriver, backend: LifePathBackend
) -> None:
    await _hold(graph, FIRST)

    answer = _answer(await backend.designate_life_path(USER, FIRST, _stamp(1).isoformat()))

    assert answer == (FIRST, HELD_AT)
    assert await _held(graph) == [(FIRST, HELD_AT)]


@pytest.mark.parametrize(
    ("asked", "dated"),
    [
        pytest.param(THIRD, _stamp(1), id="a third path"),
        pytest.param(SECOND, HELD_AT, id="one of the two"),
    ],
)
async def test_a_learner_holding_two_life_paths_holds_one_after_the_next(
    graph: AsyncDriver, backend: LifePathBackend, asked: str, dated: datetime
) -> None:
    """Every edge to another path goes, however many there are; one of the two held,
    chosen again, keeps its date."""
    await _hold(graph, FIRST, SECOND)
    assert len(await _held(graph)) == 2

    answer = _answer(await backend.designate_life_path(USER, asked, _stamp(1).isoformat()))

    assert answer == (asked, dated)
    assert await _held(graph) == [(asked, dated)]


@pytest.mark.parametrize(
    ("user", "path"),
    [
        pytest.param(USER, "lp.zzzonelifepath.absent", id="no such path"),
        pytest.param(USER, STEP, id="a step, not a path"),
        pytest.param(seed_user_uid("zzzonelifepathabsent"), FIRST, id="no such user"),
    ],
)
async def test_a_designation_that_names_no_path_or_no_user_leaves_the_life_path_standing(
    graph: AsyncDriver, backend: LifePathBackend, user: str, path: str
) -> None:
    await _hold(graph, SECOND)

    answer = await backend.designate_life_path(user, path, _stamp(1).isoformat())

    assert answer.is_ok and answer.value is None, answer
    assert await _held(graph) == [(SECOND, HELD_AT)]


# ---------------------------------------------------------------------------
# The writes that follow a designation, beside another one
# ---------------------------------------------------------------------------


async def _score(
    backend: LifePathBackend, path: str
) -> Result[list[dict[str, Any]]]:  # boundary: rows
    return await backend.update_alignment_score(
        {
            "user_uid": USER,
            "life_path_uid": path,
            "alignment_score": 0.4,
            "alignment_level": "exploring",
        }
    )


async def test_a_designation_beside_the_scores_two_writes_ends_neither(
    graph: AsyncDriver, backend: LifePathBackend
) -> None:
    """The score and the day's snapshot of one request, at once with another request's
    designation. The snapshot merges an edge between the same two nodes the designation
    locks: without the user's lock first, the server ends one of the pair."""
    for round_number in range(ROUNDS * 2):
        await _hold(graph, FIRST)
        designation, snapshot, score = await asyncio.gather(
            backend.designate_life_path(USER, SECOND, _stamp(1).isoformat()),
            backend.record_alignment_snapshot(USER, FIRST, 0.4),
            _score(backend, FIRST),
        )
        assert _answer(designation) == (SECOND, _stamp(1)), round_number
        assert snapshot.is_ok, (round_number, snapshot)
        assert score.is_ok, (round_number, score)
        assert await _held(graph) == [(SECOND, _stamp(1))], round_number


async def test_a_designation_beside_an_enrolment_in_its_path_ends_neither(
    graph: AsyncDriver, backend: LifePathBackend, users: UserBackend
) -> None:
    """An enrolment merges an edge between the same two nodes too: without the user's lock
    first, the server ends it."""
    for round_number in range(ROUNDS * 2):
        await _hold(graph, FIRST)
        designation, enrolment = await asyncio.gather(
            backend.designate_life_path(USER, SECOND, _stamp(1).isoformat()),
            users.enroll_in_learning_path(USER, SECOND),
        )
        assert _answer(designation) == (SECOND, _stamp(1)), round_number
        assert enrolment.is_ok, (round_number, enrolment)
        assert enrolment.value is True, round_number
        assert await _held(graph) == [(SECOND, _stamp(1))], round_number


async def test_a_score_is_stored_on_the_path_it_was_computed_for_and_no_other(
    graph: AsyncDriver, backend: LifePathBackend
) -> None:
    await _hold(graph, SECOND)

    assert (await _score(backend, FIRST)).value == []
    assert (await backend.record_alignment_snapshot(USER, FIRST, 0.4)).value == []
    unscored = await _run(
        graph,
        "MATCH (:User {uid: $user})-[r:ULTIMATE_PATH|ALIGNMENT_SNAPSHOT]->(p) "
        "RETURN type(r) AS type, p.uid AS path, r.alignment_score AS score",
        user=USER,
    )
    assert unscored == [{"type": "ULTIMATE_PATH", "path": SECOND, "score": None}]

    assert (await _score(backend, SECOND)).value == [{"score": 0.4}]
    assert len((await backend.record_alignment_snapshot(USER, SECOND, 0.4)).value) == 1


# ---------------------------------------------------------------------------
# No other writer can be handed the type
# ---------------------------------------------------------------------------

# (source, target): the edge as the life path is written, and its reverse.
BOTH_WAYS = [
    pytest.param(USER, FIRST, id="user to path"),
    pytest.param(FIRST, USER, id="path to user"),
]


async def _every_edge(driver: AsyncDriver) -> list[dict[str, Any]]:  # boundary: raw rows
    return await _run(
        driver,
        "MATCH (a)-[:ULTIMATE_PATH]->(b) WHERE $user IN [a.uid, b.uid] "
        "RETURN a.uid AS a, b.uid AS b",
        user=USER,
    )


@pytest.mark.parametrize(("source", "target"), BOTH_WAYS)
async def test_the_writer_of_an_edge_with_properties_refuses_the_type(
    graph: AsyncDriver,
    production_backends: dict[str, Any],  # boundary: backends by name
    source: str,
    target: str,
) -> None:
    refused = await production_backends["lp_backend"].create_relationship_with_properties(
        entity_uid=source,
        target_uid=target,
        relationship_type=RelationshipName.ULTIMATE_PATH,
        direction="outgoing",
        edge_properties={},
    )

    assert refused.is_error, refused
    assert await _every_edge(graph) == []


@pytest.mark.parametrize(("source", "target"), BOTH_WAYS)
async def test_the_executors_batch_refuses_the_type(
    graph: AsyncDriver, source: str, target: str
) -> None:
    with pytest.raises(ValueError, match="ULTIMATE_PATH is written only by"):
        await Neo4jQueryExecutor(graph).create_relationships_batch(
            [(source, target, RelationshipName.ULTIMATE_PATH.value, None)]
        )

    assert await _every_edge(graph) == []
