"""
Relationship reads over a set cost a fixed number of queries.
=============================================================

A read that asks the same relationship question of every entity in a set — the
complexity of each choice, the prerequisites of each task — runs one statement
per question, whatever the size of the set. Each test measures the statements a
read sends for a small set and for a larger one and asserts the two are equal,
then checks the answer against the per-entity read it replaces.

The ``statements`` recorder counts what the read sends and nothing else: a
statement counts when the read's own task, or a task the read started, sends it
through ``AsyncSession.run`` or a transaction's ``run``. Another task's statement
is not the read's: once an earlier module has booted the app, the app's
graph-health poller sends statements on this event loop every five minutes, and
``TestTheRecorder`` holds that a pass of it inside a window is not counted.

See: core/utils/generic_fetcher.py (fetch_relationships_batch)
     adapters/persistence/neo4j/_relationship_crud_mixin.py (batch_count_related)
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from neo4j import AsyncDriver, AsyncManagedTransaction, AsyncSession, AsyncTransaction

from core.models.enums.neo_labels import NeoLabel
from core.models.goal.goal import Goal
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.lp_position import create_lp_position
from core.models.pathways.path_step import PathStep
from core.services.choices.choice_relationships import CHOICE_QUERY_SPECS, ChoiceRelationships
from core.services.principles.principle_relationships import (
    PRINCIPLE_QUERY_SPECS,
    PrincipleRelationships,
)
from core.services.user import UserContext
from core.utils.result_simplified import Result
from services_bootstrap._backends import Backends
from tests.helpers.seed_uids import seed_user_uid

USER = seed_user_uid("batched_reads")
STRANGER = seed_user_uid("batched_reads_stranger")
# The middle segment of each owner's seeded uids: ``{entity_type}.{tag}-{i}``.
TAGS: dict[str, str] = {USER: "batched", STRANGER: "batched-stranger"}
KU = "ku.batched-reads.concept"

SMALL = 3
LARGE = 7

# The statements of the read being measured, None outside ``StatementRecorder.measure``.
# asyncio copies the current context into a task when the task is created, so a task the
# read starts (a gathered sub-read) appends here and a task created anywhere else — before
# the window opened, by another caller — sees None.
_WINDOW: ContextVar[list[str] | None] = ContextVar("statement_window", default=None)

# Every async class a statement is sent through: the auto-commit session, the explicit
# transaction, and the managed one (``execute_read``, ``execute_write``, ``execute_query``).
_SENDING_CLASSES = (AsyncSession, AsyncTransaction, AsyncManagedTransaction)


class StatementRecorder:
    """Counts the statements one read sends, and none another task sends."""

    async def measure[T](self, read: Callable[[], Awaitable[T]]) -> tuple[T, int]:
        """Run ``read``; return its result and the number of statements it sent."""
        sent: list[str] = []
        token = _WINDOW.set(sent)
        try:
            result = await read()
        finally:
            _WINDOW.reset(token)
        assert sent, "the read sent no statement the recorder saw"
        return result, len(sent)


def _noting(
    send: Callable[..., Awaitable[Any]],  # boundary: neo4j's run, forwarded verbatim
    note: Callable[[str], None],
) -> Callable[..., Awaitable[Any]]:  # boundary: neo4j's run
    # boundary: neo4j's run — the query, parameters and options, forwarded verbatim
    async def run(self: object, query: Any, *args: Any, **kwargs: Any) -> Any:
        note(str(query))
        return await send(self, query, *args, **kwargs)

    return run


def _before_each_statement(monkeypatch: pytest.MonkeyPatch, note: Callable[[str], None]) -> None:
    """Call ``note`` with each statement's text, in the sending task, before it is sent."""
    for cls in _SENDING_CLASSES:
        monkeypatch.setattr(cls, "run", _noting(cls.run, note))


def _note_in_the_window(query: str) -> None:
    window = _WINDOW.get()
    if window is not None:
        window.append(query)


@pytest.fixture
def statements(monkeypatch) -> StatementRecorder:
    """The recorder; ``measure`` is the only window it counts in."""
    _before_each_statement(monkeypatch, _note_in_the_window)
    return StatementRecorder()


async def _run(neo4j_driver: AsyncDriver, query: str, **params: Any) -> None:
    async with neo4j_driver.session() as session:
        await session.run(query, **params)


