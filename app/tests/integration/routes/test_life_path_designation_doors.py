"""A learner has one life path, whatever two requests at once do: the doors.

Two doors designate a life path, the recommendation card's form
(``POST /lifepath/designate``) and the JSON API (``POST /api/lifepath/designate``). Each
stores the designation, calculates the learner's alignment with the path and stores the
score on the designation. Two requests at once each run all of it, so the second's
designation can land between any two steps of the first.

The statement itself, and the same writes on a driver that sends nothing again, are in
``tests/integration/test_one_life_path_at_once.py``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from structlog.testing import capture_logs

from adapters.persistence.neo4j.timed_driver import SENT_AGAIN
from core.ports.query_types import LifePathAlignmentResult
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import now_utc
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import seed_published_learning_path, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx
    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp
    from core.services.user.unified_user_context import UserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzlifepathdoors"
USER = seed_user_uid(MARK)
FIRST, SECOND = f"lp.{MARK}.first", f"lp.{MARK}.second"
RACE_ROUNDS = 12
HTMX = {"HX-Request": "true"}


@dataclass(frozen=True)
class Env:
    client: httpx.AsyncClient
    services: Any  # boundary: the composed Services container
    driver: AsyncDriver


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    async with signed_in_client(skuel_app, USER, MARK) as client:
        for path in (FIRST, SECOND):
            await seed_published_learning_path(services.neo4j_driver, path, path)
        yield Env(client=client, services=services, driver=services.neo4j_driver)


async def _press_card(env: Env, path: str) -> httpx.Response:
    return await env.client.post("/lifepath/designate", data={"life_path_uid": path}, headers=HTMX)


async def _call_api(env: Env, path: str) -> httpx.Response:
    return await env.client.post("/api/lifepath/designate", json={"life_path_uid": path})


async def _held(env: Env) -> list[dict[str, Any]]:  # boundary: raw rows
    """Every life path the user holds, and what its edge carries."""
    async with env.driver.session() as session:
        result = await session.run(
            "MATCH (:User {uid: $user})-[r:ULTIMATE_PATH]->(p) "
            "RETURN p.uid AS path, r.designated_at AS at, r.alignment_score AS score",
            user=USER,
        )
        return [dict(row) async for row in result]


async def _snapshots(env: Env) -> list[str]:
    """The paths the user has an alignment snapshot of."""
    async with env.driver.session() as session:
        result = await session.run(
            "MATCH (:User {uid: $user})-[:ALIGNMENT_SNAPSHOT]->(p) RETURN p.uid AS path",
            user=USER,
        )
        return [row["path"] async for row in result]


async def _start_with_none(env: Env) -> None:
    async with env.driver.session() as session:
        await (
            await session.run(
                "MATCH (:User {uid: $user})-[r:ULTIMATE_PATH|ALIGNMENT_SNAPSHOT]->() DELETE r",
                user=USER,
            )
        ).consume()
    await env.services.user.invalidate_context(USER, immediate=True)


async def _cached_context(env: Env) -> UserContext:
    """The context as the header, the hub's cards and the daily plan read it: from the
    cache while it holds one."""
    context = await env.services.user.get_rich_unified_context(USER)
    assert context.is_ok, context
    return context.value


async def test_two_designations_at_once_leave_one_life_path_and_no_refusal(env: Env) -> None:
    with capture_logs() as logs:
        for round_number in range(RACE_ROUNDS):
            await _start_with_none(env)

            card, api = await asyncio.gather(_press_card(env, FIRST), _call_api(env, SECOND))

            assert (card.status_code, api.status_code) == (200, 200), (round_number, api.text[:300])
            assert card.headers["HX-Redirect"] == "/lifepath/alignment", round_number
            assert api.json()["designation"]["life_path_uid"] == SECOND, round_number
            held = await _held(env)
            assert len(held) == 1, (round_number, held)
            assert held[0]["path"] in (FIRST, SECOND), round_number
            assert (await _cached_context(env)).life_path_uid == held[0]["path"], round_number

    # The app's driver sends a statement again when the server ends it for a deadlock.
    assert [line for line in logs if line.get("event") == SENT_AGAIN] == []


async def test_the_next_read_of_the_context_holds_the_new_life_path_and_its_score(
    env: Env,
) -> None:
    await _start_with_none(env)
    assert (await _call_api(env, FIRST)).status_code == 200
    before = await _cached_context(env)
    assert before.life_path_uid == FIRST

    answer = await _call_api(env, SECOND)

    after = await _cached_context(env)
    assert after.life_path_uid == SECOND
    assert after.life_path_alignment_score == answer.json()["alignment"]["alignment_score"]


async def test_a_context_built_between_the_two_writes_does_not_outlive_the_second(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page read after the designation and before its score caches a context with the
    path and no score; the next read has both."""
    await _start_with_none(env)
    calculate = env.services.lifepath.alignment.calculate_alignment
    between: list[tuple[str | None, float]] = []

    async def read_meanwhile(context: UserContext) -> Result[LifePathAlignmentResult]:
        cached = await _cached_context(env)
        between.append((cached.life_path_uid, cached.life_path_alignment_score))
        return await calculate(context)

    monkeypatch.setattr(env.services.lifepath.alignment, "calculate_alignment", read_meanwhile)
    answer = await _call_api(env, FIRST)

    score = answer.json()["alignment"]["alignment_score"]
    assert between == [(FIRST, 0.0)]
    assert score > 0
    assert (await _cached_context(env)).life_path_alignment_score == score


