"""
A habit is offered only when it is due today and not done today
===============================================================

The daily plan (``get_ready_to_work_on_today``) and the schedule-aware recommendations
(``get_schedule_aware_recommendations``) offer a habit only when the calendar's own rule
says it recurs on the user's day and is not done on it
(``CalendarService.habit_items_for_day``). Each test here reads the real services over a
real graph; nothing is stubbed.

**One learner per habit state.** A slot takes three habits, so a learner holding every
state would hide most of them behind the cut. Each state's learner owns one habit, created
at the habits' real create door and then dated by typed ``SET``s (the door has no field
for when a habit began or ends); completions are recorded by the habits' own completion
writer at their instants. The clock is travelled to three instants in
``America/Vancouver``, which the module makes the app default zone whatever the run's
environment names, so no assertion depends on the day the suite runs or on its zone:

    W 12:00   a Wednesday at noon
    W 23:45   the same Wednesday, when UTC is already on Thursday
    S 12:00   the Saturday after

``EXPECTED`` names, per state and instant, what the calendar says: ``P`` the habit recurs
on the day and is pending, ``D`` it recurs and is done, ``N`` it does not recur, ``-`` not
asked (the state's completion is later than the instant).

**One learner with seven daily habits**, two of them done today: the slots take the first
three *pending* habits, not three of which some are done.

**One learner with more alive habits than a page holds**: the one active habit, older
than a hundred paused ones, is read with them and offered.

**One learner over HTTP**, at the run's own clock: with every habit completed through
``POST /api/habits/track``, ``GET /api/context/next-action`` and the Insights "right now"
card name no habit.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
import time_machine

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.enums import RecurrencePattern
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.habit_enums import CompletionStatus
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    import httpx
    from neo4j import AsyncDriver

    from core.services.user.unified_user_context import RichUserContext

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.usefixtures("held_run_clock"),
    NEEDS_THE_APP,
]

MARK = "zzzhdn"
ZONE = ZoneInfo(DEFAULT_TIMEZONE)
assert ZONE.key == "America/Vancouver", "the instants below are a Vancouver learner's"
W = date(2027, 1, 6)
S = date(2027, 1, 9)
assert (W.weekday(), S.weekday()) == (2, 5), "W is a Wednesday, S the Saturday after"
OLD = W - timedelta(days=42)  # a Wednesday, six weeks before W

INSTANTS: dict[str, tuple[date, int, int]] = {
    "W 12:00": (W, 12, 0),
    "W 23:45": (W, 23, 45),
    "S 12:00": (S, 12, 0),
}


def at(day: date, hour: int, minute: int = 0) -> datetime:
    """``hour:minute`` on ``day`` in the module's zone, as an instant."""
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE)


def travelled(when: datetime) -> time_machine.travel:
    """The clock stood on the instant. The instant is handed over as a number, which moves
    the clock alone: an aware datetime would move the process's zone with it, and the
    process is on UTC, as the app's is."""
    return time_machine.travel(when.timestamp(), tick=False)


@pytest.fixture(scope="module", autouse=True)
def the_app_default_zone_is_the_modules() -> Iterator[None]:
    """No learner here has chosen a zone, so each follows the app default: the module's."""
    with pytest.MonkeyPatch.context() as environment:
        environment.delenv(TIMEZONE_ENV_VAR, raising=False)
        yield


class State:
    """One habit state: how its habit is created, dated and completed."""

    def __init__(
        self,
        pattern: RecurrencePattern | None,
        *,
        began: date = OLD,
        target: int = 1,
        started: date | None = None,
        ends: date | None = None,
        paused: bool = False,
        done: tuple[datetime, ...] = (),
    ) -> None:
        self.pattern = pattern
        self.began = began
        self.target = target
        self.started = started
        self.ends = ends
        self.paused = paused
        self.done = done


