"""The task a learner focuses on and the goal they hold as primary: doors, page, reads.

A focus is one edge, ``(User)-[:FOCUSES_ON]->(Task)`` or ``->(Goal)``, at most one of
each kind for a user. Two doors per kind change it, and one fragment shows it:

    POST /api/tasks/{uid}/focus          this task is the focus, in place of any other
    POST /api/tasks/{uid}/focus/clear    this task is the focus no longer
    GET  /tasks/{uid}/focus              the task page's focus section
    (and the same three under /goals)

**The read decides what a focus is.** The context reads ``current_task_focus`` and
``primary_goal_focus`` only among the tasks it lists as open and the goals it lists as
active, so a focus whose task is completed, cancelled or paused reads as none — whichever
write finished it — and reads as the focus again when the task is reopened, unless the
focus has moved meanwhile. The door admits the same statuses and no other.

**One at a time is held by the write.** The statement that moves a focus takes the
user's lock, deletes the user's older focus of that kind and merges the new one; two
moves at once leave one edge, where the same statement without the lock leaves two.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from neo4j.exceptions import Neo4jError
from structlog.testing import capture_logs

from adapters.inbound.csrf import CSRF_HEADER_NAME
from adapters.persistence.neo4j.bulk_upsert_backend import build_node_upsert_template
from adapters.persistence.neo4j.timed_driver import SENT_AGAIN
from adapters.persistence.neo4j.user_context_queries import FOCUS_KINDS
from core.models.enums import EntityStatus
from core.models.enums.entity_enums import EntityType
from core.models.relationship_names import RelationshipName
from core.models.templates.relative_offset import RelativeOffset
from core.models.templates.task_template import TaskTemplate
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import now_utc
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Iterator

    import httpx
    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

# main: the doors are walked here. other: a second learner. race: the concurrent
# rounds. many: a learner with more open tasks than one page. plan: the daily plan's.
MARKS = {name: f"zzzfocus{name}" for name in ("main", "other", "race", "many", "plan")}
UIDS = {name: seed_user_uid(mark) for name, mark in MARKS.items()}

FOCUSES_ON = RelationshipName.FOCUSES_ON.value
TASK, GOAL = EntityType.TASK, EntityType.GOAL
DOMAIN = {TASK: "tasks", GOAL: "goals"}
FIELD = {TASK: "current_task_focus", GOAL: "primary_goal_focus"}
RACE_ROUNDS = 12
HTMX = {"HX-Request": "true"}


@dataclass(frozen=True)
class Env:
    clients: dict[str, httpx.AsyncClient]
    services: Any  # boundary: the composed Services container
    driver: AsyncDriver

    @property
    def main(self) -> httpx.AsyncClient:
        return self.clients["main"]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    async with (
        signed_in_client(skuel_app, UIDS["main"], MARKS["main"]) as main,
        signed_in_client(skuel_app, UIDS["other"], MARKS["other"]) as other,
        signed_in_client(skuel_app, UIDS["race"], MARKS["race"]) as race,
        signed_in_client(skuel_app, UIDS["many"], MARKS["many"]) as many,
        signed_in_client(skuel_app, UIDS["plan"], MARKS["plan"]) as plan,
    ):
        yield Env(
            clients={"main": main, "other": other, "race": race, "many": many, "plan": plan},
            services=skuel_app.state.services,
            driver=skuel_app.state.services.neo4j_driver,
        )


# ---------------------------------------------------------------------------
# The rig
# ---------------------------------------------------------------------------


async def _press(
    client: httpx.AsyncClient, kind: EntityType, uid: str, *, clear: bool = False
) -> httpx.Response:
    return await client.post(f"/api/{DOMAIN[kind]}/{uid}/focus{'/clear' if clear else ''}")


async def _section(client: httpx.AsyncClient, kind: EntityType, uid: str) -> str:
    """The page's focus section, as htmx loads it."""
    response = await client.get(f"/{DOMAIN[kind]}/{uid}/focus", headers=HTMX)
    assert response.status_code == 200, response.text[:300]
    return response.text


async def _focus(client: httpx.AsyncClient, kind: EntityType, uid: str) -> dict[str, object]:
    response = await _press(client, kind, uid)
    assert response.status_code == 200, response.text[:300]
    return dict(response.json())


async def _edges(env: Env, user: str = "main") -> list[tuple[str, str]]:
    """Every focus edge the user holds, as (the far end's own label, its uid)."""
    async with env.driver.session() as session:
        result = await session.run(
            f"""
            MATCH (:User {{uid: $user}})-[:{FOCUSES_ON}]->(n)
            RETURN [label IN labels(n) WHERE label <> 'Entity'][0] AS label, n.uid AS uid
            ORDER BY label, uid
            """,
            user=UIDS[user],
        )
        return [(row["label"], row["uid"]) async for row in result]


async def _every_focus_edge(env: Env) -> list[tuple[str, str]]:
    """Every focus edge in the graph, from any node: (source uid, target uid)."""
    async with env.driver.session() as session:
        result = await session.run(
            f"MATCH (a)-[:{FOCUSES_ON}]->(b) RETURN a.uid AS a, b.uid AS b ORDER BY a, b"
        )
        return [(row["a"], row["b"]) async for row in result]


async def _read(env: Env, user: str = "main") -> dict[str, tuple[str | None, str | None]]:
    """(task focus, goal focus) as each depth of the context reads them, built afresh."""
    builder = env.services.user.context_builder
    standard = await builder.build(UIDS[user])
    rich = await builder.build_rich(UIDS[user])
    assert standard.is_ok, standard
    assert rich.is_ok, rich
    return {
        depth: (context.current_task_focus, context.primary_goal_focus)
        for depth, context in (("standard", standard.value), ("rich", rich.value))
    }


def _both(task: str | None, goal: str | None) -> dict[str, tuple[str | None, str | None]]:
    return {"standard": (task, goal), "rich": (task, goal)}


