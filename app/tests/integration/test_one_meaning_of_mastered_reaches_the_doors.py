"""
Mastered and in progress mean the edge, from the real doors to their readers
============================================================================

    mastered      the learner holds a ``MASTERED`` edge to the Ku
    in progress   the learner holds an ``IN_PROGRESS`` edge to the Ku and no ``MASTERED``
                  edge

at both depths of the user context, whatever score the edge carries
(``core/models/pathways/knowledge_standing.py``).

Four learners over one curriculum, each seeded at the real doors: the Ku page's Studying
and Understood buttons, the pathways progress door, the writer the report pipeline calls,
and the goal create door.

    clicks   the Understood-only learner: Understood on ``c1k`` and ``c2k`` (the button
             scores 0.7), Studying on ``c-next``, whose one prerequisite is ``c1k``
    page     the Ku page's two orders: Studying then Understood (``both-su``, which
             retires ``IN_PROGRESS``) and Understood then Studying (``both-us``, where
             Studying is refused on an already-mastered Ku); beside them ``studying``
             and ``need-both``, which requires ``both-su``
    mix      pathways progress then Understood (``p09-then-u``, seeded with a legacy
             ``IN_PROGRESS`` edge beside ``MASTERED`` to pin that context readers still
             prefer ``MASTERED`` on pre-existing graphs); a report's mastery scored 0.4
             (``r04``) and one scored 0.95 (``r095``); the pathways door's progress at
             0.9 (``p09``) and at 0.3 (``p03``); a ``MASTERED`` edge holding no score
             (``unscored``: no door writes one); a goal requiring ``r04``, ``p09`` and
             ``goal-only``
    empty    nothing

A fifth learner, ``momentum``, signs in inside the one test that reads the Insights card
"Am I living toward my life path?" before and after each of five Understood clicks.

The readers are the two contexts, the Insights cards "What should I learn next?" and
"What unlocks the most?", the daily plan's learning slot, the adaptive path door, the
grounding line Askesis opens with, the learning gaps behind a goal, the Ku substance
result and the two knowledge counts of the activity snapshot an admin reads.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import asyncio
import re
from contextlib import AsyncExitStack
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.services.askesis.grounding_projection import render_askesis_grounding
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client, write_edge
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx

    from core.services.user import UserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

USERS = ["clicks", "page", "mix", "empty"]
MARKS = {name: f"zzzomm{name}" for name in USERS}
UIDS = {name: seed_user_uid(MARKS[name]) for name in USERS}
# Every curriculum uid carries clicks' mark: clicks' client removes them on exit.
CUR = MARKS["clicks"]
# The pause after which a published event's invalidation drops the cached context.
INVALIDATOR_PAUSE_SECONDS = 0.1


def ku(name: str) -> str:
    return f"ku.{CUR}.{name}"


def ps(name: str) -> str:
    return f"ps.{CUR}.{name}"


def lp(name: str) -> str:
    return f"lp.{CUR}.{name}"


# step -> the Kus it composes
STEPS: dict[str, list[str]] = {
    "s-p03": ["p03"],
    "s-p09": ["p09", "p09-then-u"],
}
PATHS: dict[str, list[str]] = {"m": ["s-p03", "s-p09"]}
# The Kus that need ``c-next``: more than any other Ku of the graph has, so the reads
# that rank by what a Ku unlocks put it first.
NEEDS_C_NEXT = [f"after-{n}" for n in range(6)]
LOOSE = [
    "c1k",
    "c2k",
    "c-next",
    "studying",
    "both-su",
    "both-us",
    "need-both",
    "r04",
    "r095",
    "unscored",
    "goal-only",
    *NEEDS_C_NEXT,
]
# (dependent, prerequisite)
REQUIRES = [
    ("c-next", "c1k"),
    ("need-both", "both-su"),
    *((name, "c-next") for name in NEEDS_C_NEXT),
]

# learner -> (mastered, in progress), as the edges say
STANDING: dict[str, tuple[set[str], set[str]]] = {
    "clicks": ({"c1k", "c2k"}, {"c-next"}),
    "page": ({"both-su", "both-us"}, {"studying", "need-both"}),
    "mix": ({"p09-then-u", "r04", "r095", "unscored"}, {"p03", "p09"}),
    "empty": (set(), set()),
}
# learner -> the Kus holding both edges (only ``p09-then-u``, seeded directly to cover
# pre-existing graphs; the real Ku doors retire IN_PROGRESS on mastery and refuse
# Studying on a mastered Ku)
BOTH_EDGES: dict[str, set[str]] = {
    "clicks": set(),
    "page": set(),
    "mix": {"p09-then-u"},
    "empty": set(),
}


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        clients: dict[str, httpx.AsyncClient],
        goal_uid: str,
    ) -> None:
        self.services = services
        self.driver = services.neo4j_driver
        self.clients = clients
        self.goal_uid = goal_uid


async def _run(
    driver: Any,  # boundary: the app's driver
    query: str,
    **params: Any,  # boundary: Cypher parameters
) -> list[dict[str, Any]]:  # boundary: a record's columns
    async with driver.session() as session:
        return [dict(record) async for record in await session.run(query, **params)]


async def _seed_curriculum(driver: Any) -> None:  # boundary: the app's driver
    all_kus = sorted({k for kus in STEPS.values() for k in kus} | set(LOOSE))
    for label, entity_type, uids in (
        ("Ku", "ku", [ku(k) for k in all_kus]),
        ("PathStep", "path_step", [ps(s) for s in STEPS]),
        ("LearningPath", "learning_path", [lp(p) for p in PATHS]),
    ):
        await _run(
            driver,
            f"""
            UNWIND $uids AS uid
            CREATE (:Entity:{label} {{uid: uid, entity_type: $entity_type, title: uid,
                                     status: 'active', publication_state: 'published',
                                     created_at: datetime(), updated_at: datetime()}})
            """,
            uids=uids,
            entity_type=entity_type,
        )
    for step, kus in STEPS.items():
        for k in kus:
            await write_edge(driver, ps(step), "USES_KU", ku(k))
    for path, steps in PATHS.items():
        for sequence, step in enumerate(steps):
            await write_edge(driver, lp(path), "HAS_STEP", ps(step), {"sequence": sequence})
    for dependent, prerequisite in REQUIRES:
        await write_edge(
            driver, ku(dependent), "REQUIRES_KNOWLEDGE", ku(prerequisite), {"confidence": 1.0}
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    async with AsyncExitStack() as stack:
        clients = {
            name: await stack.enter_async_context(
                signed_in_client(skuel_app, UIDS[name], MARKS[name])
            )
            for name in USERS
        }
        # after the clients: a client removes every node carrying its mark as it opens
        await _seed_curriculum(driver)

        async def understood(user: str, name: str) -> None:
            marked = await clients[user].post(f"/api/ku/{ku(name)}/mark-understood")
            assert marked.status_code == 200, (user, name, marked.text[:300])

        async def studying(user: str, name: str) -> None:
            marked = await clients[user].post(f"/api/ku/{ku(name)}/mark-studying")
            assert marked.status_code == 200, (user, name, marked.text[:300])

        async def progress(user: str, step: str, level: float) -> None:
            started = await clients[user].post(
                f"/explore/ps/{ps(step)}/progress", data={"state": "learning"}
            )
            assert started.status_code == 200, (user, step, started.text[:300])
            progressed = await clients[user].post(
                "/api/pathways/progress",
                json={"step_uid": ps(step), "mastery_level": level, "completed": False},
            )
            assert progressed.status_code == 201, (user, step, progressed.text[:300])

        async def reported(user: str, name: str, score: float) -> None:
            # The writer a report's mastery goes through, called as the pipeline calls it.
            written = await services.ps.mastery.mark_mastered(
                UIDS[user], ku(name), score, "ku_approval"
            )
            assert written.is_ok, written

        await understood("clicks", "c1k")
        await understood("clicks", "c2k")
        await studying("clicks", "c-next")

        await studying("page", "studying")
        await studying("page", "both-su")
        await understood("page", "both-su")
        await understood("page", "both-us")
        refused = await clients["page"].post(f"/api/ku/{ku('both-us')}/mark-studying")
        assert refused.status_code == 422, refused.text[:300]
        await studying("page", "need-both")

        enrolled = await clients["mix"].post(f"/api/pathways/enroll/{lp('m')}")
        assert enrolled.status_code == 200, enrolled.text[:300]
        await progress("mix", "s-p03", 0.3)
        await progress("mix", "s-p09", 0.9)
        await understood("mix", "p09-then-u")
        # Seed a legacy IN_PROGRESS edge beside MASTERED (no door leaves both edges
        # anymore) so the context-reader invariant for pre-existing graphs stays pinned.
        await _run(
            driver,
            "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku}) "
            "CREATE (u)-[:IN_PROGRESS {progress: 0.9}]->(k)",
            user=UIDS["mix"],
            ku=ku("p09-then-u"),
        )
        await reported("mix", "r04", 0.4)
        await reported("mix", "r095", 0.95)
        await _run(
            driver,
            "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku}) CREATE (u)-[:MASTERED]->(k)",
            user=UIDS["mix"],
            ku=ku("unscored"),
        )
        goal_uid = await create(
            clients["mix"],
            "goals",
            f"{CUR} goal",
            required_knowledge_uids=[ku("r04"), ku("p09"), ku("goal-only")],
        )
        await services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
        for name in USERS:
            await services.user.activity.invalidate_context(UIDS[name], immediate=True)

        yield Env(services, clients, goal_uid)


async def _standard(env: Env, user: str) -> UserContext:
    built = await env.services.context.context_builder.build(UIDS[user])
    assert built.is_ok, built
    return built.value


async def _rich(env: Env, user: str) -> UserContext:
    built = await env.services.context.context_builder.build_rich(UIDS[user])
    assert built.is_ok, built
    return built.value


def _named(uids: Any) -> set[str]:  # boundary: any collection of this curriculum's Ku uids
    """The curriculum's names for a collection of its Ku uids."""
    prefix = ku("")
    return {uid.removeprefix(prefix) for uid in uids}