def _states() -> dict[str, State]:
    daily = RecurrencePattern.DAILY
    yesterday = W - timedelta(days=1)
    kept_to_yesterday = tuple(at(W - timedelta(days=n), 9) for n in range(30, 0, -1))
    return {
        "daily_never_done": State(daily, target=7),
        "daily_done_today": State(daily, target=7, done=(at(W, 9),)),
        "daily_done_yesterday": State(daily, target=7, done=(at(yesterday, 12),)),
        "daily_kept_to_yesterday": State(daily, target=7, done=kept_to_yesterday),
        "daily_kept_to_today": State(daily, target=7, done=(*kept_to_yesterday, at(W, 9))),
        # 23:30 on Tuesday in the zone is Wednesday in UTC: it is Tuesday's completion
        "done_late_yesterday": State(daily, target=7, done=(at(yesterday, 23, 30),)),
        # 23:30 on Wednesday in the zone is Thursday in UTC: it is Wednesday's completion
        "done_late_today": State(daily, target=7, done=(at(W, 23, 30),)),
        "weekdays": State(RecurrencePattern.WEEKDAYS, target=5),
        "weekends": State(RecurrencePattern.WEEKENDS, target=2),
        "weekly_on_wednesdays": State(RecurrencePattern.WEEKLY),
        "weekly_on_mondays": State(RecurrencePattern.WEEKLY, began=OLD - timedelta(days=2)),
        "biweekly_on_week": State(RecurrencePattern.BIWEEKLY),
        "biweekly_off_week": State(RecurrencePattern.BIWEEKLY, began=OLD + timedelta(days=7)),
        "monthly_on_the_25th": State(RecurrencePattern.MONTHLY),
        "ended_yesterday": State(daily, target=7, ends=yesterday),
        "ends_today": State(daily, target=7, ends=W),
        "starts_tomorrow": State(daily, target=7, started=W + timedelta(days=1)),
        "paused": State(daily, target=7, paused=True),
        "one_time_long_ago": State(RecurrencePattern.NONE),
        "one_time_begun_today": State(RecurrencePattern.NONE, began=W),
        "custom": State(RecurrencePattern.CUSTOM, target=3),
        "no_recurrence_stored": State(None),
    }


STATES = _states()
assert OLD.day == 25, "the monthly state recurs on the 25th, on neither W nor S"

# What the calendar says of each state's habit at W 12:00, W 23:45 and S 12:00.
EXPECTED: dict[str, str] = {
    "daily_never_done": "PPP",
    "daily_done_today": "DDP",
    "daily_done_yesterday": "PPP",
    "daily_kept_to_yesterday": "PPP",
    "daily_kept_to_today": "DDP",
    "done_late_yesterday": "PPP",
    "done_late_today": "-DP",
    "weekdays": "PPN",
    "weekends": "NNP",
    "weekly_on_wednesdays": "PPN",
    "weekly_on_mondays": "NNN",
    "biweekly_on_week": "PPN",
    "biweekly_off_week": "NNN",
    "monthly_on_the_25th": "NNN",
    "ended_yesterday": "NNN",
    "ends_today": "PPN",
    "starts_tomorrow": "NNP",
    # the calendar shows a paused habit's day; a paused habit is not among the active ones
    "paused": "PPP",
    "one_time_long_ago": "NNN",
    "one_time_begun_today": "PPN",
    "custom": "NNN",
    "no_recurrence_stored": "NNN",
}
assert EXPECTED.keys() == STATES.keys()

USERS = {name: seed_user_uid(f"{MARK}_{name}") for name in STATES}
SEVEN = seed_user_uid(f"{MARK}_seven")
HTTP = seed_user_uid(f"{MARK}_http")
MANY = seed_user_uid(f"{MARK}_many")
ALL_USERS = [*USERS.values(), SEVEN, HTTP, MANY]
# One more paused habit than this and the learner's alive habits pass a read of a hundred.
PAUSED_BESIDE_THE_ACTIVE_ONE = 100
BARE_HABIT = f"habit.{MARK}-no-recurrence-stored"