async def _set_status(
    client: httpx.AsyncClient, kind: EntityType, uid: str, status: EntityStatus
) -> None:
    """The status door of the thing's own page. A refusal is a banner at 200: the
    ``HX-Trigger`` header is the door's one sign that the status was written."""
    response = await client.post(f"/api/{DOMAIN[kind]}/{uid}/status", data={"status": status.value})
    assert response.status_code == 200, response.text[:300]
    assert "HX-Trigger" in response.headers, (status, response.text[:300])


async def _store_status(env: Env, uid: str, status: EntityStatus) -> None:
    """Put a thing in a status no door of this test needs to reach by its transitions."""
    async with env.driver.session() as session:
        await (
            await session.run(
                "MATCH (n:Entity {uid: $uid}) SET n.status = $status",
                uid=uid,
                status=status.value,
            )
        ).consume()


async def _clear_all(env: Env, user: str = "main") -> None:
    async with env.driver.session() as session:
        await (
            await session.run(
                f"MATCH (:User {{uid: $user}})-[r:{FOCUSES_ON}]->() DELETE r", user=UIDS[user]
            )
        ).consume()
    await env.services.user.invalidate_context(UIDS[user], immediate=True)


@contextmanager
def _statements_a_deadlock_ended() -> Iterator[list[str]]:
    """What the drivers sent again while the block ran: an auto-commit statement the
    app's driver resent (``SENT_AGAIN``), and a managed transaction the Neo4j driver
    retried."""
    seen: list[str] = []

    class Retries(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if "will be retried" in record.getMessage():
                seen.append(record.getMessage())

    handler = Retries(level=logging.WARNING)
    neo4j_log = logging.getLogger("neo4j")
    neo4j_log.addHandler(handler)
    try:
        with capture_logs() as logs:
            yield seen
        seen.extend(str(line.get("statement")) for line in logs if line.get("event") == SENT_AGAIN)
    finally:
        neo4j_log.removeHandler(handler)


# ---------------------------------------------------------------------------
# The doors
# ---------------------------------------------------------------------------


async def test_a_task_becomes_the_focus_and_another_takes_its_place(env: Env) -> None:
    await _clear_all(env)
    first = await create(env.main, "tasks", "focus first task")
    second = await create(env.main, "tasks", "focus second task")
    assert await _edges(env) == []
    assert await _read(env) == _both(None, None)

    state = await _focus(env.main, TASK, first)

    assert state == {
        "uid": first,
        "status": EntityStatus.DRAFT.value,
        "eligible": True,
        "is_focus": True,
        "other_uid": None,
        "other_title": None,
    }
    assert await _edges(env) == [("Task", first)]
    assert await _read(env) == _both(first, None)

    state = await _focus(env.main, TASK, second)

    assert (state["uid"], state["is_focus"], state["other_uid"]) == (second, True, None)
    assert await _edges(env) == [("Task", second)]
    assert await _read(env) == _both(second, None)


async def test_the_edge_is_stamped_once_with_an_aware_utc_instant(env: Env) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus stamped task")

    async def stamp() -> Any:  # boundary: a neo4j temporal value
        async with env.driver.session() as session:
            result = await session.run(
                f"MATCH (:User {{uid: $u}})-[r:{FOCUSES_ON}]->(:Task {{uid: $t}}) "
                "RETURN r.set_at AS set_at, keys(r) AS keys",
                u=UIDS["main"],
                t=task,
            )
            row = await result.single()
            assert row is not None
            assert row["keys"] == ["set_at"]
            return row["set_at"]

    await _focus(env.main, TASK, task)
    first = await stamp()
    native = first.to_native()
    assert native.utcoffset() == timedelta(0)

    await _focus(env.main, TASK, task)

    assert await stamp() == first
    assert await _edges(env) == [("Task", task)]


async def test_a_task_focus_and_a_goal_focus_are_held_side_by_side(env: Env) -> None:
    """One edge type reaches both kinds: every reader returns only its own."""
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus beside task")
    goal = await create(env.main, "goals", "focus beside goal")
    other_goal = await create(env.main, "goals", "focus beside second goal")

    # One focus of each kind in turn: the other kind's page names none.
    await _focus(env.main, GOAL, goal)
    assert "Your focus now" not in await _section(env.main, TASK, task)
    assert (await _press(env.main, GOAL, goal, clear=True)).status_code == 200
    await _focus(env.main, TASK, task)
    assert "Your primary goal now" not in await _section(env.main, GOAL, goal)

    goal_state = await _focus(env.main, GOAL, goal)

    assert (goal_state["is_focus"], goal_state["other_uid"]) == (True, None)
    assert await _edges(env) == [("Goal", goal), ("Task", task)]
    assert await _read(env) == _both(task, goal)

    moved = await _focus(env.main, GOAL, other_goal)

    assert (moved["is_focus"], moved["other_uid"]) == (True, None)
    assert await _edges(env) == [("Goal", other_goal), ("Task", task)]
    assert await _read(env) == _both(task, other_goal)

    cleared = await _press(env.main, GOAL, other_goal, clear=True)

    assert cleared.status_code == 200
    assert await _edges(env) == [("Task", task)]
    assert await _read(env) == _both(task, None)


async def test_a_uid_of_the_other_kind_is_not_found_at_each_door(env: Env) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus kind task")
    goal = await create(env.main, "goals", "focus kind goal")

    for kind, uid in ((TASK, goal), (GOAL, task)):
        for clear in (False, True):
            response = await _press(env.main, kind, uid, clear=clear)
            assert response.status_code == 404, (kind, clear, response.text[:200])
        fragment = await env.main.get(f"/{DOMAIN[kind]}/{uid}/focus")
        assert fragment.status_code == 404

    assert await _edges(env) == []


async def test_what_is_not_the_callers_own_is_not_found_and_nothing_is_written(env: Env) -> None:
    """Another learner's task, a template, and a uid naming nothing: one answer."""
    await _clear_all(env)
    await _clear_all(env, "other")
    theirs = await create(env.clients["other"], "tasks", "focus someone else's task")
    their_goal = await create(env.clients["other"], "goals", "focus someone else's goal")
    template_uid = f"ttpl.{MARKS['main']}"
    created = await build_production_backends(env.driver)["task_template_backend"].create(
        TaskTemplate(
            uid=template_uid,
            title="focus template",
            status=EntityStatus.ACTIVE,
            due_offset=RelativeOffset(days=7),
        )
    )
    assert created.is_ok, created
    missing = "task_00000000000000ff"

    def scrubbed(response: httpx.Response, uid: str) -> dict[str, object]:
        body = json.loads(response.text.replace(uid, "<uid>"))
        assert body.pop("timestamp")
        return dict(body)

    absent = await _press(env.main, TASK, missing)
    assert absent.status_code == 404
    for uid in (theirs, template_uid):
        for clear in (False, True):
            response = await _press(env.main, TASK, uid, clear=clear)
            assert response.status_code == 404, (uid, clear)
            if not clear:
                assert scrubbed(response, uid) == scrubbed(absent, missing)
        assert (await env.main.get(f"/tasks/{uid}/focus")).status_code == 404
    assert (await _press(env.main, GOAL, their_goal)).status_code == 404
    assert (await env.main.get(f"/goals/{their_goal}/focus")).status_code == 404

    assert await _every_focus_edge(env) == []


async def test_the_statements_match_the_users_own_thing_whatever_the_door_asked(
    env: Env,
) -> None:
    """Each door asks the domain whether the thing is the caller's; the statements
    match it through the user's own ``OWNS`` edge all the same, so the write decides."""
    await _clear_all(env)
    await _clear_all(env, "other")
    theirs = await create(env.clients["other"], "tasks", "focus statement their task")
    their_goal = await create(env.clients["other"], "goals", "focus statement their goal")
    mine = await create(env.main, "tasks", "focus statement my task")
    await _focus(env.main, TASK, mine)
    await _focus(env.clients["other"], TASK, theirs)
    await _focus(env.clients["other"], GOAL, their_goal)
    users = build_production_backends(env.driver)["users_backend"]
    me = UIDS["main"]

    for kind, uid in (
        (TASK, theirs),
        (GOAL, their_goal),
        (GOAL, mine),
        (TASK, "task_00000000000000fe"),
    ):
        moved = await users.move_focus(me, uid, kind, now_utc())
        state = await users.get_focus_state(me, uid, kind)
        cleared = await users.clear_focus(me, uid, kind)
        assert (moved.is_ok, moved.value) == (True, None), (kind, uid, moved)
        assert (state.is_ok, state.value) == (True, None), (kind, uid, state)
        assert (cleared.is_ok, cleared.value) == (True, None), (kind, uid, cleared)

    # The goal statements handed my focus task's uid cleared and moved nothing.
    assert await _edges(env) == [("Task", mine)]
    assert await _edges(env, "other") == [("Goal", their_goal), ("Task", theirs)]
    # The page's read names only the reader's own focus.
    own = await users.get_focus_state(me, mine, TASK)
    assert own.value == {
        "uid": mine,
        "status": EntityStatus.DRAFT.value,
        "eligible": True,
        "is_focus": True,
        "other_uid": None,
        "other_title": None,
    }
    # A server refusal that is not a node deleted under the wait stays an error.
    not_an_instant: Any = {"not": "an instant"}  # boundary: a value no edge property takes
    await _clear_all(env)
    refused = await users.move_focus(me, mine, TASK, not_an_instant)
    assert refused.is_error, refused
    assert await _edges(env) == []
    for kind in (EntityType.HABIT, EntityType.PATH_STEP):
        assert (await users.move_focus(me, mine, kind, now_utc())).is_error
        assert (await users.clear_focus(me, mine, kind)).is_error
        assert (await users.get_focus_state(me, mine, kind)).is_error


async def test_the_doors_are_posts_with_a_csrf_token_and_a_session(
    env: Env, skuel_app: FastHTMLApp
) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus guarded task")

    assert (await env.main.get(f"/api/tasks/{task}/focus")).status_code == 405
    assert (await env.main.get(f"/api/tasks/{task}/focus/clear")).status_code == 405
    for path in (f"/api/tasks/{task}/focus", f"/api/tasks/{task}/focus/clear"):
        without_token = await env.main.post(path, headers={CSRF_HEADER_NAME: ""})
        assert without_token.status_code == 403, path
    assert await _edges(env) == []
    await _focus(env.main, TASK, task)
    without_token = await env.main.post(
        f"/api/tasks/{task}/focus/clear", headers={CSRF_HEADER_NAME: ""}
    )
    assert without_token.status_code == 403
    assert await _edges(env) == [("Task", task)]


async def test_two_learners_never_see_or_move_each_others_focus(env: Env) -> None:
    await _clear_all(env)
    await _clear_all(env, "other")
    other = env.clients["other"]
    mine = {
        TASK: await create(env.main, "tasks", "focus my own task"),
        GOAL: await create(env.main, "goals", "focus my own goal"),
    }
    theirs = {
        TASK: await create(other, "tasks", "focus their own task"),
        GOAL: await create(other, "goals", "focus their own goal"),
    }
    their_second = await create(other, "tasks", "focus their second task")
    for kind in (TASK, GOAL):
        await _focus(env.main, kind, mine[kind])
        await _focus(other, kind, theirs[kind])

    await _focus(other, TASK, their_second)
    assert (await _press(other, GOAL, theirs[GOAL], clear=True)).status_code == 200
    for kind in (TASK, GOAL):
        for clear in (False, True):
            assert (await _press(other, kind, mine[kind], clear=clear)).status_code == 404
        assert (await other.get(f"/{DOMAIN[kind]}/{mine[kind]}/focus")).status_code == 404

    assert await _edges(env) == [("Goal", mine[GOAL]), ("Task", mine[TASK])]
    assert await _read(env) == _both(mine[TASK], mine[GOAL])
    assert await _edges(env, "other") == [("Task", their_second)]
    assert await _read(env, "other") == _both(their_second, None)


async def test_clear_is_for_this_thing_only_and_may_be_pressed_twice(env: Env) -> None:
    """A stale page's Clear never clears a focus that has moved to another task."""
    await _clear_all(env)
    stale = await create(env.main, "tasks", "focus stale page task")
    current = await create(env.main, "tasks", "focus current task")
    await _focus(env.main, TASK, stale)
    await _focus(env.main, TASK, current)

    response = await _press(env.main, TASK, stale, clear=True)

    assert response.status_code == 200
    assert response.json() == {
        "uid": stale,
        "status": EntityStatus.DRAFT.value,
        "eligible": True,
        "is_focus": False,
        "other_uid": current,
        "other_title": "focus current task",
    }
    assert await _edges(env) == [("Task", current)]

    for _ in range(2):
        response = await _press(env.main, TASK, current, clear=True)
        assert response.status_code == 200
        assert (response.json()["is_focus"], response.json()["other_uid"]) == (False, None)
        assert await _edges(env) == []
    assert await _read(env) == _both(None, None)


# ---------------------------------------------------------------------------
# Which statuses a focus may hold: one definition, at the door and at both depths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [TASK, GOAL], ids=["task", "goal"])
async def test_the_door_admits_exactly_the_statuses_the_context_lists(
    env: Env, kind: EntityType
) -> None:
    """A thing in each status its type allows: the door, the fragment and both depths
    agree with the context's own list of open tasks / active goals."""
    await _clear_all(env)
    builder = env.services.user.context_builder
    admitted: set[EntityStatus] = set()
    for status in sorted(kind.valid_statuses(), key=str):
        made_while_open = await create(env.main, DOMAIN[kind], f"focus held {status.value}")
        await _focus(env.main, kind, made_while_open)
        await _store_status(env, made_while_open, status)
        pressed_in_status = await create(env.main, DOMAIN[kind], f"focus pressed {status.value}")
        await _store_status(env, pressed_in_status, status)

        context = (await builder.build(UIDS["main"])).value
        listed = context.active_task_uids if kind is TASK else context.active_goal_uids
        in_list = made_while_open in listed
        assert (pressed_in_status in listed) == in_list

        # The read: the edge is there either way; the focus is read only from the list.
        assert await _edges(env) == [(kind.value.title(), made_while_open)], status
        expected = made_while_open if in_list else None
        seen = await _read(env)
        position = 0 if kind is TASK else 1
        assert {depth: pair[position] for depth, pair in seen.items()} == {
            "standard": expected,
            "rich": expected,
        }, status
        fragment = await _section(env.main, kind, made_while_open)
        assert ("Clear" in fragment) == in_list, (status, fragment)

        # The door.
        response = await _press(env.main, kind, pressed_in_status)
        if in_list:
            assert response.status_code == 200, (status, response.text[:200])
            assert await _edges(env) == [(kind.value.title(), pressed_in_status)]
            admitted.add(status)
        else:
            assert response.status_code == 422, (status, response.text[:200])
            assert await _edges(env) == [(kind.value.title(), made_while_open)], status
        await _clear_all(env)
        await _store_status(env, made_while_open, EntityStatus.CANCELLED)
        await _store_status(env, pressed_in_status, EntityStatus.CANCELLED)

    assert {status.value for status in admitted} == set(FOCUS_KINDS[kind].statuses)
    expected_admitted = (
        {EntityStatus.DRAFT, EntityStatus.SCHEDULED, EntityStatus.ACTIVE, EntityStatus.BLOCKED}
        if kind is TASK
        else {EntityStatus.ACTIVE}
    )
    assert admitted == expected_admitted


# ---------------------------------------------------------------------------
# Finishing, reopening, deleting — through the pages' own doors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "finished", [EntityStatus.COMPLETED, EntityStatus.CANCELLED], ids=["completed", "cancelled"]
)
async def test_a_finished_task_reads_as_no_focus_and_a_reopened_one_as_the_focus_again(
    env: Env, finished: EntityStatus
) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", f"focus {finished.value} then reopened")
    await _focus(env.main, TASK, task)
    await _set_status(env.main, TASK, task, EntityStatus.ACTIVE)
    assert await _read(env) == _both(task, None)

    await _set_status(env.main, TASK, task, finished)

    assert await _read(env) == _both(None, None)
    assert await _edges(env) == [("Task", task)]
    assert (await _press(env.main, TASK, task)).status_code == 422

    await _set_status(env.main, TASK, task, EntityStatus.ACTIVE)

    assert await _read(env) == _both(task, None)