async def _page_text(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url)
    assert response.status_code == 200, (url, response.text[:300])
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", response.text)).strip()


# --------------------------------------------------------------------------------------
# what the doors left
# --------------------------------------------------------------------------------------


async def test_the_doors_left_the_edges_the_cases_need(env: Env) -> None:
    rows = await _run(
        env.driver,
        """
        MATCH (u:User)-[r:MASTERED|IN_PROGRESS]->(k:Entity:Ku)
        WHERE u.uid IN $users
        RETURN u.uid AS user, type(r) AS edge, k.uid AS ku,
               r.mastery_score AS mastery_score, r.progress AS progress
        """,
        users=list(UIDS.values()),
    )
    # boundary: a record's columns, by (learner, Ku) then edge
    held: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        name = next(n for n, uid in UIDS.items() if uid == row["user"])
        held.setdefault((name, _named([row["ku"]]).pop()), {})[row["edge"]] = row

    for user, names in BOTH_EDGES.items():
        both = {k for (who, k), edges in held.items() if who == user and len(edges) == 2}
        assert both == names, user
    # Ku page orders leave clean single edges: only MASTERED on both-su and both-us.
    assert set(held["page", "both-su"]) == {"MASTERED"}
    assert set(held["page", "both-us"]) == {"MASTERED"}
    # a MASTERED edge scored 0.4, one holding no score, an Understood
    assert held["mix", "r04"]["MASTERED"]["mastery_score"] == 0.4
    assert held["mix", "unscored"]["MASTERED"]["mastery_score"] is None
    assert held["clicks", "c1k"]["MASTERED"]["mastery_score"] == 0.7
    # an IN_PROGRESS edge scored 0.9, alone on its Ku and beside a MASTERED edge
    assert held["mix", "p09"] == {"IN_PROGRESS": held["mix", "p09"]["IN_PROGRESS"]}
    assert held["mix", "p09"]["IN_PROGRESS"]["progress"] == 0.9
    assert held["mix", "p09-then-u"]["IN_PROGRESS"]["progress"] == 0.9
    assert held["mix", "p09-then-u"]["MASTERED"]["mastery_score"] == 0.7


