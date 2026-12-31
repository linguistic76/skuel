"""End-to-end Ku Studying / Understood lifecycle, 5-Ku cap atomicity, and cache invalidation.

Verifies against the real composed app and Neo4j graph:
1. Mastering 5 Kus retires every IN_PROGRESS edge and allows studying a 6th Ku.
2. Studying 5 active Kus refuses a 6th with HTTP 422, ``X-SKUEL-Refusal: rendered``,
   a visible ``role="alert"`` message, no written edge, and unchecked buttons — while
   re-posting Studying on an already-studying Ku succeeds idempotently (200).
3. Studying an already-mastered Ku is refused (422) with no IN_PROGRESS edge written
   and keeps Understood active.
4. Pre-existing leftover IN_PROGRESS edges on mastered Kus do not count toward the
   5-Ku studying cap.
5. Marking a Ku as Studying drops a warm cached ``UserContext`` so
   ``get_rich_unified_context`` immediately lists it in ``in_progress_knowledge_uids``
   with ``knowledge_mastery[uid] == 0.0`` (not the ``0.1`` fallback from property mismatch).
6. Concurrent ``mark-studying`` requests at count 4 serialize under ``LOCK_LEARNER`` and
   never exceed 5 ``IN_PROGRESS`` edges.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER, REFUSAL_RENDERED
from core.models.type_hints import UserUID
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

DEBOUNCE_SECONDS = 0.1


async def _seed_kus(driver: Any, mark: str, count: int) -> list[str]:  # boundary: neo4j driver
    uids = [f"ku.{mark}.k{i:02d}" for i in range(1, count + 1)]
    async with driver.session() as session:
        await session.run(
            """
            UNWIND $uids AS uid
            CREATE (:Entity:Ku {
                uid: uid,
                entity_type: 'ku',
                title: uid,
                status: 'active',
                publication_state: 'published',
                created_at: datetime(),
                updated_at: datetime()
            })
            """,
            uids=uids,
        )
    return uids


async def _edges_by_type(
    driver: Any,  # boundary: neo4j driver
    user_uid: str,
) -> dict[str, set[str]]:
    async with driver.session() as session:
        res = await session.run(
            """
            MATCH (:User {uid: $user})-[r:IN_PROGRESS|MASTERED]->(k:Entity:Ku)
            RETURN type(r) AS edge, k.uid AS ku_uid
            """,
            user=user_uid,
        )
        grouped: dict[str, set[str]] = {"IN_PROGRESS": set(), "MASTERED": set()}
        async for row in res:
            grouped[row["edge"]].add(row["ku_uid"])
        return grouped


async def _settled(services: Any) -> None:  # boundary: composed Services container
    await services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
    await asyncio.sleep(DEBOUNCE_SECONDS * 5)


async def test_mastering_five_kus_frees_all_slots_and_allows_sixth(
    skuel_app: FastHTMLApp,
) -> None:
    mark = "zzzkucapfree"
    user_uid = UserUID(seed_user_uid(mark))
    driver = skuel_app.state.services.neo4j_driver

    async with signed_in_client(skuel_app, user_uid, mark) as client:
        kus = await _seed_kus(driver, mark, 6)

        for ku_uid in kus[:5]:
            r1 = await client.post(f"/api/ku/{ku_uid}/mark-studying")
            assert r1.status_code == 200, r1.text
            r2 = await client.post(f"/api/ku/{ku_uid}/mark-understood")
            assert r2.status_code == 200, r2.text

        edges = await _edges_by_type(driver, user_uid)
        assert edges["IN_PROGRESS"] == set()
        assert edges["MASTERED"] == set(kus[:5])

        sixth = await client.post(f"/api/ku/{kus[5]}/mark-studying")
        assert sixth.status_code == 200, sixth.text
        assert 'id="ku-status-control"' in sixth.text
        assert 'aria-checked="true"' in sixth.text

        edges_after = await _edges_by_type(driver, user_uid)
        assert edges_after["IN_PROGRESS"] == {kus[5]}


async def test_five_active_studying_refuses_sixth_and_keeps_reclick_idempotent(
    skuel_app: FastHTMLApp,
) -> None:
    mark = "zzzkucap5"
    user_uid = UserUID(seed_user_uid(mark))
    driver = skuel_app.state.services.neo4j_driver

    async with signed_in_client(skuel_app, user_uid, mark) as client:
        kus = await _seed_kus(driver, mark, 6)

        for ku_uid in kus[:5]:
            r = await client.post(f"/api/ku/{ku_uid}/mark-studying")
            assert r.status_code == 200, r.text

        # Re-posting Studying on an already-studying Ku at count 5 succeeds idempotently.
        reclick = await client.post(f"/api/ku/{kus[0]}/mark-studying")
        assert reclick.status_code == 200, reclick.text
        assert 'aria-checked="true"' in reclick.text

        # A 6th distinct Ku is refused cleanly with visible feedback and no edge written.
        refused = await client.post(f"/api/ku/{kus[5]}/mark-studying")
        assert refused.status_code == 422, refused.text
        assert refused.headers.get(REFUSAL_HEADER) == REFUSAL_RENDERED
        assert 'role="alert"' in refused.text
        assert "at most 5" in refused.text
        assert 'aria-checked="true"' not in refused.text

        edges = await _edges_by_type(driver, user_uid)
        assert edges["IN_PROGRESS"] == set(kus[:5])


async def test_studying_an_already_mastered_ku_is_refused_cleanly(
    skuel_app: FastHTMLApp,
) -> None:
    mark = "zzzkumastref"
    user_uid = UserUID(seed_user_uid(mark))
    driver = skuel_app.state.services.neo4j_driver

    async with signed_in_client(skuel_app, user_uid, mark) as client:
        [ku_uid] = await _seed_kus(driver, mark, 1)

        done = await client.post(f"/api/ku/{ku_uid}/mark-understood")
        assert done.status_code == 200, done.text

        refused = await client.post(f"/api/ku/{ku_uid}/mark-studying")
        assert refused.status_code == 422, refused.text
        assert refused.headers.get(REFUSAL_HEADER) == REFUSAL_RENDERED
        assert 'role="alert"' in refused.text
        assert "Understood" in refused.text
        assert 'aria-checked="true"' in refused.text

        edges = await _edges_by_type(driver, user_uid)
        assert edges["IN_PROGRESS"] == set()
        assert edges["MASTERED"] == {ku_uid}


async def test_preexisting_leftover_in_progress_on_mastered_kus_ignored_by_cap(
    skuel_app: FastHTMLApp,
) -> None:
    mark = "zzzkulegacy"
    user_uid = UserUID(seed_user_uid(mark))
    services = skuel_app.state.services
    driver = services.neo4j_driver

    async with signed_in_client(skuel_app, user_uid, mark) as client:
        kus = await _seed_kus(driver, mark, 6)

        # Simulate pre-existing graph data where 5 mastered Kus still carry IN_PROGRESS.
        async with driver.session() as session:
            await session.run(
                """
                MATCH (u:User {uid: $user})
                UNWIND $uids AS ku_uid
                MATCH (k:Entity:Ku {uid: ku_uid})
                CREATE (u)-[:MASTERED {mastery_score: 0.7}]->(k)
                CREATE (u)-[:IN_PROGRESS {progress_score: 0.0}]->(k)
                """,
                user=user_uid,
                uids=kus[:5],
            )

        count_res = await services.ku.count_studying_kus(user_uid)
        assert count_res.is_ok and count_res.value == 0

        sixth = await client.post(f"/api/ku/{kus[5]}/mark-studying")
        assert sixth.status_code == 200, sixth.text


async def test_mark_studying_invalidates_warm_context_and_aligns_progress_property(
    skuel_app: FastHTMLApp,
) -> None:
    mark = "zzzkucache"
    user_uid = UserUID(seed_user_uid(mark))
    services = skuel_app.state.services
    driver = services.neo4j_driver

    async with signed_in_client(skuel_app, user_uid, mark) as client:
        [ku_uid] = await _seed_kus(driver, mark, 1)

        # Warm the UserContext cache before marking Studying.
        await _settled(services)
        warm = await services.user.get_rich_unified_context(user_uid)
        assert warm.is_ok, warm
        await _settled(services)
        assert services.user.peek_cached_context(user_uid) is warm.value
        assert ku_uid not in warm.value.in_progress_knowledge_uids

        # Mark Studying through the real HTTP door — immediate invalidation drops
        # the warm cache before the POST returns (no debounce sleep required).
        resp = await client.post(f"/api/ku/{ku_uid}/mark-studying")
        assert resp.status_code == 200, resp.text
        assert services.user.peek_cached_context(user_uid) is None

        refreshed = await services.user.get_rich_unified_context(user_uid)
        assert refreshed.is_ok, refreshed
        assert refreshed.value is not warm.value
        assert ku_uid in refreshed.value.in_progress_knowledge_uids
        # Must read r.progress = 0.0, not the 0.1 last-resort fallback.
        assert refreshed.value.knowledge_mastery[ku_uid] == 0.0

        # Admin KU detail also reads the aligned progress property.
        admin_detail = await services.admin_stats.get_user_ku_detail(user_uid)
        assert admin_detail.is_ok, admin_detail
        in_prog = {row["uid"]: row for row in admin_detail.value["in_progress"]}
        assert in_prog[ku_uid]["progress_score"] == 0.0


async def test_concurrent_mark_studying_at_count_four_never_exceeds_cap(
    skuel_app: FastHTMLApp,
) -> None:
    mark = "zzzkuconc"
    user_uid = UserUID(seed_user_uid(mark))
    driver = skuel_app.state.services.neo4j_driver

    async with signed_in_client(skuel_app, user_uid, mark) as client:
        kus = await _seed_kus(driver, mark, 9)

        for ku_uid in kus[:4]:
            r = await client.post(f"/api/ku/{ku_uid}/mark-studying")
            assert r.status_code == 200, r.text

        # Race 5 distinct Kus simultaneously for the single remaining slot.
        responses = await asyncio.gather(
            *(client.post(f"/api/ku/{ku_uid}/mark-studying") for ku_uid in kus[4:])
        )
        statuses = sorted(r.status_code for r in responses)
        assert statuses == [200, 422, 422, 422, 422], statuses

        edges = await _edges_by_type(driver, user_uid)
        assert len(edges["IN_PROGRESS"]) == 5