async def test_a_reopened_task_is_not_the_focus_once_the_focus_has_moved(env: Env) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus completed then moved")
    elsewhere = await create(env.main, "tasks", "focus moved here")
    await _focus(env.main, TASK, task)
    await _set_status(env.main, TASK, task, EntityStatus.COMPLETED)

    await _focus(env.main, TASK, elsewhere)
    assert await _edges(env) == [("Task", elsewhere)]
    await _set_status(env.main, TASK, task, EntityStatus.ACTIVE)

    assert await _read(env) == _both(elsewhere, None)
    assert await _edges(env) == [("Task", elsewhere)]


async def test_a_goal_that_is_no_longer_active_reads_as_no_primary_goal(env: Env) -> None:
    """Achieved or archived through the goal's own status door; paused as a vault file
    or an edit can leave it. Active again, it is the primary goal again."""
    await _clear_all(env)
    goal = await create(env.main, "goals", "focus goal achieved then reactivated")
    await _focus(env.main, GOAL, goal)
    assert await _read(env) == _both(None, goal)

    await _set_status(env.main, GOAL, goal, EntityStatus.COMPLETED)
    assert await _read(env) == _both(None, None)
    assert (await _press(env.main, GOAL, goal)).status_code == 422
    assert await _edges(env) == [("Goal", goal)]

    await _set_status(env.main, GOAL, goal, EntityStatus.ACTIVE)
    assert await _read(env) == _both(None, goal)

    await _store_status(env, goal, EntityStatus.PAUSED)
    assert await _read(env) == _both(None, None)
    assert (await _press(env.main, GOAL, goal)).status_code == 422
    await _store_status(env, goal, EntityStatus.ACTIVE)
    assert await _read(env) == _both(None, goal)

    await _set_status(env.main, GOAL, goal, EntityStatus.ARCHIVED)
    assert await _read(env) == _both(None, None)