async def test_a_designation_whose_score_is_refused_is_still_the_contexts_life_path(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _start_with_none(env)
    assert (await _call_api(env, FIRST)).status_code == 200
    assert (await _cached_context(env)).life_path_uid == FIRST

    async def refused(_context: UserContext) -> Result[LifePathAlignmentResult]:
        return Result.fail(Errors.database("calculate_alignment", "the read failed"))

    monkeypatch.setattr(env.services.lifepath.alignment, "calculate_alignment", refused)
    assert (await _call_api(env, SECOND)).status_code >= 500

    assert [edge["path"] for edge in await _held(env)] == [SECOND]
    assert (await _cached_context(env)).life_path_uid == SECOND


async def test_a_score_calculated_for_a_replaced_path_is_stored_nowhere(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another request designates SECOND after this one has calculated its alignment with
    FIRST and before it stores it."""
    await _start_with_none(env)
    calculate = env.services.lifepath.alignment.calculate_alignment
    scored: list[str | None] = []

    async def overtaken(context: UserContext) -> Result[LifePathAlignmentResult]:
        alignment = await calculate(context)
        scored.append(alignment.value["life_path_uid"])
        assert (await env.services.lifepath.core.designate_life_path(USER, SECOND)).is_ok
        return alignment

    monkeypatch.setattr(env.services.lifepath.alignment, "calculate_alignment", overtaken)
    answer = await _call_api(env, FIRST)

    assert answer.status_code == 200, answer.text[:300]
    assert scored == [FIRST]
    assert [(edge["path"], edge["score"]) for edge in await _held(env)] == [(SECOND, None)]
    assert await _snapshots(env) == []


async def test_a_score_calculated_for_the_path_that_replaced_it_is_stored_on_that_path(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another request designates SECOND before this one, for FIRST, calculates: the
    calculation reads SECOND, and its score is SECOND's."""
    await _start_with_none(env)
    calculate = env.services.lifepath.alignment.calculate_alignment

    async def overtaken(context: UserContext) -> Result[LifePathAlignmentResult]:
        assert (await env.services.lifepath.core.designate_life_path(USER, SECOND)).is_ok
        return await calculate(context)

    monkeypatch.setattr(env.services.lifepath.alignment, "calculate_alignment", overtaken)
    answer = await _call_api(env, FIRST)

    assert answer.status_code == 200, answer.text[:300]
    alignment = answer.json()["alignment"]
    assert alignment["life_path_uid"] == SECOND
    assert [(edge["path"], edge["score"]) for edge in await _held(env)] == [
        (SECOND, alignment["alignment_score"])
    ]
    assert await _snapshots(env) == [SECOND]


async def test_the_date_is_an_aware_instant_and_a_second_press_answers_the_first(
    env: Env,
) -> None:
    await _start_with_none(env)

    first = (await _call_api(env, FIRST)).json()["designation"]["designated_at"]
    again = (await _call_api(env, FIRST)).json()["designation"]["designated_at"]

    assert first == again == (await _held(env))[0]["at"]
    stamp = datetime.fromisoformat(first)
    assert stamp.utcoffset() == timedelta(0)
    assert abs(now_utc() - stamp) < timedelta(minutes=5)
