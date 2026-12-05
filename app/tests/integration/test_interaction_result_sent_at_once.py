"""An interaction's result sent twice at once for one entry: the second reads what the first committed
=====================================================================================================

An Interaction records a learner's turn-in, and its ``result_status`` moves forward only: pending,
shared with teacher, report generated, completed; or failed, before a report exists
(``InteractionResult.allowed_from()``). ``InteractionService.record_result`` moves it, called by five
event handlers and by the turn-in itself, and two of them can be handled at once for one entry: an
AI report and a teacher's report, say. The statement reads the record's status under the record's
write lock, from the record matched again by uid after the lock, so of two transitions sent at once
the second waits for the first to commit, reads the status the first wrote, and is decided as a
second transition sent after it is: the record never moves backwards, and each call answers what it
answers when the two arrive one after the other.

"At once" is made, not hoped for. The first transition's statement runs in a write transaction held
open; the second is sent, and the test waits until the server shows the second's statement waiting
on a lock (``SHOW TRANSACTIONS``: ``Blocked``); then the first commits. A pair whose second never
waits fails the test: it was not at once. Each pair has its control: the same two transitions sent
one after the other, on a fresh record at the same status. The pairs are every two transitions that
can both apply from one status, the same one twice included, in both orders. No statement of a pair
may be sent again (``SENT_AGAIN``): a pair the driver resent is not the pair the test made.

The graph is the app's, with the app's schema: the second match seeks the record by the uid
constraint. The statement's plan is pinned first, before the pairs add their records: no operator
before the one that takes the record's lock reads its status, and what runs under the lock reads no
more when the graph holds more records.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from neo4j import WRITE_ACCESS
from structlog.testing import capture_logs

from adapters.persistence.neo4j.timed_driver import SENT_AGAIN
from core.models.enums.entity_enums import EntityType
from core.models.enums.interaction_enums import InteractionResult, InteractionType
from core.models.interaction.interaction import Interaction
from core.utils.result_simplified import Result
from core.utils.uid_generator import UIDGenerator
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import wipe
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import run

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp
    from core.services.interaction.interaction_service import InteractionService

pytestmark = [NEEDS_THE_APP]

#: A statement's parameters and rows, as the backend's ``execute_query`` takes and answers them.
type _Params = dict[str, Any]  # boundary: Cypher parameters, any value the driver takes
type _Rows = list[dict[str, Any]]  # boundary: Cypher rows, any value the driver answers

MARK = "zzresultonce"
OWNER = seed_user_uid("interaction_result_once")
#: A phrase only the transition's statement holds.
STATEMENT = "transitioned"
#: The records the plan pins add, to see what the statement reads for more of them.
_MORE = 200

R = InteractionResult
#: status -> the transitions that bring a fresh record to it, in order
_PATH: dict[InteractionResult, tuple[InteractionResult, ...]] = {
    R.PENDING: (),
    R.SHARED_WITH_TEACHER: (R.SHARED_WITH_TEACHER,),
    R.REPORT_GENERATED: (R.SHARED_WITH_TEACHER, R.REPORT_GENERATED),
}


@dataclass(frozen=True)
class _Graph:
    driver: AsyncDriver
    service: InteractionService


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def graph(skuel_app: FastHTMLApp) -> AsyncIterator[_Graph]:
    """The app's graph and its composed ``InteractionService``; every record the module writes
    is owned by ``OWNER`` and removed with it."""
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    service = services.interaction_service
    assert service is not None, "the app composes no InteractionService"
    await wipe(driver, OWNER, MARK)
    await run(driver, "MERGE (u:User {uid: $uid}) SET u.title = $uid", uid=OWNER)
    yield _Graph(driver, service)
    await wipe(driver, OWNER, MARK)


async def _record(g: _Graph, status: InteractionResult) -> str:
    """A fresh Interaction recording a fresh entry, brought to ``status``; the entry's uid."""
    entry = UIDGenerator.generate_random_uid("ue")
    made = await g.service.backend.create(
        Interaction(
            uid=UIDGenerator.generate_random_uid("ia"),
            title=f"{MARK} record",
            entity_type=EntityType.INTERACTION,
            user_uid=OWNER,
            interaction_type=InteractionType.EXERCISE_SUBMISSION,
            target_uid=f"exercise.{MARK}",
            source_entity_uid=entry,
        )
    )
    assert made.is_ok, made
    for step in _PATH[status]:
        moved = await g.service.record_result(entry, step)
        assert moved.is_ok and moved.value is True, (status, step, moved)
    return entry