@pytest.mark.parametrize("kind", [TASK, GOAL], ids=["task", "goal"])
async def test_deleting_the_focus_removes_its_edge(env: Env, kind: EntityType) -> None:
    await _clear_all(env)
    uid = await create(env.main, DOMAIN[kind], f"focus deleted {kind.value}")
    await _focus(env.main, kind, uid)

    deleted = await env.main.post(f"/api/{DOMAIN[kind]}/delete?uid={uid}")

    assert deleted.status_code == 200, deleted.text[:200]
    assert await _edges(env) == []
    await env.services.user.invalidate_context(UIDS["main"], immediate=True)
    assert await _read(env) == _both(None, None)
    assert (await _press(env.main, kind, uid)).status_code == 404


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


async def test_the_detail_page_holds_a_region_that_loads_the_section(env: Env) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus page task")
    done = await create(env.main, "tasks", "focus page finished task")
    await _set_status(env.main, TASK, done, EntityStatus.COMPLETED)
    goal = await create(env.main, "goals", "focus page goal")

    page = (await env.main.get(f"/tasks/detail/content?uid={task}")).text
    finished_page = (await env.main.get(f"/tasks/detail/content?uid={done}")).text
    goal_page = (await env.main.get(f"/goals/detail/content?uid={goal}")).text

    for uid, html, domain in ((task, page, "tasks"), (goal, goal_page, "goals")):
        region = html.split(f'id="focus-{uid}"', 1)
        assert len(region) == 2, html[:400]
        tag = (region[0].rsplit("<div", 1)[1] + region[1].split(">", 1)[0]).replace("\n", " ")
        assert f'hx-get="/{domain}/{uid}/focus"' in tag
        assert 'hx-trigger="load"' in tag
        assert 'hx-swap="innerHTML"' in tag
        assert 'aria-live="polite"' in tag
        assert "min-h-11" in tag
    assert f"focus-{done}" not in finished_page
    # Asked for anyway, the section says what the statement decided.
    assert "Only an open task can be your focus." in await _section(env.main, TASK, done)


