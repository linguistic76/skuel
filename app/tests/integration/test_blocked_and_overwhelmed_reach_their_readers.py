"""
Blocked and overwhelmed — what a built UserContext carries, and the readers.
============================================================================

Both builds end by deriving two flags beside the workload score. ``is_overwhelmed`` is
true when the score is at its cap, 1.0. ``is_blocked`` is true when
``blocked_knowledge_uids`` is not empty: a Ku the learner is engaged with and has not
mastered has a prerequisite the learner has not mastered. Each test reads a context
the builder made over a seeded graph, at the standard depth and at the rich one, or a
reader of the flags or of the blocked knowledge: the alert lines of the context block
Askesis hands the model, the next best action, the state score, the state analysis
(its capacity summary and its "Progress blocked" insight), and the hub's unblocking
order with the Insights card that shows it.

Seven learners, each on the default 60-minute day (four items fill it) with no event
today and no habit. Tasks are created at the real door with no date, so each is due the
day it is made, which the module's held clock keeps today: each is an item left of today.
The four Kus and the knowledge edges are written raw, as the content-vault sync and the
progress recorder leave them.
One Ku requires a prerequisite; a second Ku requires a prerequisite of its own.

    under              three tasks due today                          -> 0.75, neither flag
    cap                four tasks due today                           -> 1.0, overwhelmed
    blocked            the Ku in progress, its prerequisite untouched -> blocked
    met                the Ku in progress, its prerequisite mastered  -> neither flag
    both               four tasks due today and the Ku in progress    -> overwhelmed and blocked
    ahead              the second Ku mastered, its prerequisite untouched -> neither flag
    ahead_and_blocked  the second Ku mastered and the first in progress,
                       neither prerequisite touched -> blocked, on the first Ku alone

``is_blocked`` is derived from the prerequisite map, which the rich build alone reads:
on a standard context it is False for ``blocked`` and ``both`` too, whatever the graph
holds. ``is_overwhelmed`` is the same at both depths.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.intelligence_enums import HubQuestion
from core.models.relationship_names import RelationshipName
from core.services.askesis.action_recommendation_engine import ActionRecommendationEngine
from core.services.askesis.response_generator import ResponseGenerator
from core.services.askesis.state_scoring import score_current_state
from core.services.askesis.user_state_analyzer import UserStateAnalyzer
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client, write_edge
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from neo4j import AsyncDriver

    from core.models.type_hints import UserUID
    from core.services.user import UserContext

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.usefixtures("held_run_clock"),
    NEEDS_THE_APP,
]

MARK = "zzzbao"
KU_BLOCKED = f"ku.{MARK}.blocked"
KU_PREREQ = f"ku.{MARK}.prereq"
# a Ku a learner has mastered ahead of its prerequisite
KU_AHEAD = f"ku.{MARK}.ahead"
KU_GAP = f"ku.{MARK}.gap"

# name -> (tasks due today, in progress on the Ku, has mastered its prerequisite,
#          has mastered the second Ku and never its prerequisite)
LEARNERS: dict[str, tuple[int, bool, bool, bool]] = {
    "under": (3, False, False, False),
    "cap": (4, False, False, False),
    "blocked": (0, True, False, False),
    "met": (0, True, True, False),
    "both": (4, True, False, False),
    "ahead": (0, False, False, True),
    "ahead_and_blocked": (0, True, False, True),
}
OVERWHELMED = {"cap", "both"}
BLOCKED = {"blocked", "both", "ahead_and_blocked"}
SCORE = {
    "under": 0.75,
    "cap": 1.0,
    "blocked": 0.0,
    "met": 0.0,
    "both": 1.0,
    "ahead": 0.0,
    "ahead_and_blocked": 0.0,
}
# the learners with no task: nothing built their context before the module seeded
NO_TASK = [name for name, (tasks, *_) in LEARNERS.items() if tasks == 0]


def _uid(name: str) -> UserUID:
    return seed_user_uid(f"{MARK}_{name}")


KUS = [KU_BLOCKED, KU_PREREQ, KU_AHEAD, KU_GAP]


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        clients: dict[str, httpx.AsyncClient],
    ) -> None:
        self.services = services
        self.clients = clients


async def _seed_the_kus(driver: AsyncDriver) -> None:
    """Four shared Kus in two pairs, the one of each pair requiring the other."""
    async with driver.session() as session:
        await session.run(
            """
            UNWIND $uids AS uid
            MERGE (k:Entity:Ku {uid: uid})
            SET k.title = uid, k.entity_type = $ku, k.status = $active,
                k.created_at = '2000-01-01T00:00:00+00:00',
                k.updated_at = '2000-01-01T00:00:00+00:00'
            """,
            uids=KUS,
            ku=EntityType.KU.value,
            active=EntityStatus.ACTIVE.value,
        )
    await write_edge(driver, KU_BLOCKED, RelationshipName.REQUIRES_KNOWLEDGE.value, KU_PREREQ)
    await write_edge(driver, KU_AHEAD, RelationshipName.REQUIRES_KNOWLEDGE.value, KU_GAP)


async def _master(driver: AsyncDriver, name: str, ku_uid: str) -> None:
    await write_edge(
        driver,
        _uid(name),
        RelationshipName.MASTERED.value,
        ku_uid,
        {"mastery_score": 1.0, "mastered_at": "2000-01-02T00:00:00+00:00"},
    )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    async with AsyncExitStack() as stack:
        clients = {
            name: await stack.enter_async_context(
                signed_in_client(skuel_app, _uid(name), f"{MARK}{name}")
            )
            for name in LEARNERS
        }
        await _seed_the_kus(driver)
        for name, (tasks, in_progress, mastered, ahead) in LEARNERS.items():
            for n in range(tasks):
                await create(clients[name], "tasks", f"{MARK} {name} task {n}")
            if in_progress:
                await write_edge(
                    driver,
                    _uid(name),
                    RelationshipName.IN_PROGRESS.value,
                    KU_BLOCKED,
                    {"progress": 0.3},
                )
            if mastered:
                await _master(driver, name, KU_PREREQ)
            if ahead:
                await _master(driver, name, KU_AHEAD)
        yield Env(services, clients)
        async with driver.session() as session:
            await session.run("MATCH (n) WHERE n.uid IN $uids DETACH DELETE n", uids=KUS)


# The builder itself, past the context cache: the module seeds after the app may build.
async def _standard(env: Env, name: str) -> UserContext:
    built = await env.services.context.context_builder.build(_uid(name))
    assert built.is_ok, built
    return built.value


async def _rich(env: Env, name: str) -> UserContext:
    built = await env.services.context.context_builder.build_rich(_uid(name))
    assert built.is_ok, built
    return built.value


DEPTHS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])
EACH = pytest.mark.parametrize("name", list(LEARNERS))


@DEPTHS
@EACH
async def test_the_premise_each_learner_is_seeded_as_named(
    env: Env, build: Callable[[Env, str], Awaitable[UserContext]], name: str
) -> None:
    tasks, in_progress, mastered, ahead = LEARNERS[name]
    context = await build(env, name)

    assert len(context.active_task_uids) == tasks
    # each task is due the day it was made, today: all of them are left of today
    assert sorted(context.today_task_uids) == sorted(context.active_task_uids)
    assert context.items_left_today() == tasks
    assert (context.today_event_uids, context.daily_habits) == ([], [])
    assert context.available_minutes_daily == 60
    assert context.mastered_knowledge_uids == (
        ({KU_PREREQ} if mastered else set()) | ({KU_AHEAD} if ahead else set())
    )
    # the standard build reads the mastery edges alone, so only the rich one holds the Ku
    if build is _rich:
        assert context.in_progress_knowledge_uids == ({KU_BLOCKED} if in_progress else set())


@EACH
async def test_the_rich_build_alone_reads_the_prerequisite_map(env: Env, name: str) -> None:
    _, in_progress, mastered, ahead = LEARNERS[name]
    standard, rich = await _standard(env, name), await _rich(env, name)

    # a mastered Ku is engaged too: the map holds the prerequisite, which requires nothing,
    # and the Ku mastered ahead of its prerequisite, with that prerequisite
    held = {KU_BLOCKED: {KU_PREREQ}} if in_progress else {}
    if mastered:
        held[KU_PREREQ] = set()
    if ahead:
        held[KU_AHEAD] = {KU_GAP}
    assert rich.ku_prerequisites == held
    assert rich.blocked_knowledge_uids == ({KU_BLOCKED} if name in BLOCKED else set())
    assert rich.unmet_prerequisites_by_ku() == (
        {KU_BLOCKED: {KU_PREREQ}} if name in BLOCKED else {}
    )
    # asked about the one Ku, the context still names what the learner skipped
    assert rich.unmet_prerequisites(KU_AHEAD) == ({KU_GAP} if ahead else set())
    assert standard.ku_prerequisites == {}
    assert standard.blocked_knowledge_uids == set()


@DEPTHS
@EACH
async def test_overwhelmed_is_the_score_at_its_cap_at_both_depths(
    env: Env, build: Callable[[Env, str], Awaitable[UserContext]], name: str
) -> None:
    context = await build(env, name)

    assert context.current_workload_score == SCORE[name]
    assert context.is_overwhelmed is (name in OVERWHELMED)


@EACH
async def test_blocked_is_held_by_the_rich_context(env: Env, name: str) -> None:
    context = await _rich(env, name)

    assert context.is_blocked is (name in BLOCKED)


@EACH
async def test_a_standard_context_is_never_blocked(env: Env, name: str) -> None:
    """The standard build reads no prerequisite, so the flag is False for a learner the
    rich build finds blocked: the flag is the rich depth's."""
    context = await _standard(env, name)

    assert context.is_blocked is False