async def _status(g: _Graph, entry: str) -> str:
    """The record's status; it holds no sentinel."""
    rows = await run(
        g.driver,
        """
        MATCH (i:Interaction {source_entity_uid: $entry})
        RETURN i.result_status AS status, [k IN keys(i) WHERE k STARTS WITH '_'] AS sentinels
        """,
        entry=entry,
    )
    assert len(rows) == 1, rows
    assert rows[0]["sentinels"] == [], rows
    return str(rows[0]["status"])


def _answer(result: Result[bool]) -> str:
    """A call's answer in words: ``True``, ``False``, or the error's category and message."""
    if result.is_ok:
        return str(result.value)
    error = result.expect_error()
    return f"{error.category.value}: {error.message}"


# The plan pins run first: the pairs below add records to the graph the planner plans from.


@dataclass(frozen=True)
class _LockPlan:
    """The statement profiled on its own record: the records it transitioned, whether an operator
    takes the record's lock, the operators before that one that read the record's status, and
    the db hits run from the lock to the plan's end."""

    transitioned: int
    locked: bool
    status_read_first: tuple[str, ...]
    held: int


def _in_order(plan: Any) -> list[tuple[str, str, int]]:  # boundary: the driver's plan tree
    """The plan's operators in the order they run: each child before its parent, the left
    before the right."""
    ran = [op for child in plan.get("children", []) for op in _in_order(child)]
    kind = str(plan["operatorType"]).split("@")[0]
    details = re.sub(r"\s+", " ", str(plan.get("args", {}).get("Details", "")))
    return [*ran, (kind, details, int(plan.get("dbHits", 0)))]


async def _statement(g: _Graph, entry: str, target: InteractionResult) -> tuple[str, _Params]:
    """The statement and parameters ``record_result`` sends; the backend answers no row, so
    nothing is written."""
    backend = g.service.backend
    sent: list[tuple[str, _Params]] = []
    original = backend.execute_query

    async def execute_query(query: str, params: _Params | None = None) -> Result[_Rows]:
        if STATEMENT in query:
            sent.append((query, dict(params or {})))
            return Result.ok([])
        return await original(query, params)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "execute_query", execute_query)
        await g.service.record_result(entry, target)
    assert len(sent) == 1, sent
    return sent[0]


async def _lock_plan(g: _Graph, target: InteractionResult) -> _LockPlan:
    entry = await _record(g, R.PENDING)
    statement, parameters = await _statement(g, entry, target)
    await run(g.driver, "CALL db.prepareForReplanning()")
    async with g.driver.session(default_access_mode=WRITE_ACCESS) as session:
        transaction = await session.begin_transaction()
        try:
            result = await transaction.run("CYPHER replan=force PROFILE " + statement, parameters)
            rows = await result.data()
            plan = (await result.consume()).profile
        finally:
            await transaction.rollback()
    ran = _in_order(plan)
    lock = next(
        (i for i, (_, details, _) in enumerate(ran) if "._sg_lock = $lock_token" in details),
        None,
    )
    # Without a lock, every read of the status runs before one.
    first = len(ran) if lock is None else lock
    return _LockPlan(
        transitioned=int(rows[0]["transitioned"]),
        locked=lock is not None,
        status_read_first=tuple(
            f"{kind}[{details}]" for kind, details, _ in ran[:first] if "result_status" in details
        ),
        held=sum(hits for _, _, hits in ran[first:]),
    )


#: The two kinds of guard the statement is planned with: one status it may come from (the
#: planner compares it as a value), and several.
_TARGETS = (R.SHARED_WITH_TEACHER, R.COMPLETED)
_SIZES = ("one record", f"{_MORE} more")


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def lock_plans(graph: _Graph) -> dict[tuple[InteractionResult, str], _LockPlan]:
    """The statement's plan for each kind of guard, then again with more records."""
    plans = {(target, _SIZES[0]): await _lock_plan(graph, target) for target in _TARGETS}
    for _ in range(_MORE):
        await _record(graph, R.PENDING)
    plans |= {(target, _SIZES[1]): await _lock_plan(graph, target) for target in _TARGETS}
    return plans


@pytest.mark.parametrize("size", _SIZES)
@pytest.mark.parametrize("target", _TARGETS, ids=str)
def test_no_operator_reads_the_result_before_the_one_that_takes_the_lock(
    lock_plans: dict[tuple[InteractionResult, str], _LockPlan],
    target: InteractionResult,
    size: str,
) -> None:
    """The status is read once, from the record matched again after the lock: no plan reads it
    first, by a filter, a cached property or a seek."""
    plan = lock_plans[(target, size)]
    assert plan.transitioned == 1, (target, size, "the statement refused its own record", plan)
    assert plan.locked, (target, size, "no operator takes the record's lock", plan)
    assert plan.status_read_first == (), (target, size, plan)