class Env:
    def __init__(
        self,
        client: httpx.AsyncClient,
        services: Any,  # boundary: the composed Services container
        habits: dict[str, str],
        seven: list[str],
        oldest_of_many: str,
    ) -> None:
        self.client = client
        self.services = services
        self.habits = habits
        self.seven = seven
        self.oldest_of_many = oldest_of_many


async def _wipe(driver: AsyncDriver) -> None:
    async with driver.session() as session:
        await session.run(
            """
            MATCH (n)
            WHERE n.uid IN $users OR n.user_uid IN $users
               OR EXISTS { (u:User)-[:OWNS]->(n) WHERE u.uid IN $users }
            DETACH DELETE n
            """,
            users=ALL_USERS,
        )


async def _sign_in(client: httpx.AsyncClient, user: str) -> None:
    assert (await client.get(f"/sign-in/{user}")).status_code == 200


async def _date_habit(driver: AsyncDriver, user: str, habit: str, state: State) -> None:
    """Date a door-created habit: when it began, and when it starts or ends if the state says."""
    async with driver.session() as session:
        result = await session.run(
            """
            MATCH (:User {uid: $user})-[:OWNS]->(h:Habit {uid: $habit})
            SET h.created_at = datetime($began)
            FOREACH (_ IN CASE WHEN $started IS NULL THEN [] ELSE [1] END |
                     SET h.started_at = datetime($started))
            FOREACH (_ IN CASE WHEN $ends IS NULL THEN [] ELSE [1] END |
                     SET h.recurrence_end_date = date($ends))
            RETURN count(h) AS dated
            """,
            user=user,
            habit=habit,
            began=at(state.began, 8).isoformat(),
            started=at(state.started, 8).isoformat() if state.started else None,
            ends=state.ends.isoformat() if state.ends else None,
        )
        record = await result.single()
        assert record is not None and record["dated"] == 1, (user, habit)


async def _seed_bare_habit(driver: AsyncDriver, user: str, state: State) -> None:
    """A habit with no recurrence stored, as a vault file without the field leaves it."""
    async with driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $user})
            CREATE (h:Entity:Habit {uid: $habit, title: $habit, entity_type: $type,
                                    status: $active, user_uid: $user,
                                    created_at: datetime($began), updated_at: datetime($began)})
            CREATE (u)-[:OWNS]->(h)
            """,
            user=user,
            habit=BARE_HABIT,
            type=EntityType.HABIT.value,
            active=EntityStatus.ACTIVE.value,
            began=at(state.began, 8).isoformat(),
        )


async def _seed_paused_habits(driver: AsyncDriver, user: str, count: int) -> None:
    """``count`` paused habits begun on W, each later than a habit begun on OLD."""
    async with driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $user})
            UNWIND range(1, $count) AS n
            CREATE (h:Entity:Habit {uid: $stem + toString(n), title: $stem + toString(n),
                                    entity_type: $type, status: $paused, user_uid: $user,
                                    created_at: datetime($began) + duration({seconds: n}),
                                    updated_at: datetime($began) + duration({seconds: n})})
            CREATE (u)-[:OWNS]->(h)
            """,
            user=user,
            count=count,
            stem=f"habit.{MARK}-paused-",
            type=EntityType.HABIT.value,
            paused=EntityStatus.PAUSED.value,
            began=at(W, 8).isoformat(),
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    await _wipe(driver)
    async with signed_in_client(skuel_app, HTTP, MARK) as client:
        async with driver.session() as session:
            await session.run(
                "UNWIND $users AS uid MERGE (u:User {uid: uid}) SET u.title = uid",
                users=ALL_USERS,
            )

        habits: dict[str, str] = {}
        for name, state in STATES.items():
            user = USERS[name]
            if state.pattern is None:
                await _seed_bare_habit(driver, user, state)
                habits[name] = BARE_HABIT
                continue
            await _sign_in(client, user)
            habits[name] = await create(
                client,
                "habits",
                f"{MARK} {name}",
                recurrence_pattern=state.pattern.value,
                target_days_per_week=state.target,
            )
            await _date_habit(driver, user, habits[name], state)
            if state.paused:
                paused = await client.post(
                    f"/api/habits/{habits[name]}/status",
                    data={"status": EntityStatus.PAUSED.value},
                )
                assert paused.status_code == 200, paused.text
                assert "Invalid status" not in paused.text
            for when in state.done:
                with travelled(when):
                    kept = await services.habits.completions.record_completion(habits[name], user)
                    assert kept.is_ok, (name, kept)

        await _sign_in(client, SEVEN)
        seven = [
            await create(
                client,
                "habits",
                f"{MARK} seven {n}",
                recurrence_pattern=RecurrencePattern.DAILY.value,
                target_days_per_week=7,
            )
            for n in range(7)
        ]
        for habit in seven:
            await _date_habit(driver, SEVEN, habit, State(RecurrencePattern.DAILY))

        await _sign_in(client, MANY)
        oldest_of_many = await create(
            client,
            "habits",
            f"{MARK} the oldest of many",
            recurrence_pattern=RecurrencePattern.DAILY.value,
            target_days_per_week=7,
        )
        await _date_habit(driver, MANY, oldest_of_many, State(RecurrencePattern.DAILY))
        await _seed_paused_habits(driver, MANY, PAUSED_BESIDE_THE_ACTIVE_ONE)

        await _sign_in(client, HTTP)
        yield Env(client, services, habits, seven, oldest_of_many)
    await _wipe(driver)