# --------------------------------------------------------------------------------------
# the two sets, at both depths
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("user", USERS)
async def test_both_depths_hold_the_edges_two_sets(env: Env, user: str) -> None:
    mastered, in_progress = STANDING[user]

    for context in (await _standard(env, user), await _rich(env, user)):
        assert _named(context.mastered_knowledge_uids) == mastered
        assert _named(context.in_progress_knowledge_uids) == in_progress
        assert context.mastered_knowledge_uids & context.in_progress_knowledge_uids == set()


@pytest.mark.parametrize(
    ("user", "name"),
    [("page", "both-su"), ("page", "both-us"), ("mix", "p09-then-u")],
    ids=["studying-then-understood", "understood-then-studying", "progress-then-understood"],
)
async def test_a_ku_left_holding_both_edges_is_mastered_and_only_mastered(
    env: Env, user: str, name: str
) -> None:
    for context in (await _standard(env, user), await _rich(env, user)):
        assert ku(name) in context.mastered_knowledge_uids
        assert ku(name) not in context.in_progress_knowledge_uids


async def test_the_score_says_how_well_and_never_whether(env: Env) -> None:
    standard, rich = await _standard(env, "mix"), await _rich(env, "mix")

    # mastered at 0.4 and with no score; in progress at 0.9
    for context in (standard, rich):
        assert {ku("r04"), ku("unscored")} <= context.mastered_knowledge_uids
        assert ku("p09") in context.in_progress_knowledge_uids
    assert rich.knowledge_mastery[ku("r04")] == 0.4
    assert rich.knowledge_mastery[ku("p09")] == 0.9
    assert rich.knowledge_mastery[ku("unscored")] == 1.0
    assert standard.knowledge_mastery[ku("unscored")] == 1.0
    # the both-edge Ku is read by its MASTERED edge: 0.7, not the 0.9 it was studied to
    assert rich.knowledge_mastery[ku("p09-then-u")] == 0.7
    assert standard.knowledge_mastery[ku("p09-then-u")] == 0.7