def _alert_lines(block: str) -> list[str]:
    lines = block.splitlines()
    if "--- Alerts ---" not in lines:
        return []
    return [line for line in lines[lines.index("--- Alerts ---") + 1 :] if line]


@EACH
async def test_the_model_is_handed_an_alert_line_for_each_flag(env: Env, name: str) -> None:
    """The context block of the Askesis branch that answers with no guided prompt."""
    block = ResponseGenerator().build_llm_context(await _rich(env, name))

    expected = []
    if name in BLOCKED:
        expected.append("Blocked by prerequisites")
    if name in OVERWHELMED:
        expected.append("Workload at daily capacity")
    assert f"Current Workload: {SCORE[name]:.0%}" in block
    assert _alert_lines(block) == expected


@EACH
async def test_the_next_best_action_studies_the_prerequisite_of_a_blocked_learner(
    env: Env, name: str
) -> None:
    result = await ActionRecommendationEngine().get_next_best_action(await _rich(env, name))

    assert result.is_ok, result
    action = result.value
    if name in BLOCKED:
        assert (action.title, action.action_type) == ("Unblock your progress", "study")
        assert action.target_entity == ("knowledge", KU_PREREQ)
    else:
        assert action.title != "Unblock your progress"
        assert action.target_entity[0] != "knowledge"