async def test_the_section_shows_what_the_graph_holds_in_each_state(env: Env) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus section task")
    long_title = "focus section " + "a very long title that has to wrap " * 4
    other = await create(env.main, "tasks", long_title.strip())
    paused = await create(env.main, "tasks", "focus section paused task")
    await _store_status(env, paused, EntityStatus.PAUSED)

    async def section(uid: str) -> str:
        return await _section(env.main, TASK, uid)

    none = await section(task)
    assert "Make this my focus" in none
    assert f'hx-post="/api/tasks/{task}/focus"' in none
    assert f'hx-target="#focus-{task}"' in none
    assert 'hx-swap="innerHTML"' in none
    assert "min-h-11" in none
    assert "Clear focus" not in none
    assert "Your focus now" not in none
    assert await _edges(env) == []

    pressed = await env.main.post(f"/api/tasks/{task}/focus", headers=HTMX)
    assert pressed.status_code == 200
    assert pressed.text == await section(task)
    assert "This is your focus" in pressed.text
    assert "Clear focus" in pressed.text
    assert f'hx-post="/api/tasks/{task}/focus/clear"' in pressed.text
    assert "Make this my focus" not in pressed.text

    elsewhere = await section(other)
    assert "Make this my focus" in elsewhere
    assert "Your focus now:" in elsewhere
    assert f'href="/tasks/detail?uid={task}"' in elsewhere
    assert "focus section task" in elsewhere
    assert "break-words" in elsewhere

    not_open = await section(paused)
    assert "Only an open task can be your focus." in not_open
    assert "hx-post" not in not_open
    refused = await env.main.post(f"/api/tasks/{paused}/focus", headers=HTMX)
    assert refused.status_code == 422
    assert "Only an open task can be your focus" in refused.text
    assert await _edges(env) == [("Task", task)]

    cleared = await env.main.post(f"/api/tasks/{task}/focus/clear", headers=HTMX)
    assert cleared.status_code == 200
    assert cleared.text == none


@pytest.mark.parametrize(
    "inactive", [EntityStatus.COMPLETED, EntityStatus.PAUSED], ids=["completed", "paused"]
)
async def test_a_finished_or_paused_focus_is_not_named_on_another_tasks_section(
    env: Env, inactive: EntityStatus
) -> None:
    await _clear_all(env)
    focused = await create(env.main, "tasks", f"focus {inactive.value} task")
    other = await create(env.main, "tasks", f"other open task beside {inactive.value}")
    await _focus(env.main, TASK, focused)
    assert "Your focus now:" in await _section(env.main, TASK, other)

    await _store_status(env, focused, inactive)
    while_inactive = await _section(env.main, TASK, other)
    assert "Your focus now:" not in while_inactive
    assert "Make this my focus" in while_inactive

    await _store_status(env, focused, EntityStatus.ACTIVE)
    assert "Your focus now:" in await _section(env.main, TASK, other)


