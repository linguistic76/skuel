"""
A step put in progress reaches the learner's cached context
===========================================================

The rich context is cached for five minutes and dropped when an event about its user is
published. Starting a step publishes ``PathStepEnrolled``, and three context fields read
what the start wrote:

    current_ps_uids             the steps the learner holds in progress
    current_path_steps          the same steps, each with its title and its paths
    current_learning_path_uid   the enrolled, uncompleted path holding the step most
                                recently put in progress; with none, the most recently
                                enrolled

One learner enrolled in two paths, the older ``A`` and the newer ``B``, each with one
step. The context is read through ``UserService.get_rich_unified_context``, the cached
read the pages make, until the cache holds it and nothing is about to drop it: warm, it
names no held step and path ``B``. The step of ``A`` is then started at the step page's
control, and the same cached read names it and path ``A``. The step of ``B`` is started
at the step list's Start button, and the read names both steps and path ``B``.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.type_hints import UserUID
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    seed_published_learning_path,
    seed_published_path_step,
    signed_in_client,
    write_edge,
)
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    import httpx

    from core.services.user.unified_user_context import RichUserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzstartcache"
USER = UserUID(seed_user_uid(MARK))
PATH_A, PATH_B = f"lp.{MARK}.a", f"lp.{MARK}.b"
STEP_A, STEP_B = f"ps.{MARK}.a1", f"ps.{MARK}.b1"
# The invalidation an event asks for runs after a 100 ms debounce.
DEBOUNCE_SECONDS = 0.1


async def _enroll(
    services: Any,  # boundary: the composed Services container
    client: httpx.AsyncClient,
    path: str,
    days: int,
) -> None:
    enrolled = await client.post(f"/api/pathways/enroll/{path}")
    assert enrolled.status_code == 200, enrolled.text[:300]
    async with services.neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (:User {uid: $user})-[r:ENROLLED_IN]->(:LearningPath {uid: $path})
            SET r.enrolled_at = datetime() - duration({days: $days})
            """,
            user=USER,
            path=path,
            days=days,
        )


async def _settled(services: Any) -> None:  # boundary: the composed Services container
    """Every published event handled, and every invalidation it asked for run."""
    await services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
    await asyncio.sleep(DEBOUNCE_SECONDS * 5)


async def _read(services: Any) -> RichUserContext:  # boundary: the composed Services container
    """The cached read the pages make."""
    context = await services.user.get_rich_unified_context(USER)
    assert context.is_ok, context
    return context.value


async def _warm(services: Any) -> RichUserContext:  # boundary: the composed Services container
    """The context as the cache holds it, with nothing about to drop it."""
    await _settled(services)
    context = await _read(services)
    await _settled(services)
    assert services.user.peek_cached_context(USER) is context, "the cache is not warm"
    assert await _read(services) is context
    return context


def _standing(context: RichUserContext) -> tuple[set[str], list[str], str | None]:
    return (
        set(context.current_ps_uids),
        sorted(item["uid"] for item in context.current_path_steps),
        context.current_learning_path_uid,
    )


async def test_a_step_put_in_progress_reaches_the_warm_cached_context(
    skuel_app: FastHTMLApp,
) -> None:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    async with signed_in_client(skuel_app, USER, MARK) as client:
        for path, step in ((PATH_A, STEP_A), (PATH_B, STEP_B)):
            await seed_published_learning_path(driver, path, path)
            await seed_published_path_step(driver, step, step)
            await write_edge(driver, path, "HAS_STEP", step, {"sequence": 0})
        await _enroll(services, client, PATH_A, days=10)
        await _enroll(services, client, PATH_B, days=1)

        assert _standing(await _warm(services)) == (set(), [], PATH_B)

        # The step page's control.
        started = await client.post(f"/explore/ps/{STEP_A}/progress", data={"state": "learning"})
        assert started.status_code == 200, started.text[:300]
        await _settled(services)
        assert _standing(await _read(services)) == ({STEP_A}, [STEP_A], PATH_A)

        assert _standing(await _warm(services)) == ({STEP_A}, [STEP_A], PATH_A)

        # The step list's Start button.
        started = await client.post(f"/api/path-steps/{STEP_B}/start")
        assert started.status_code == 200, started.text[:300]
        assert "In Progress" in started.text, started.text[:300]
        await _settled(services)
        assert _standing(await _read(services)) == (
            {STEP_A, STEP_B},
            [STEP_A, STEP_B],
            PATH_B,
        )