async def _seed_owned(
    neo4j_driver: AsyncDriver, label: NeoLabel, entity_type: str, owner: str, first: int, last: int
) -> list[str]:
    """Owned nodes ``{entity_type}.{tag}-{i}`` for i in [first, last], as the create door owns them."""
    now = datetime.now(UTC).isoformat()
    await _run(
        neo4j_driver,
        f"""
        MERGE (u:User {{uid: $owner}}) ON CREATE SET u.title = $owner
        WITH u
        UNWIND range($first, $last) AS i
        CREATE (n:Entity:{label} {{
            uid: $entity_type + '.' + $tag + '-' + toString(i),
            user_uid: $owner,
            entity_type: $entity_type,
            title: $entity_type + ' ' + toString(i),
            status: 'active',
            created_at: $now,
            updated_at: $now
        }})
        CREATE (u)-[:OWNS]->(n)
        """,
        owner=owner,
        tag=TAGS[owner],
        first=first,
        last=last,
        entity_type=entity_type,
        now=now,
    )
    return [f"{entity_type}.{TAGS[owner]}-{i}" for i in range(first, last + 1)]


async def _seed_ku(neo4j_driver: AsyncDriver) -> None:
    await _run(
        neo4j_driver,
        "CREATE (:Entity:Ku {uid: $uid, entity_type: 'ku', title: 'Concept'})",
        uid=KU,
    )


async def _link(neo4j_driver: AsyncDriver, source: str, relationship: str, target: str) -> None:
    await _run(
        neo4j_driver,
        f"MATCH (a:Entity {{uid: $a}}), (b:Entity {{uid: $b}}) CREATE (a)-[:{relationship}]->(b)",
        a=source,
        b=target,
    )


async def _choices_and_principles(
    neo4j_driver: AsyncDriver, count: int
) -> tuple[list[str], list[str]]:
    """``count`` choices and principles for USER; principle i informs choices i and i+1.

    A stranger's principle informs the first choice — every read leaves it out.
    """
    choices = await _seed_owned(neo4j_driver, NeoLabel.CHOICE, "choice", USER, 1, count)
    principles = await _seed_owned(neo4j_driver, NeoLabel.PRINCIPLE, "principle", USER, 1, count)
    for i, principle in enumerate(principles):
        for choice in choices[i : i + 2]:
            await _link(neo4j_driver, principle, "INFORMS_CHOICE", choice)
    (foreign,) = await _seed_owned(neo4j_driver, NeoLabel.PRINCIPLE, "principle", STRANGER, 1, 1)
    await _link(neo4j_driver, foreign, "INFORMS_CHOICE", choices[0])
    return choices, principles


async def _grow(neo4j_driver: AsyncDriver, label: NeoLabel, entity_type: str) -> list[str]:
    return await _seed_owned(neo4j_driver, label, entity_type, USER, SMALL + 1, LARGE)


@pytest.mark.asyncio
class TestChoiceComplexityBatch:
    async def test_matches_the_single_read(self, services, clean_neo4j):
        choices, _principles = await _choices_and_principles(services.tasks.backend.driver, SMALL)
        relationships = services.choices.intelligence.relationships

        batch = await ChoiceRelationships.fetch_many(choices, relationships)

        assert batch.is_ok, batch
        for uid in choices:
            assert batch.value[uid] == await ChoiceRelationships.fetch(uid, relationships)
        assert batch.value[choices[0]].informing_principle_uids == ["principle.batched-1"]

    async def test_one_statement_per_key_whatever_the_number_of_choices(
        self, services, clean_neo4j, statements
    ):
        driver = services.tasks.backend.driver
        choices, _principles = await _choices_and_principles(driver, SMALL)
        intelligence = services.choices.intelligence

        small, small_count = await statements.measure(
            lambda: intelligence.batch_analyze_decision_complexity(choices)
        )
        more = choices + await _grow(driver, NeoLabel.CHOICE, "choice")
        large, large_count = await statements.measure(
            lambda: intelligence.batch_analyze_decision_complexity(more)
        )

        assert small.is_ok, small
        assert large.is_ok, large
        assert len(large.value) == LARGE
        assert small_count == large_count == len(CHOICE_QUERY_SPECS)


@pytest.mark.asyncio
class TestPrincipleAdoptionBatch:
    async def test_matches_the_single_read(self, services, clean_neo4j):
        _choices, principles = await _choices_and_principles(services.tasks.backend.driver, SMALL)
        relationships = services.principles.intelligence.relationships

        batch = await PrincipleRelationships.fetch_many(principles, relationships)

        assert batch.is_ok, batch
        for uid in principles:
            assert batch.value[uid] == await PrincipleRelationships.fetch(uid, relationships)
        assert len(batch.value[principles[0]].informed_choice_uids) == 2

    async def test_one_statement_per_key_whatever_the_number_of_principles(
        self, services, clean_neo4j, statements
    ):
        driver = services.tasks.backend.driver
        _choices, principles = await _choices_and_principles(driver, SMALL)
        intelligence = services.principles.intelligence

        small, small_count = await statements.measure(
            lambda: intelligence.batch_analyze_principle_adoption(principles)
        )
        more = principles + await _grow(driver, NeoLabel.PRINCIPLE, "principle")
        large, large_count = await statements.measure(
            lambda: intelligence.batch_analyze_principle_adoption(more)
        )

        assert small.is_ok, small
        assert large.is_ok, large
        assert len(large.value) == LARGE
        assert small_count == large_count == len(PRINCIPLE_QUERY_SPECS)