async def test_a_stale_pages_button_shows_what_the_graph_holds_after_the_press(env: Env) -> None:
    """Two tabs: the focus is set in one; the other still shows its old button."""
    await _clear_all(env)
    here = await create(env.main, "tasks", "focus this tab task")
    there = await create(env.main, "tasks", "focus other tab task")
    stale_button = await _section(env.main, TASK, here)
    assert "Make this my focus" in stale_button
    await _focus(env.main, TASK, there)

    pressed = await env.main.post(f"/api/tasks/{here}/focus", headers=HTMX)

    assert "This is your focus" in pressed.text
    assert await _edges(env) == [("Task", here)]
    other_tab = await _section(env.main, TASK, there)
    assert "Your focus now:" in other_tab
    assert "focus this tab task" in other_tab


async def test_the_goal_section_speaks_of_the_primary_goal(env: Env) -> None:
    await _clear_all(env)
    goal = await create(env.main, "goals", "focus section goal")
    other = await create(env.main, "goals", "focus section other goal")
    draft = await create(env.main, "goals", "focus section draft goal")
    await _store_status(env, draft, EntityStatus.DRAFT)

    assert "Make this my primary goal" in await _section(env.main, GOAL, goal)
    pressed = await env.main.post(f"/api/goals/{goal}/focus", headers=HTMX)
    assert "This is your primary goal" in pressed.text
    assert "Clear primary goal" in pressed.text
    elsewhere = await _section(env.main, GOAL, other)
    assert "Your primary goal now:" in elsewhere
    assert f'href="/goals/detail?uid={goal}"' in elsewhere
    not_active = await _section(env.main, GOAL, draft)
    assert "Only an active goal can be your primary goal." in not_active
    refused = await env.main.post(f"/api/goals/{draft}/focus", headers=HTMX)
    assert refused.status_code == 422
    assert "Only an active goal can be your primary goal" in refused.text


async def test_the_fragment_writes_nothing(env: Env) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus read only task")
    other = await create(env.main, "tasks", "focus read only other task")
    await _focus(env.main, TASK, other)

    async def graph() -> tuple[int, int]:
        async with env.driver.session() as session:
            row = await (
                await session.run(
                    "MATCH (n) WITH count(n) AS nodes MATCH ()-[r]->() RETURN nodes, count(r) AS edges"
                )
            ).single()
            assert row is not None
            return int(row["nodes"]), int(row["edges"])

    before = await graph()
    for uid in (task, other, "task_00000000000000ff"):
        await env.main.get(f"/tasks/{uid}/focus", headers=HTMX)

    assert await graph() == before
    assert await _edges(env) == [("Task", other)]


# ---------------------------------------------------------------------------
# The header and the other readers, with a real value
# ---------------------------------------------------------------------------


async def test_a_task_with_no_stored_status_is_no_focus_and_its_section_says_so(env: Env) -> None:
    """A vault file's empty ``status:`` line leaves the node with none: not an open task."""
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus task whose status line was emptied")
    await _focus(env.main, TASK, task)
    async with env.driver.session() as session:
        await (
            await session.run("MATCH (n:Entity {uid: $uid}) REMOVE n.status", uid=task)
        ).consume()
    await env.services.user.invalidate_context(UIDS["main"], immediate=True)

    assert "Only an open task can be your focus." in await _section(env.main, TASK, task)
    assert await _read(env) == _both(None, None)
    assert (await _press(env.main, TASK, task)).status_code == 422
    cleared = await _press(env.main, TASK, task, clear=True)
    assert cleared.status_code == 200, cleared.text[:300]
    assert cleared.json()["status"] is None
    assert await _edges(env) == []