@EACH
async def test_the_state_score_takes_a_tenth_from_a_blocked_learner(env: Env, name: str) -> None:
    """0.5, and 0.2 for no habit at risk; 0.1 when not blocked; 0.1 when the workload
    is under 0.7. No learner has an overdue task or a blocked one."""
    context = await _rich(env, name)

    expected = 0.7 + (0.0 if name in BLOCKED else 0.1) + (0.1 if SCORE[name] < 0.7 else 0.0)
    assert (context.has_overdue_items, context.blocked_task_uids_or_empty()) == (False, set())
    assert score_current_state(context) == pytest.approx(expected)


@EACH
async def test_the_state_analysis_reports_both_flags_and_the_blocked_insight(
    env: Env, name: str
) -> None:
    result = await UserStateAnalyzer().analyze_user_state(await _rich(env, name))

    assert result.is_ok, result
    analysis = result.value
    assert analysis.context_summary["capacity"] == {
        "workload": SCORE[name],
        "is_blocked": name in BLOCKED,
        "is_overwhelmed": name in OVERWHELMED,
        "has_overdue": False,
    }
    blocked_insights = [i for i in analysis.insights if i.title == "Progress blocked"]
    assert len(blocked_insights) == (1 if name in BLOCKED else 0)
    for insight in blocked_insights:
        assert insight.entities_involved["prerequisites"] == [KU_PREREQ]


def _hub(env: Env, context: UserContext) -> Any:  # boundary: the composed hub
    return env.services.context_intelligence.create(context)


@EACH
async def test_the_unblocking_order_is_the_prerequisite_of_a_blocked_learner(
    env: Env, name: str
) -> None:
    """A prerequisite the learner skipped on the way to a mastered Ku holds nothing back."""
    order = await _hub(env, await _rich(env, name)).get_unblocking_priority_order()

    assert order.is_ok, order
    assert order.value == ([(KU_PREREQ, 1)] if name in BLOCKED else [])


@pytest.mark.parametrize("name", NO_TASK)
async def test_the_insights_card_shows_the_unblocking_order(env: Env, name: str) -> None:
    """``GET /insights/hub/unblock-first``, the door a learner reads the order through."""
    await env.services.user.activity.invalidate_context(_uid(name), immediate=True)

    card = await env.clients[name].get(HubQuestion.UNBLOCK_FIRST.fragment_url())

    assert card.status_code == 200, card.text[:300]
    assert "couldn't be answered" not in card.text, card.text[:500]
    assert KU_GAP not in card.text
    if name in BLOCKED:
        assert f'href="/explore/ku/{KU_PREREQ}"' in card.text
        assert card.text.count("unlocks 1 unit") == 1
    else:
        assert "No prerequisite is holding anything" in card.text
        assert "unlocks 1 unit" not in card.text