@pytest.mark.parametrize(
    ("user", "counts"),
    [
        # two Understood (0.7) and one in study: a cut of the score at 0.8 counts 0 and 3
        ("clicks", (2, 1)),
        # four mastered (two of them scored 0.4 and 0.7), two in study (one scored 0.9)
        ("mix", (4, 2)),
    ],
)
async def test_the_admins_activity_snapshot_counts_the_two_sets(
    env: Env, user: str, counts: tuple[int, int]
) -> None:
    context = await _rich(env, user)

    result = await env.services.activity_report.create_snapshot(
        context, "7d", domains=["knowledge"], admin_uid=seed_user_uid(f"{CUR}_admin")
    )

    assert result.is_ok, result
    knowledge = result.value["domains"]["knowledge"]
    assert (knowledge["mastered_count"], knowledge["in_progress_count"]) == counts


async def test_the_score_map_holds_both_sets_at_rich_depth_and_the_mastered_at_standard(
    env: Env,
) -> None:
    for user in USERS:
        standard, rich = await _standard(env, user), await _rich(env, user)
        assert set(standard.knowledge_mastery) == standard.mastered_knowledge_uids
        assert set(rich.knowledge_mastery) == (
            rich.mastered_knowledge_uids | rich.in_progress_knowledge_uids
        )