async def _rich(env: Env, user: str) -> RichUserContext:
    """The builder itself, past the context cache: the clock moves between reads."""
    built = await env.services.context.context_builder.build_rich(user)
    assert built.is_ok, built
    return built.value


def _hub(env: Env, context: RichUserContext) -> Any:  # boundary: the composed hub
    hub = env.services.context_intelligence.create(context)
    hub.zpd_service = None
    return hub


def _asked(label: str) -> list[tuple[str, str]]:
    """Each state asked at the instant, with what the calendar says of its habit there."""
    column = list(INSTANTS).index(label)
    return [(name, EXPECTED[name][column]) for name in STATES if EXPECTED[name][column] != "-"]


def _offerable(env: Env, name: str, verdict: str, context: RichUserContext) -> bool:
    """A habit may be offered when it is pending on the day and among the active habits."""
    return verdict == "P" and env.habits[name] in context.active_habit_uids


AT_EACH_INSTANT = pytest.mark.parametrize("label", list(INSTANTS))


# =============================================================================
# Premises
# =============================================================================


async def test_the_premise_the_late_instant_is_on_two_days(env: Env) -> None:
    """At W 23:45 the zone's day is W and UTC's is the day after: a reader of the wrong
    day sees Thursday."""
    day, hour, minute = INSTANTS["W 23:45"]
    with travelled(at(day, hour, minute)):
        assert today_in(current_zone()) == W
        assert datetime.now(UTC).date() == W + timedelta(days=1)
        assert datetime.now().date() == W + timedelta(days=1), "the process clock is UTC's"


@AT_EACH_INSTANT
async def test_the_premise_the_calendar_says_what_each_state_expects(env: Env, label: str) -> None:
    day, hour, minute = INSTANTS[label]
    wrong: dict[str, object] = {}
    with travelled(at(day, hour, minute)):
        for name, verdict in _asked(label):
            items = await env.services.calendar.habit_items_for_day(
                USERS[name], today_in(current_zone())
            )
            assert items.is_ok, (name, items)
            said = {
                item.source_uid: (item.occurrence_data or {}).get("status") for item in items.value
            }
            expected = {
                "P": {env.habits[name]: CompletionStatus.PENDING.value},
                "D": {env.habits[name]: CompletionStatus.DONE.value},
                "N": {},
            }[verdict]
            if said != expected:
                wrong[name] = said

    assert wrong == {}