async def test_a_read_that_fails_is_not_answered_as_not_found(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database failure is not an access decision: the section answers its status."""
    task = await create(env.main, "tasks", "focus task behind a failing read")
    path = f"/tasks/{task}/focus"

    async def fails(*_args: object, **_kwargs: object) -> Result[None]:
        return Result.fail(Errors.database("read", "the graph did not answer"))

    with monkeypatch.context() as patched:
        patched.setattr(env.services.user, "get_focus_state", fails)
        assert (await env.main.get(path, headers=HTMX)).status_code == 503
    with monkeypatch.context() as patched:
        patched.setattr(env.services.tasks, "verify_ownership", fails)
        assert (await env.main.get(path, headers=HTMX)).status_code == 503
    assert (await env.main.get(path, headers=HTMX)).status_code == 200
    assert (await env.clients["other"].get(path, headers=HTMX)).status_code == 404


async def test_the_header_shows_the_new_focus_on_its_next_load(env: Env) -> None:
    """The header is read from the cached rich context: the doors drop it."""
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus header task")
    moved_to = await create(env.main, "tasks", "focus header second task")

    async def header() -> str:
        response = await env.main.get("/api/personal-header")
        assert response.status_code == 200
        return response.text

    assert "No current focus set" in await header()

    await _focus(env.main, TASK, task)
    shown = await header()
    assert "Focus: " in shown
    assert "focus header task" in shown
    assert "No current focus set" not in shown

    await _focus(env.main, TASK, moved_to)
    assert "focus header second task" in await header()

    assert (await _press(env.main, TASK, moved_to, clear=True)).status_code == 200
    assert "No current focus set" in await header()


async def test_the_header_names_a_focus_among_more_open_tasks_than_one_page(env: Env) -> None:
    """A page of a list read is 100 rows; the header's lookup is the context's own
    task list, which is the whole set."""
    many = env.clients["many"]
    uids = [await create(many, "tasks", f"focus many task {index:03d}") for index in range(120)]

    for index in (0, 119, 60):
        await _focus(many, TASK, uids[index])
        header = (await many.get("/api/personal-header")).text
        assert f"focus many task {index:03d}" in header, index
        assert "Current Task" not in header
        assert await _read(env, "many") == _both(uids[index], None)


async def test_the_context_doors_carry_the_two_uids(env: Env) -> None:
    await _clear_all(env)
    task = await create(env.main, "tasks", "focus dashboard task")
    goal = await create(env.main, "goals", "focus dashboard goal")
    await _focus(env.main, TASK, task)
    await _focus(env.main, GOAL, goal)

    dashboard = (await env.main.get("/api/context/dashboard")).json()
    analysis = (await env.main.get("/api/context/analysis")).json()

    assert dashboard["tasks"]["current_focus"] == task
    assert dashboard["goals"]["primary_focus"] == goal
    assert analysis["top_priorities"]["task_focus"] == task
    assert analysis["top_priorities"]["goal_focus"] == goal


async def test_the_right_now_card_names_the_primary_goal_by_its_title(env: Env) -> None:
    await _clear_all(env)
    goal = await create(env.main, "goals", "focus right now goal")
    await _focus(env.main, GOAL, goal)

    card = await env.main.get("/insights/hub/right-now")

    assert card.status_code == 200, card.text[:300]
    assert "focus right now goal" in card.text
    assert goal not in card.text.replace(f"uid={goal}", "")

    await _set_status(env.main, GOAL, goal, EntityStatus.COMPLETED)
    # A status change drops the cached context after its debounce; read past it.
    await env.services.user.invalidate_context(UIDS["main"], immediate=True)
    card = await env.main.get("/insights/hub/right-now")
    assert "focus right now goal" not in card.text


async def test_the_daily_plan_says_aligned_only_when_a_planned_task_serves_the_primary_goal(
    env: Env,
) -> None:
    plan_client = env.clients["plan"]
    user = env.services.user
    goal = await create(plan_client, "goals", "focus plan primary goal")
    unrelated = await create(plan_client, "tasks", "focus plan unrelated task", priority="high")
    await _focus(plan_client, GOAL, goal)

    plan = await user.get_daily_work_plan(UIDS["plan"])
    assert plan.is_ok, plan
    assert unrelated in plan.value.tasks, plan.value
    assert "General task completion focus" in plan.value.rationale
    assert "Tasks aligned with primary goal" not in plan.value.rationale

    serving = await create(plan_client, "tasks", "focus plan serving task", priority="high")
    linked = await plan_client.post(
        "/api/tasks/link-goal", json={"task_uid": serving, "goal_uid": goal}
    )
    assert linked.status_code == 200, linked.text[:300]

    plan = await user.get_daily_work_plan(UIDS["plan"])
    assert plan.is_ok, plan
    assert serving in plan.value.tasks, plan.value
    assert "Tasks aligned with primary goal" in plan.value.rationale

    assert (await _press(plan_client, GOAL, goal, clear=True)).status_code == 200
    plan = await user.get_daily_work_plan(UIDS["plan"])
    assert "General task completion focus" in plan.value.rationale


# ---------------------------------------------------------------------------
# One at a time, under concurrency
# ---------------------------------------------------------------------------


async def test_two_moves_at_once_leave_one_focus(env: Env) -> None:
    race = env.clients["race"]
    first = await create(race, "tasks", "focus race first task")
    second = await create(race, "tasks", "focus race second task")
    won = {first: 0, second: 0}

    with _statements_a_deadlock_ended() as resent:
        for round_number in range(RACE_ROUNDS):
            await _clear_all(env, "race")
            answers = await asyncio.gather(_press(race, TASK, first), _press(race, TASK, second))
            assert [answer.status_code for answer in answers] == [200, 200], round_number
            held = await _edges(env, "race")
            assert len(held) == 1, (round_number, held)
            won[held[0][1]] += 1

    assert resent == [], (won, resent)


_UNLOCKED_MOVE = f"""
MATCH (u:User {{uid: $user}})
MATCH (u)-[:OWNS]->(t:Entity:Task {{uid: $task}})
OPTIONAL MATCH (u)-[old:{FOCUSES_ON}]->(other:Task) WHERE other <> t
DELETE old
WITH DISTINCT u, t
MERGE (u)-[r:{FOCUSES_ON}]->(t)
RETURN t.uid AS uid
"""


async def test_the_same_move_without_the_users_lock_leaves_two(env: Env) -> None:
    """The control: the rig sees the fault the lock prevents."""
    race = env.clients["race"]
    first = await create(race, "tasks", "focus control first task")
    second = await create(race, "tasks", "focus control second task")

    async def unlocked(task: str) -> None:
        async with env.driver.session() as session:
            tx = await session.begin_transaction()
            await (await tx.run(_UNLOCKED_MOVE, user=UIDS["race"], task=task)).consume()
            await tx.commit()

    # Stops at the first round that shows the fault; a pair the server happens to
    # run one after the other shows nothing, so the control is given many rounds.
    rounds_with_two = 0
    for _ in range(RACE_ROUNDS * 5):
        await _clear_all(env, "race")
        await asyncio.gather(unlocked(first), unlocked(second))
        if len(await _edges(env, "race")) == 2:
            rounds_with_two += 1
            break
    await _clear_all(env, "race")

    assert rounds_with_two == 1


async def test_a_task_deleted_under_a_waiting_move_is_nothing_to_focus_on(env: Env) -> None:
    """At the statements, with no ownership read between them: the move waits on the
    user's lock while the delete removes the task it has matched, and the server ends
    the move with ``EntityNotFound``. The backend answers that as the task not being
    there, which the door answers as not found."""
    race = env.clients["race"]
    backends = build_production_backends(env.driver)
    users, tasks = backends["users_backend"], backends["tasks_backend"]
    answers = {"moved": 0, "nothing there": 0}

    with _statements_a_deadlock_ended() as resent:
        for round_number in range(RACE_ROUNDS * 3):
            await _clear_all(env, "race")
            target = await create(race, "tasks", f"focus deleted under move {round_number}")
            move, deleted = await asyncio.gather(
                users.move_focus(UIDS["race"], target, TASK, now_utc()),
                tasks.delete(target, cascade=True),
            )
            assert move.is_ok, (round_number, move)
            assert deleted.is_ok, (round_number, deleted)
            if move.value is None:
                answers["nothing there"] += 1
            else:
                # The write's own answer: it was the focus when the statement ended.
                assert move.value["is_focus"], (round_number, move.value)
                answers["moved"] += 1
            assert await _edges(env, "race") == [], round_number

    print(f"FOCUS DELETE UNDER MOVE answers {answers}; sent again {len(resent)}")
    assert sum(answers.values()) == RACE_ROUNDS * 3


async def test_a_move_is_decided_by_the_status_it_reads_under_the_things_lock(env: Env) -> None:
    """A completion that holds the task while the move arrives: the move waits for it,
    reads the finished status and writes nothing. Read before the lock, the status would
    be the open one, and the move would take the older focus away and answer refused."""
    race = env.clients["race"]
    await _clear_all(env, "race")
    held = await create(race, "tasks", "focus kept while another is completed")
    target = await create(race, "tasks", "focus target completed under the move")
    await _focus(race, TASK, held)
    users = build_production_backends(env.driver)["users_backend"]

    async with env.driver.session() as session:
        completing = await session.begin_transaction()
        await (
            await completing.run(
                "MATCH (t:Entity {uid: $uid}) SET t.status = $status",
                uid=target,
                status=EntityStatus.COMPLETED.value,
            )
        ).consume()
        moving = asyncio.ensure_future(users.move_focus(UIDS["race"], target, TASK, now_utc()))
        await asyncio.sleep(0.5)
        assert not moving.done(), "the move waits for the task's lock"
        await completing.commit()
    moved = await moving

    assert moved.is_ok and moved.value is not None, moved
    assert (moved.value["eligible"], moved.value["other_uid"]) == (False, held)
    assert await _edges(env, "race") == [("Task", held)]


async def _upsert_as_a_vault_file(env: Env, user: str, uid: str, title: str) -> str:
    """The statement a vault sync upserts a task file's node with, in an explicit
    transaction (the vault's own kind, which no driver sends again): ``ok`` or the
    server's error code."""
    template = build_node_upsert_template("Task", "Entity").template
    async with env.driver.session() as session:
        tx = await session.begin_transaction()
        try:
            await (
                await tx.run(
                    template,
                    {
                        "items": [
                            {
                                "uid": uid,
                                "_node_props": {
                                    "uid": uid,
                                    "title": title,
                                    "user_uid": UIDS[user],
                                    "entity_type": "task",
                                    "status": EntityStatus.ACTIVE.value,
                                },
                            }
                        ],
                        "owns_timestamp": "2026-01-01T00:00:00+00:00",
                        "create_marker": "focus-mix",
                    },
                )
            ).consume()
            await tx.commit()
        except Neo4jError as error:
            await tx.rollback()
            return str(error.code).rsplit(".", 1)[-1]
    return "ok"


async def test_a_move_beside_each_other_write_never_ends_in_an_error(env: Env) -> None:
    """The move against the writes that touch the same user and task at the same
    instant: finishing it, deleting it, a vault sync's upsert of it, a pin of it, and
    the creation of another task. A statement the server ends for a deadlock is sent
    again by the driver; no request here may end in an error after that."""
    race = env.clients["race"]
    await _clear_all(env, "race")
    anchor = await create(race, "tasks", "focus mix anchor task")
    names = ("complete", "delete", "create", "pin", "vault upsert")
    sent_again: dict[str, int] = {}
    answers: dict[str, dict[int, int]] = {name: {} for name in names}
    upsert_ended: dict[str, int] = {}

    async def round_of(name: str, round_number: int) -> None:
        target = await create(race, "tasks", f"focus mix {name} {round_number}")
        beside: Awaitable[httpx.Response | str]
        if name == "complete":
            beside = race.post(
                f"/api/tasks/{target}/status", data={"status": EntityStatus.COMPLETED.value}
            )
            allowed, beside_ok = {200, 422}, {200}
        elif name == "delete":
            beside = race.post(f"/api/tasks/delete?uid={target}")
            allowed, beside_ok = {200, 404}, {200}
        elif name == "create":
            beside = race.post(
                "/api/tasks/create", json={"title": f"focus mix made {round_number}"}
            )
            allowed, beside_ok = {200}, {201}
        elif name == "pin":
            beside = race.post("/api/user/pins", json={"entity_uid": target})
            allowed, beside_ok = {200}, {200}
        else:
            beside = _upsert_as_a_vault_file(env, "race", target, f"focus mix {name}")
            allowed, beside_ok = {200}, set()
        before = await _edges(env, "race")
        pressing = asyncio.ensure_future(_press(race, TASK, target))
        other = await beside
        move = await pressing
        assert move.status_code in allowed, (name, round_number, move.text[:300])
        answers[name][move.status_code] = answers[name].get(move.status_code, 0) + 1
        if isinstance(other, str):
            upsert_ended[other] = upsert_ended.get(other, 0) + 1
        else:
            assert other.status_code in beside_ok, (name, round_number, other.text[:300])
        held = await _edges(env, "race")
        if name == "delete":
            # The move's answer is its write's: moved and then deleted (the edge went
            # with the task), or deleted first (nothing written, the older focus stands).
            assert held == ([] if move.status_code == 200 else before), (name, round_number)
        elif move.status_code == 200:
            assert held == [("Task", target)], (name, round_number, held)
        else:
            # Refused: the task was finished first, and the older focus stands.
            assert held == before, (name, round_number, held)
        if name == "complete":
            assert (await _read(env, "race"))["standard"] == (None, None)

    for name in names:
        with _statements_a_deadlock_ended() as resent:
            for round_number in range(RACE_ROUNDS):
                await round_of(name, round_number)
        sent_again[name] = len(resent)

    print(f"FOCUS MIX answers {answers}; sent again {sent_again}; vault upsert {upsert_ended}")
    assert anchor  # the learner keeps one task no round touches
    assert set(upsert_ended) <= {"ok", "DeadlockDetected"}, upsert_ended