@pytest.mark.parametrize("target", _TARGETS, ids=str)
def test_the_lock_is_held_no_longer_for_more_records(
    lock_plans: dict[tuple[InteractionResult, str], _LockPlan], target: InteractionResult
) -> None:
    """What runs under the record's lock grows by less than one db hit per record the graph
    added: the record matched again is sought by its uid, not found among the others."""
    one, more = lock_plans[(target, _SIZES[0])], lock_plans[(target, _SIZES[1])]
    assert one.locked and more.locked, (target, "no operator takes the record's lock")
    assert more.held - one.held < _MORE, (one, more)


class _Held:
    """The first transition's statement runs in a write transaction kept open until
    ``release`` is set; every other statement passes through."""

    def __init__(self, g: _Graph) -> None:
        self.g = g
        self.ran = asyncio.Event()
        self.release = asyncio.Event()
        self.taken = False

    @asynccontextmanager
    async def patched(self) -> AsyncIterator[None]:
        backend = self.g.service.backend
        original = backend.execute_query

        async def execute_query(query: str, params: _Params | None = None) -> Result[_Rows]:
            if STATEMENT not in query or self.taken:
                return await original(query, params)
            self.taken = True
            async with self.g.driver.session(default_access_mode=WRITE_ACCESS) as session:
                transaction = await session.begin_transaction()
                try:
                    rows = await (await transaction.run(query, params or {})).data()
                finally:
                    self.ran.set()
                await self.release.wait()
                await transaction.commit()
            return Result.ok(rows)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(backend, "execute_query", execute_query)
            yield


async def _waits(g: _Graph, second: asyncio.Task[Result[bool]]) -> bool:
    """Whether the server shows the transition's statement waiting on a lock before ``second``
    finishes (polled for up to ten seconds)."""
    for _ in range(200):
        if second.done():
            return False
        rows = await run(
            g.driver,
            "SHOW TRANSACTIONS YIELD currentQuery, status "
            "WHERE currentQuery CONTAINS $phrase RETURN status",
            phrase=STATEMENT,
        )
        if any(str(row["status"]).startswith("Blocked") for row in rows):
            return True
        await asyncio.sleep(0.05)
    return False


#: An outcome: the two calls' answers, then the record's status after both.
type _Outcome = tuple[str, str, str]


async def _one_after_the_other(
    g: _Graph, start: InteractionResult, first: InteractionResult, second: InteractionResult
) -> _Outcome:
    entry = await _record(g, start)
    with capture_logs() as logs:
        one = _answer(await g.service.record_result(entry, first))
        two = _answer(await g.service.record_result(entry, second))
    assert [line for line in logs if line.get("event") == SENT_AGAIN] == [], logs
    return one, two, await _status(g, entry)


async def _at_once(
    g: _Graph, start: InteractionResult, first: InteractionResult, second: InteractionResult
) -> _Outcome:
    entry = await _record(g, start)
    held = _Held(g)
    with capture_logs() as logs:
        async with held.patched():
            one = asyncio.create_task(g.service.record_result(entry, first))
            await asyncio.wait_for(held.ran.wait(), 30)
            two = asyncio.create_task(g.service.record_result(entry, second))
            waited = await _waits(g, two)
            held.release.set()
            answers = _answer(await one), _answer(await two)
    assert waited, f"{second} did not wait on {first}: the pair was not at once"
    assert [line for line in logs if line.get("event") == SENT_AGAIN] == [], logs
    return *answers, await _status(g, entry)


#: (the record's status, the first transition, the second): every two transitions that can
#: both apply from one status, the same one twice included, in both orders.
PAIRS = [
    pytest.param(start, first, second, id=f"from {start}: {first}, then {second}")
    for start in _PATH
    for first in InteractionResult
    for second in InteractionResult
    if start in first.allowed_from() and start in second.allowed_from()
]


@pytest.mark.parametrize(("start", "first", "second"), PAIRS)
async def test_two_transitions_at_once_leave_what_one_after_the_other_leaves(
    graph: _Graph,
    start: InteractionResult,
    first: InteractionResult,
    second: InteractionResult,
) -> None:
    control = await _one_after_the_other(graph, start, first, second)
    once = await _at_once(graph, start, first, second)
    # one comparison, so a pair that differs shows both answers and the status at once
    assert once == control