async def test_the_premise_the_states_reach_both_kinds_of_candidate(env: Env) -> None:
    """At W 12:00 a habit done today is among the at-risk habits (it was kept once in six
    weeks) and one kept every day is a daily habit not at risk: the at-risk item and the
    streak item are each asked about a habit that is done."""
    with travelled(at(W, 12)):
        once = await _rich(env, USERS["daily_done_today"])
        kept = await _rich(env, USERS["daily_kept_to_today"])

    assert env.habits["daily_done_today"] in once.get_habits_needing_reinforcement()
    assert env.habits["daily_kept_to_today"] in kept.daily_habits
    assert env.habits["daily_kept_to_today"] not in kept.get_habits_needing_reinforcement()


# =============================================================================
# One learner per state
# =============================================================================


@AT_EACH_INSTANT
async def test_the_daily_plan_offers_a_habit_only_when_it_is_pending(env: Env, label: str) -> None:
    day, hour, minute = INSTANTS[label]
    wrong: dict[str, object] = {}
    offered = 0
    with travelled(at(day, hour, minute)):
        for name, verdict in _asked(label):
            context = await _rich(env, USERS[name])
            plan = await _hub(env, context).get_ready_to_work_on_today()
            assert plan.is_ok, (name, plan)
            expected = (env.habits[name],) if _offerable(env, name, verdict, context) else ()
            offered += len(expected)
            if plan.value.habits != expected:
                wrong[name] = (verdict, plan.value.habits)

    assert wrong == {}
    assert offered >= 5, "the instant offers some habits, so an empty plan is not the pass"


@AT_EACH_INSTANT
async def test_the_schedule_offers_a_habit_only_when_it_is_pending(env: Env, label: str) -> None:
    """The schedule's candidates are the at-risk habits and the daily ones."""
    day, hour, minute = INSTANTS[label]
    wrong: dict[str, object] = {}
    offered = 0
    with travelled(at(day, hour, minute)):
        for name, verdict in _asked(label):
            context = await _rich(env, USERS[name])
            habit = env.habits[name]
            candidate = habit in {
                *context.get_habits_needing_reinforcement(),
                *context.daily_habits,
            }
            answered = await _hub(env, context).get_schedule_aware_recommendations(
                max_recommendations=50
            )
            assert answered.is_ok, (name, answered)
            said = [rec.uid for rec in answered.value if rec.entity_type == EntityType.HABIT.value]
            expected = [habit] if candidate and _offerable(env, name, verdict, context) else []
            offered += len(expected)
            if said != expected:
                wrong[name] = (verdict, said)

    assert wrong == {}
    assert offered >= 5, "the instant offers some habits, so an empty answer is not the pass"


# =============================================================================
# One learner, more alive habits than a page holds
# =============================================================================


async def test_a_habit_older_than_a_hundred_others_is_still_offered(env: Env) -> None:
    """The learner's one active habit is older than a hundred paused ones. The calendar
    reads it with them, and the plan and the schedule offer it."""
    with travelled(at(W, 12)):
        context = await _rich(env, MANY)
        items = await env.services.calendar.habit_items_for_day(MANY, today_in(current_zone()))
        hub = _hub(env, context)
        plan = await hub.get_ready_to_work_on_today()
        answered = await hub.get_schedule_aware_recommendations(max_recommendations=50)

    assert context.active_habit_uids == [env.oldest_of_many]
    assert items.is_ok, items
    assert {
        item.source_uid: (item.occurrence_data or {}).get("status") for item in items.value
    } == {env.oldest_of_many: CompletionStatus.PENDING.value}
    assert plan.is_ok and answered.is_ok, (plan, answered)
    assert list(plan.value.habits) == [env.oldest_of_many]
    assert [rec.uid for rec in answered.value if rec.entity_type == EntityType.HABIT.value] == [
        env.oldest_of_many
    ]


# =============================================================================
# One learner, seven daily habits, two done today
# =============================================================================