async def test_a_learner_with_no_edge_holds_nothing(env: Env) -> None:
    for context in (await _standard(env, "empty"), await _rich(env, "empty")):
        assert context.mastered_knowledge_uids == set()
        assert context.in_progress_knowledge_uids == set()
        assert context.knowledge_mastery == {}


# --------------------------------------------------------------------------------------
# the readers: the Understood-only learner
# --------------------------------------------------------------------------------------


async def test_understood_knowledge_is_mastered_not_a_block(env: Env) -> None:
    context = await _rich(env, "clicks")

    # the Ku in study needs one the learner marked Understood, which scores 0.7
    assert context.ku_prerequisites[ku("c-next")] == {ku("c1k")}
    assert context.knowledge_mastery[ku("c1k")] == 0.7
    assert context.is_blocked is False
    assert context.unmet_prerequisites_by_ku() == {}
    assert _named(context.get_ready_to_learn()) == {"c-next"}
    assert _named(context.recently_mastered_uids) == {"c1k", "c2k"}

    card = await _page_text(env.clients["clicks"], "/insights/hub/unblock-first")
    assert ku("c1k") not in card


async def test_the_grounding_line_counts_the_edges_at_both_depths(env: Env) -> None:
    for context in (await _standard(env, "clicks"), await _rich(env, "clicks")):
        assert "2 concepts mastered, 1 in progress" in render_askesis_grounding(context)
    for context in (await _standard(env, "page"), await _rich(env, "page")):
        assert "2 concepts mastered, 2 in progress" in render_askesis_grounding(context)


async def test_the_adaptive_path_door_counts_what_was_understood(env: Env) -> None:
    response = await env.clients["clicks"].get("/api/context/learning/adaptive-path")
    assert response.status_code == 200, response.text[:300]
    body = response.json()

    assert body["mastered_count"] == 2
    assert _named(body["mastered_knowledge"]) == {"c1k", "c2k"}
    assert _named(body["ready_to_learn"]) == {"c-next"}


async def test_learn_next_offers_the_ku_in_study_whose_prerequisite_was_understood(
    env: Env,
) -> None:
    card = await _page_text(env.clients["clicks"], "/insights/hub/learn-next")

    assert ku("c-next") in card
    assert ku("c1k") not in card
    assert ku("c2k") not in card


async def test_the_daily_plans_learning_slot_offers_it_and_nothing_mastered(env: Env) -> None:
    context = await _rich(env, "clicks")
    hub = env.services.context_intelligence.create(context)

    plan = await hub.get_ready_to_work_on_today()

    assert plan.is_ok, plan
    assert ku("c-next") in plan.value.learning
    assert context.mastered_knowledge_uids & set(plan.value.learning) == set()


async def test_ready_to_learn_leaves_out_the_mastered_and_offers_what_is_in_progress(
    env: Env,
) -> None:
    context = await _rich(env, "mix")

    ready = await env.services.ps.get_ready_to_learn_for_user(context, limit=200)

    assert ready.is_ok, ready
    offered = {item.uid for item in ready.value}
    assert offered & context.mastered_knowledge_uids == set()
    # in progress at 0.9 and at 0.3: neither is mastered, both are still offered
    assert {ku("p09"), ku("p03")} <= offered


async def test_what_needs_a_ku_still_in_study_is_not_offered_as_ready(env: Env) -> None:
    context = await _rich(env, "clicks")

    ready = await env.services.ps.get_ready_to_learn_for_user(context, limit=200)

    assert ready.is_ok, ready
    offered = _named(item.uid for item in ready.value)
    # c-next is in study, not mastered: it is offered, and the six Kus that need it wait
    assert "c-next" in offered
    assert offered & set(NEEDS_C_NEXT) == set()


# --------------------------------------------------------------------------------------
# the readers: a goal's knowledge, and where a learner stands with one Ku
# --------------------------------------------------------------------------------------


