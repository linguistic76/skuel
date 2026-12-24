"""
Habits by cadence and keystone habits — what a built UserContext carries, and the readers.
==========================================================================================

Both builds sort the user's active habits into three lists: ``daily_habits`` (recurrence
daily, weekdays or weekends), ``weekly_habits`` (weekly or every two weeks) and
``keystone_habits`` (marked as an identity habit). Each test reads a context the builder
made, at the standard depth and at the rich one, over habits created at the real door, or
a reader of the lists: the workload score (which counts the daily habits pending today,
``pending_daily_habits``), the dashboard's counts, a prioritised habit's keystone mark, the
daily plan's fourth slot, the schedule's daily items and the minutes the schedule has for
them.

The module stands on one Wednesday at noon, on which the habits are created: the two
readers that offer a habit for today offer it only when it recurs on the day and is not
done on it, so on that day "weekdays" is offered and "weekends" is not, whatever day the
suite runs.

The learner's habits (every one active unless it says otherwise):

    daily, weekdays, weekends          -> daily
    weekly, biweekly                   -> weekly
    monthly, quarterly, yearly,
      custom, none                     -> neither cadence list
    identity_daily   (daily, marked)   -> daily and keystone
    identity_monthly (monthly, marked) -> keystone only
    paused           (daily, marked)   -> nothing: it is not active
    bare             (no recurrence stored; written raw, as a vault file without the
                      field leaves it)  -> neither cadence list
    another user's   (daily, marked)   -> nothing: it is not this learner's

The learner's day is the default 60 minutes. Three of its four daily habits recur on the
Wednesday and none is done, so three items are left of the day: 3 / (60 // 15). The score
takes none of those minutes from the schedule.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
import time_machine

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.enums import RecurrencePattern
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.utils.zone_context import current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

    import httpx
    from neo4j import AsyncDriver

    from core.services.user import UserContext

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.usefixtures("on_the_wednesday"),
    NEEDS_THE_APP,
]

WEDNESDAY = date(2027, 1, 6)
assert WEDNESDAY.weekday() == 2


@pytest.fixture(scope="module")
def on_the_wednesday() -> Iterator[None]:
    """The process clock stands on ``WEDNESDAY`` at noon in the app default zone, from
    before the habits are created to after the last read."""
    noon = datetime.combine(WEDNESDAY, time(12), tzinfo=current_zone())
    with time_machine.travel(noon.timestamp(), tick=False):
        yield


MARK = "zzzhbc"
USER = seed_user_uid(MARK)
OTHER = seed_user_uid(f"{MARK}_other")  # owns the foreign habit; never signs in
BARE_HABIT = f"habit.{MARK}-bare"
FOREIGN_HABIT = f"habit.{MARK}-foreign"

# name -> (recurrence, the weekly target the create door accepts for it, identity mark)
CREATED: dict[str, tuple[RecurrencePattern, int, bool]] = {
    "daily": (RecurrencePattern.DAILY, 7, False),
    "weekdays": (RecurrencePattern.WEEKDAYS, 5, False),
    "weekends": (RecurrencePattern.WEEKENDS, 2, False),
    "weekly": (RecurrencePattern.WEEKLY, 1, False),
    "biweekly": (RecurrencePattern.BIWEEKLY, 1, False),
    "monthly": (RecurrencePattern.MONTHLY, 1, False),
    "quarterly": (RecurrencePattern.QUARTERLY, 1, False),
    "yearly": (RecurrencePattern.YEARLY, 1, False),
    "custom": (RecurrencePattern.CUSTOM, 3, False),
    "none": (RecurrencePattern.NONE, 1, False),
    "identity_daily": (RecurrencePattern.DAILY, 7, True),
    "identity_monthly": (RecurrencePattern.MONTHLY, 1, True),
    "paused": (RecurrencePattern.DAILY, 7, True),
}
DAILY = ("daily", "weekdays", "weekends", "identity_daily")
WEEKLY = ("weekly", "biweekly")
KEYSTONE = ("identity_daily", "identity_monthly")


class Env:
    def __init__(
        self,
        client: httpx.AsyncClient,
        services: Any,  # boundary: the composed Services container
        uids: dict[str, str],
    ) -> None:
        self.client = client
        self.services = services
        self.uids = uids

    def named(self, names: tuple[str, ...]) -> set[str]:
        return {self.uids[name] for name in names}


async def _seed_raw_habits(driver: AsyncDriver) -> None:
    """The learner's habit with no recurrence stored, and another user's marked daily habit.

    Each is created at the module's noon: a Cypher ``datetime()`` would read the server's
    clock, which the module's does not move."""
    async with driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $user})
            MERGE (o:User {uid: $other}) ON CREATE SET o.title = $other
            CREATE (bare:Entity:Habit {uid: $bare, title: $bare, entity_type: $habit,
                                       status: $active, user_uid: $user,
                                       created_at: datetime($now), updated_at: datetime($now)})
            CREATE (foreign:Entity:Habit {uid: $foreign, title: $foreign, entity_type: $habit,
                                          status: $active, user_uid: $other,
                                          recurrence_pattern: $daily, is_identity_habit: true,
                                          created_at: datetime($now), updated_at: datetime($now)})
            CREATE (u)-[:OWNS]->(bare)
            CREATE (o)-[:OWNS]->(foreign)
            """,
            user=USER,
            other=OTHER,
            bare=BARE_HABIT,
            foreign=FOREIGN_HABIT,
            habit=EntityType.HABIT.value,
            active=EntityStatus.ACTIVE.value,
            daily=RecurrencePattern.DAILY.value,
            now=datetime.now(current_zone()).isoformat(),
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    async with signed_in_client(skuel_app, USER, MARK) as client:
        uids = {
            name: await create(
                client,
                "habits",
                f"{MARK} {name}",
                recurrence_pattern=pattern.value,
                target_days_per_week=target,
                is_identity_habit=identity,
            )
            for name, (pattern, target, identity) in CREATED.items()
        }
        paused = await client.post(
            f"/api/habits/{uids['paused']}/status", data={"status": EntityStatus.PAUSED.value}
        )
        assert paused.status_code == 200, paused.text
        assert "Invalid status" not in paused.text

        services = skuel_app.state.services
        driver = services.neo4j_driver
        await _seed_raw_habits(driver)
        yield Env(client, services, uids)
        async with driver.session() as session:
            await session.run(
                "MATCH (n) WHERE n.uid IN [$other, $foreign] DETACH DELETE n",
                other=OTHER,
                foreign=FOREIGN_HABIT,
            )


# The builder itself, past the context cache: the module seeds after the app may build.
async def _standard(env: Env) -> UserContext:
    built = await env.services.context.context_builder.build(USER)
    assert built.is_ok, built
    return built.value


async def _rich(env: Env) -> UserContext:
    built = await env.services.context.context_builder.build_rich(USER)
    assert built.is_ok, built
    return built.value


DEPTHS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])


async def test_the_premise_every_habit_is_stored_as_seeded(env: Env) -> None:
    """Each door-created habit holds its recurrence and its mark; the paused one is paused."""
    async with env.services.neo4j_driver.session() as session:
        result = await session.run(
            """
            MATCH (:User {uid: $user})-[:OWNS]->(h:Habit)
            RETURN h.uid AS uid, h.status AS status, h.recurrence_pattern AS pattern,
                   h.is_identity_habit AS identity
            """,
            user=USER,
        )
        stored = {r["uid"]: (r["status"], r["pattern"], r["identity"]) async for r in result}

    expected: dict[str, tuple[str, str | None, bool | None]] = {
        env.uids[name]: (
            (EntityStatus.PAUSED if name == "paused" else EntityStatus.ACTIVE).value,
            pattern.value,
            identity,
        )
        for name, (pattern, _, identity) in CREATED.items()
    }
    expected[BARE_HABIT] = (EntityStatus.ACTIVE.value, None, None)
    assert stored == expected


@DEPTHS
async def test_the_context_holds_the_three_lists(
    env: Env, build: Callable[[Env], Awaitable[UserContext]]
) -> None:
    context = await build(env)

    active = set(env.uids.values()) - {env.uids["paused"]} | {BARE_HABIT}
    assert set(context.active_habit_uids) == active
    assert len(context.active_habit_uids) == len(active)
    assert set(context.daily_habits) == env.named(DAILY)
    assert set(context.weekly_habits) == env.named(WEEKLY)
    assert set(context.keystone_habits) == env.named(KEYSTONE)


@DEPTHS
async def test_each_list_follows_the_active_habits_order(
    env: Env, build: Callable[[Env], Awaitable[UserContext]]
) -> None:
    context = await build(env)

    for listed in (context.daily_habits, context.weekly_habits, context.keystone_habits):
        assert len(listed) > 1
        assert listed == [uid for uid in context.active_habit_uids if uid in listed]
        assert len(listed) == len(set(listed))


async def test_the_two_depths_hold_the_same_lists(env: Env) -> None:
    standard, rich = await _standard(env), await _rich(env)

    assert len(rich.daily_habits) == len(DAILY)
    assert sorted(standard.daily_habits) == sorted(rich.daily_habits)
    assert sorted(standard.weekly_habits) == sorted(rich.weekly_habits)
    assert sorted(standard.keystone_habits) == sorted(rich.keystone_habits)


@DEPTHS
async def test_the_workload_score_counts_the_daily_habits_pending_today(
    env: Env, build: Callable[[Env], Awaitable[UserContext]]
) -> None:
    """No task and no event today. Of the four daily habits, "weekends" does not recur on
    a Wednesday: three are pending, and three over 60 // 15 items is 0.75."""
    context = await build(env)

    assert (len(context.active_task_uids), len(context.today_event_uids)) == (0, 0)
    assert context.available_minutes_daily == 60
    assert len(context.daily_habits) == 4
    assert context.pending_daily_habits == [
        uid for uid in context.daily_habits if uid != env.uids["weekends"]
    ]
    assert context.items_left_today() == 3
    assert context.current_workload_score == 3 / (60 // 15)
    # under the search banner's threshold: no workload warning
    assert "workload" not in context.get_capacity_warnings()


async def test_the_dashboard_counts_each_list_and_reports_the_score(env: Env) -> None:
    response = await env.client.get("/api/context/dashboard")

    assert response.status_code == 200, response.text
    dashboard = response.json()
    assert dashboard["habits"]["daily_count"] == len(DAILY)
    assert dashboard["habits"]["weekly_count"] == len(WEEKLY)
    assert dashboard["habits"]["keystone_count"] == len(KEYSTONE)
    assert dashboard["capacity"]["current_workload"] == 0.75


async def test_the_daily_plan_adds_daily_habits_its_first_slot_left_out(env: Env) -> None:
    """Slot 1 names three habits (45 minutes of the 60); slot 4 adds the daily habits
    not among them that recur on a Wednesday, and "weekends" is not one. Every habit
    here ranks the same, so which three slot 1 names is the read's order: each of the
    three daily habits due is in the plan by one slot or the other."""
    context = await _rich(env)
    intelligence = env.services.context_intelligence.create(context)
    intelligence.zpd_service = None

    plan = await intelligence.get_ready_to_work_on_today()
    uncapped = await intelligence.get_ready_to_work_on_today(respect_capacity=False)

    assert plan.is_ok and uncapped.is_ok, (plan, uncapped)
    first_slot = [habit.uid for habit in plan.value.contextual_habits]
    assert len(first_slot) == 3
    assert env.uids["weekends"] not in first_slot
    left_out = [
        uid for uid in context.daily_habits if uid not in first_slot and uid != env.uids["weekends"]
    ]
    assert list(plan.value.habits) == [*first_slot, *left_out[:1]]
    assert list(uncapped.value.habits) == [*first_slot, *left_out]
    assert env.named(("daily", "weekdays", "identity_daily")) <= set(uncapped.value.habits)


async def test_a_prioritised_habit_knows_it_is_keystone(env: Env) -> None:
    """The daily plan's first slot reads its habits here: the mark is on the two identity habits."""
    context = await _rich(env)

    prioritised = await env.services.habits.get_habit_priorities_for_user(context, limit=50)

    assert prioritised.is_ok, prioritised
    assert len(prioritised.value) == len(context.active_habit_uids)
    assert {habit.uid for habit in prioritised.value if habit.is_keystone} == env.named(KEYSTONE)


async def test_the_schedule_recommends_the_first_three_daily_habits(env: Env) -> None:
    """Not one is at risk (each was created today), so each of the three daily habits
    that recur on a Wednesday is offered for its streak; "weekends" is not offered."""
    context = await _rich(env)
    assert context.get_habits_needing_reinforcement() == []
    intelligence = env.services.context_intelligence.create(context)

    recommendations = await intelligence.get_schedule_aware_recommendations(max_recommendations=50)

    assert recommendations.is_ok, recommendations
    habits = [rec for rec in recommendations.value if rec.entity_type == EntityType.HABIT.value]
    assert len(context.daily_habits) == 4
    assert [rec.uid for rec in habits] == [
        uid for uid in context.daily_habits if uid != env.uids["weekends"]
    ]
    assert {rec.rationale for rec in habits} == {"Maintain your 0-day streak"}


async def test_the_day_the_habits_take_still_has_its_minutes_for_them(env: Env) -> None:
    """Three daily habits pending put the score at 0.75, under the schedule's threshold
    for rest; the score takes none of the day's 60 minutes, so each habit it offers fits
    them."""
    context = await _rich(env)
    assert context.current_workload_score == 0.75
    intelligence = env.services.context_intelligence.create(context)

    free = await intelligence._calculate_available_minutes(8)
    recommendations = await intelligence.get_schedule_aware_recommendations(max_recommendations=50)
    card = await env.client.get("/insights/hub/right-now")

    assert free.is_ok and free.value == 60
    assert recommendations.is_ok, recommendations
    assert [rec for rec in recommendations.value if rec.recommendation_type == "rest"] == []
    habits = [rec for rec in recommendations.value if rec.entity_type == EntityType.HABIT.value]
    assert [rec.fits_available_time for rec in habits] == [True, True, True]
    assert card.status_code == 200, card.text
    assert "Take a Break" not in card.text
    assert card.text.count("fits your time") == 3
    assert "longer than the time you have" not in card.text