async def test_the_slots_take_the_first_three_pending_habits(env: Env) -> None:
    """Five of the seven are pending. The plan's first slot takes the first three of them
    in the ranking and its daily slot the two left; the schedule takes the first three
    at risk and the first three daily ones, a habit at risk offered as that."""
    with travelled(at(W, 12)):
        ranked_before = await env.services.habits.get_at_risk_habits_for_user(
            await _rich(env, SEVEN), limit=7
        )
        assert ranked_before.is_ok, ranked_before
        assert len(ranked_before.value) == 7
    done = {ranked_before.value[0].uid, ranked_before.value[3].uid}
    with travelled(at(W, 9)):
        for habit in done:
            kept = await env.services.habits.completions.record_completion(habit, SEVEN)
            assert kept.is_ok, kept

    with travelled(at(W, 12)):
        context = await _rich(env, SEVEN)
        ranking = await env.services.habits.get_at_risk_habits_for_user(context, limit=7)
        assert ranking.is_ok, ranking
        hub = _hub(env, context)
        plan = await hub.get_ready_to_work_on_today()
        uncapped = await hub.get_ready_to_work_on_today(respect_capacity=False)
        answered = await hub.get_schedule_aware_recommendations(max_recommendations=50)

    assert set(context.daily_habits) == set(env.seven)
    first_slot = [habit.uid for habit in ranking.value if habit.uid not in done][:3]
    left_out = [uid for uid in context.daily_habits if uid not in done and uid not in first_slot]
    assert (len(first_slot), len(left_out)) == (3, 2)
    assert plan.is_ok and uncapped.is_ok, (plan, uncapped)
    assert [habit.uid for habit in uncapped.value.contextual_habits] == first_slot
    assert list(uncapped.value.habits) == [*first_slot, *left_out]
    # the learner's day is the default 60 minutes: three habits and one more fill it
    assert list(plan.value.habits) == [*first_slot, left_out[0]]

    at_risk = context.get_habits_needing_reinforcement()
    protect = [uid for uid in at_risk if uid not in done][:3]
    maintain = [
        uid
        for uid in [uid for uid in context.daily_habits if uid not in done][:3]
        if uid not in at_risk
    ]
    assert answered.is_ok, answered
    said = {
        rec.uid: rec.streak_at_risk
        for rec in answered.value
        if rec.entity_type == EntityType.HABIT.value
    }
    assert said == {**dict.fromkeys(maintain, False), **dict.fromkeys(protect, True)}
    assert said, "five habits are pending: some are recommended"
    assert not done & said.keys()


# =============================================================================
# Over HTTP, at the run's clock
# =============================================================================


async def test_with_every_habit_done_the_doors_name_no_habit(env: Env) -> None:
    """``GET /api/context/next-action`` and the Insights "right now" card name the learner's
    daily habits, and name none once each is completed at ``POST /api/habits/track``."""
    titles = [f"{MARK} http {n}" for n in range(4)]
    habits = [
        await create(
            env.client,
            "habits",
            title,
            recurrence_pattern=RecurrencePattern.DAILY.value,
            target_days_per_week=7,
        )
        for title in titles
    ]

    before = await env.client.get("/api/context/next-action")
    card_before = await env.client.get("/insights/hub/right-now")
    assert before.status_code == 200, before.text
    named_before = before.json()["recommended_action"]["at_risk_habits"]
    assert len(named_before) == 3 and set(named_before) <= set(habits)
    assert card_before.status_code == 200, card_before.text
    assert sum(title in card_before.text for title in titles) == 3

    for habit in habits:
        tracked = await env.client.post("/api/habits/track", json={"habit_uid": habit})
        assert tracked.status_code == 201, tracked.text

    after = await env.client.get("/api/context/next-action")
    card_after = await env.client.get("/insights/hub/right-now")
    assert after.status_code == 200, after.text
    assert after.json()["recommended_action"]["at_risk_habits"] == []
    assert card_after.status_code == 200, card_after.text
    assert [title for title in titles if title in card_after.text] == []