async def _tasks(neo4j_driver: AsyncDriver) -> list[str]:
    """SMALL tasks: the first requires knowledge, the second requires the third, all apply KU."""
    await _seed_ku(neo4j_driver)
    tasks = await _seed_owned(neo4j_driver, NeoLabel.TASK, "task", USER, 1, SMALL)
    await _link(neo4j_driver, tasks[0], "REQUIRES_KNOWLEDGE", KU)
    await _link(neo4j_driver, tasks[1], "REQUIRES_PREREQUISITE", tasks[2])
    for task in tasks:
        await _link(neo4j_driver, task, "APPLIES_KNOWLEDGE", KU)
    return tasks


@pytest.mark.asyncio
class TestTaskSetReads:
    async def test_blocked_by_prerequisites(self, services, clean_neo4j, statements):
        driver = services.tasks.backend.driver
        tasks = await _tasks(driver)

        small, small_count = await statements.measure(
            lambda: services.tasks.search.get_blocked_by_prerequisites(USER)
        )
        await _grow(driver, NeoLabel.TASK, "task")
        large, large_count = await statements.measure(
            lambda: services.tasks.search.get_blocked_by_prerequisites(USER)
        )

        assert small.is_ok, small
        assert large.is_ok, large
        assert {task.uid for task in large.value} == {tasks[0], tasks[1]}
        assert small_count == large_count

    async def test_learning_relevant_tasks(self, services, clean_neo4j, statements):
        """KU is on the current step: every task applying it outranks every one applying none."""
        driver = services.tasks.backend.driver
        tasks = await _tasks(driver)
        step = PathStep(
            uid="ps.batched-reads.step", title="Step", intent="Learn it", knowledge_uids=(KU,)
        )
        path = LearningPath(uid="lp.batched-reads.path", title="Path", metadata={"steps": [step]})
        position = create_lp_position(USER, [path], set())

        small, small_count = await statements.measure(
            lambda: services.tasks.learning.get_learning_relevant_tasks(
                USER, position, limit=LARGE
            ),
        )
        grown = await _grow(driver, NeoLabel.TASK, "task")
        large, large_count = await statements.measure(
            lambda: services.tasks.learning.get_learning_relevant_tasks(
                USER, position, limit=LARGE
            ),
        )

        assert small.is_ok, small
        assert large.is_ok, large
        ranked = [task.uid for task in large.value]
        assert set(ranked[: len(tasks)]) == set(tasks)
        assert set(ranked[len(tasks) :]) == set(grown)
        assert small_count == large_count


async def _goals(neo4j_driver: AsyncDriver) -> list[str]:
    """SMALL goals: the first is supported by a habit, the second requires KU."""
    await _seed_ku(neo4j_driver)
    goals = await _seed_owned(neo4j_driver, NeoLabel.GOAL, "goal", USER, 1, SMALL)
    (habit,) = await _seed_owned(neo4j_driver, NeoLabel.HABIT, "habit", USER, 1, 1)
    await _link(neo4j_driver, habit, "SUPPORTS_GOAL", goals[0])
    await _link(neo4j_driver, goals[1], "REQUIRES_KNOWLEDGE", KU)
    return goals


@pytest.mark.asyncio
class TestGoalSetReads:
    async def test_goals_needing_habits(self, services, clean_neo4j, statements):
        driver = services.tasks.backend.driver
        goals = await _goals(driver)
        context = UserContext(user_uid=USER)

        small, small_count = await statements.measure(
            lambda: services.goals.learning.get_goals_needing_habits(context)
        )
        await _grow(driver, NeoLabel.GOAL, "goal")
        large, large_count = await statements.measure(
            lambda: services.goals.learning.get_goals_needing_habits(context)
        )

        assert small.is_ok, small
        assert large.is_ok, large
        assert [goal.uid for goal in large.value] == [goals[0]]
        assert small_count == large_count

    async def test_goals_blocked_by_knowledge(self, services, clean_neo4j, statements):
        driver = services.tasks.backend.driver
        goals = await _goals(driver)
        context = UserContext(user_uid=USER)

        small, small_count = await statements.measure(
            lambda: services.goals.learning.get_goals_blocked_by_knowledge(context)
        )
        await _grow(driver, NeoLabel.GOAL, "goal")
        large, large_count = await statements.measure(
            lambda: services.goals.learning.get_goals_blocked_by_knowledge(context)
        )

        assert small.is_ok, small
        assert large.is_ok, large
        assert [goal.uid for goal in large.value] == [goals[1]]
        assert small_count == large_count