async def test_a_goals_learning_gaps_are_what_the_learner_has_not_mastered(env: Env) -> None:
    for context in (await _standard(env, "mix"), await _rich(env, "mix")):
        gaps = await env.services.ps.get_learning_gaps_for_user(
            context, goal_uid=env.goal_uid, limit=50
        )

        assert gaps.is_ok, gaps
        # r04 is mastered at 0.4 and is no gap; p09 is in progress at 0.9 and is one
        assert _named(item.uid for item in gaps.value) == {"p09", "goal-only"}


@pytest.mark.parametrize(
    ("name", "level"),
    [
        ("r04", "mastered"),
        ("unscored", "mastered"),
        ("p09-then-u", "mastered"),
        ("p09", "in_progress"),
        ("p03", "in_progress"),
        ("goal-only", "unstarted"),
    ],
)
async def test_the_substance_result_says_where_the_learner_stands(
    env: Env, name: str, level: str
) -> None:
    context = await _rich(env, "mix")

    substance = await env.services.ku.calculate_user_substance(ku(name), context)

    assert substance.is_ok, substance
    assert substance.value["mastery_level"] == level


# --------------------------------------------------------------------------------------
# the readers: Momentum on the life-path card, click by click
# --------------------------------------------------------------------------------------


def _card_percent(card: str, label: str) -> int:
    """The percentage the alignment card prints beside ``label``."""
    found = re.search(rf"{label} (\d+)%", card)
    assert found, card[:600]
    return int(found.group(1))


async def test_marking_knowledge_understood_never_lowers_the_cards_momentum(
    skuel_app: FastHTMLApp, env: Env
) -> None:
    """A learner with no habit, task or event has a workload factor of 0.75 and no other:
    Momentum 75%. One Understood Ku is a learning factor of 0.2, two 0.4, three 0.6: each is
    under 0.75 and is left out. Four are 0.8: (0.75 + 0.8) / 2 = 0.775. Five are 1.0:
    0.875.

    The life path is ``m``, whose Kus this learner never touches, so knowledge, activity
    and goals score 0 and principles the neutral 0.5: the whole is 0.5 * 0.15 + 0.15 of
    Momentum, 0.1875 until the fourth click, then 0.19125 and 0.20625.

    The card reads the cached context, which a click drops after the invalidator's pause:
    each read waits that out and checks the context it is about to read holds the click.
    """
    mark = "zzzommmomentum"
    user = seed_user_uid(mark)
    clicked = ["c1k", "c2k", "r04", "r095", "goal-only"]
    momentum = [75, 75, 75, 75, 78, 88]
    overall = [19, 19, 19, 19, 19, 21]

    async with signed_in_client(skuel_app, user, mark) as client:
        designated = await client.post("/api/lifepath/designate", json={"life_path_uid": lp("m")})
        assert designated.status_code == 200, designated.text[:300]

        async def card(clicks: int) -> tuple[int, int]:
            await env.services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
            await asyncio.sleep(INVALIDATOR_PAUSE_SECONDS * 5)
            cached = await env.services.user.get_rich_unified_context(user)
            assert cached.is_ok, cached
            assert _named(cached.value.recently_mastered_uids) == set(clicked[:clicks])
            text = await _page_text(client, "/insights/hub/alignment")
            found = re.search(r"life path\? (\d+)%", text)
            assert found, text[:600]
            return _card_percent(text, "Momentum"), int(found.group(1))

        read = [await card(0)]
        for clicks, name in enumerate(clicked, start=1):
            marked = await client.post(f"/api/ku/{ku(name)}/mark-understood")
            assert marked.status_code == 200, (name, marked.text[:300])
            read.append(await card(clicks))

    assert [m for m, _ in read] == momentum, read
    assert [o for _, o in read] == overall, read
    for before, after in pairwise(read):
        assert after[0] >= before[0], read