class _HeldDriver:
    """The shared driver, each ``execute_query`` held until ``gate`` opens.

    The graph-health poller sends its first statement through ``execute_query``, so a
    poller started over this driver waits there until the gate opens.
    """

    def __init__(self, driver: AsyncDriver, gate: asyncio.Event) -> None:
        self._driver = driver
        self._gate = gate

    async def execute_query(self, *args: Any, **kwargs: Any) -> Any:  # boundary: neo4j's, forwarded
        await self._gate.wait()
        return await self._driver.execute_query(*args, **kwargs)


def _start_the_poller(
    driver: AsyncDriver, backends: Backends, gate: asyncio.Event, passed: asyncio.Event
) -> asyncio.Task[None]:
    """The app's graph-health poller over ``driver``, held at its first statement by ``gate``.

    ``passed`` is set when its first pass has finished without an error: the poller stamps
    ``poll_last_success`` as it starts and again after each error-free pass. A sink stands
    in for the app's metrics, because a second ``PrometheusMetrics`` would collide with the
    registry a booted app holds in this process; and the module's task reference is put
    back, so the ``skuel_app`` fixture still stops the app's own poller.
    """
    from scripts.dev import bootstrap

    stamps = 0

    def stamp() -> None:
        nonlocal stamps
        stamps += 1
        if stamps == 2:
            passed.set()

    metrics = MagicMock()
    metrics.relationships.poll_last_success.set_to_current_time.side_effect = stamp
    apps_poller = bootstrap._graph_health_task
    bootstrap._start_graph_health_poller(
        SimpleNamespace(driver=_HeldDriver(driver, gate)),
        metrics,
        backends["uid_census_backend"],
        backends["stored_value_census_backend"],
    )
    ours = bootstrap._graph_health_task
    bootstrap._graph_health_task = apps_poller
    assert ours is not None
    return ours


@pytest.mark.asyncio
class TestTheRecorder:
    async def test_a_task_the_read_starts_is_counted(self, neo4j_driver, statements):
        async def two_at_once() -> None:
            await asyncio.gather(_run(neo4j_driver, "RETURN 1"), _run(neo4j_driver, "RETURN 2"))

        _, count = await statements.measure(two_at_once)

        assert count == 2

    async def test_a_statement_sent_through_a_transaction_is_counted(
        self, neo4j_driver, statements
    ):
        async def one_through_a_managed_transaction() -> None:
            await neo4j_driver.execute_query("RETURN 1")

        _, count = await statements.measure(one_through_a_managed_transaction)

        assert count == 1

    async def test_a_poller_pass_inside_the_window_is_not_counted(
        self, services, production_backends, clean_neo4j, statements, monkeypatch
    ):
        """A pass of the app's poller lands inside a window; the read's count is unchanged.

        The poller is started before the window and held at its first statement until the
        read opens the gate, so its whole pass runs inside the window, beside the read. Each
        statement it sends is tallied by task, and the tally shows every one was sent there.
        """
        driver = services.tasks.backend.driver
        goals = await _goals(driver)
        context = UserContext(user_uid=USER)

        async def read() -> Result[list[Goal]]:
            return await services.goals.learning.get_goals_needing_habits(context)

        alone, alone_count = await statements.measure(read)

        gate, passed = asyncio.Event(), asyncio.Event()
        poller = _start_the_poller(driver, production_backends, gate, passed)
        window_open = False
        sent_by_the_poller: list[bool] = []  # per statement: was the window open?

        def note_the_poller(_query: str) -> None:
            if asyncio.current_task() is poller:
                sent_by_the_poller.append(window_open)

        _before_each_statement(monkeypatch, note_the_poller)

        async def read_beside_a_pass() -> Result[list[Goal]]:
            nonlocal window_open
            window_open = True
            gate.set()
            result, _ = await asyncio.gather(read(), asyncio.wait_for(passed.wait(), 60))
            return result

        try:
            beside, beside_count = await statements.measure(read_beside_a_pass)
            window_open = False
        finally:
            poller.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await poller

        assert sent_by_the_poller, "the poller sent nothing"
        assert all(sent_by_the_poller), "the poller sent a statement outside the window"
        assert alone.is_ok, alone
        assert beside.is_ok, beside
        assert [goal.uid for goal in beside.value] == [goal.uid for goal in alone.value]
        assert [goal.uid for goal in beside.value] == [goals[0]]
        assert beside_count == alone_count
