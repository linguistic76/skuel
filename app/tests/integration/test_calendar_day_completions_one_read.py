"""
The day's habits are read with one completions read
===================================================

``CalendarService.habit_items_for_day`` answers each habit that recurs on a day, with whether
it is done on that day. It reads that day's completions of all of those habits in one
statement, so what it sends the graph does not grow with the habits a learner has. Neither
does what its two callers in the hub send: the daily plan and the schedule-aware
recommendations.

Each test reads the real services over a real graph; nothing is stubbed. Each completion is
recorded by the habits' own writer, at an instant the clock is travelled to. The clock is
travelled by a number, so the process stays on UTC, as the app's is.

**Two learners who differ only in how many habits they have.** Each has one active daily
habit, created at the habits' real create door, beside paused daily ones: three, and forty.
A paused habit recurs on the calendar's day like an active one. Every fourth paused habit is
done on the day, so the read has to tell the habits apart, not only reach them. The
statements each read sends are counted by ``statements_sent_by``; a per-habit read sent in a
loop is the control that shows the counter sees one statement for each.

**One learner per zone** (``America/Vancouver``, ``UTC``, ``Asia/Tokyo``), each with six
daily habits: done late on the day (23:30, the next UTC day in Vancouver), done early on it
(00:30, the UTC day before in Tokyo), done twice on it, done late on the day before, done
early on the day after, and never done. The day, the day before and the day after are each
read in the learner's zone (``zone_scope``), and one read answers all six habits.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
The module makes ``America/Vancouver`` the app default zone whatever the run's environment
names.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
import time_machine

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.constants import QueryLimit
from core.models.enums import RecurrencePattern
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.habit_enums import CompletionStatus
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone, zone_scope
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_cost import statements_sent_by
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    import httpx
    from neo4j import AsyncDriver

    from core.services.user.unified_user_context import RichUserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzcdo"
VANCOUVER = ZoneInfo("America/Vancouver")
assert VANCOUVER.key == DEFAULT_TIMEZONE, "the two counted learners are on the app default zone"

W = date(2027, 1, 6)
BEFORE, AFTER = W - timedelta(days=1), W + timedelta(days=1)
BEGAN = W - timedelta(days=42)  # every habit here began six weeks before W

PENDING, DONE = CompletionStatus.PENDING.value, CompletionStatus.DONE.value

# The counted learners: how many paused daily habits each has beside the active one.
PAUSED_HABITS = {"few": 3, "many": 40}
COUNTED = {name: seed_user_uid(f"{MARK}_{name}") for name in PAUSED_HABITS}

ZONES = {
    "vancouver": VANCOUVER,
    "utc": ZoneInfo("UTC"),
    "tokyo": ZoneInfo("Asia/Tokyo"),
}
IN_EACH_ZONE = pytest.mark.parametrize("name", list(ZONES))
ZONED = {name: seed_user_uid(f"{MARK}_{name}") for name in ZONES}

# Per habit of a zoned learner: the local (day, hour, minute) of each of its completions.
COMPLETED: dict[str, tuple[tuple[date, int, int], ...]] = {
    "late": ((W, 23, 30),),
    "early": ((W, 0, 30),),
    "twice": ((W, 7, 0), (W, 19, 0)),
    "the day before": ((BEFORE, 23, 30),),
    "the day after": ((AFTER, 0, 30),),
    "never": (),
}
# What the calendar says of each habit on the day before, the day and the day after.
EXPECTED: dict[date, dict[str, str]] = {
    BEFORE: {**dict.fromkeys(COMPLETED, PENDING), "the day before": DONE},
    W: {**dict.fromkeys(COMPLETED, PENDING), "late": DONE, "early": DONE, "twice": DONE},
    AFTER: {**dict.fromkeys(COMPLETED, PENDING), "the day after": DONE},
}

# The busy learner: two paused daily habits. On W the first is completed a page of times
# and the second once, by the completion whose uid sorts after every other.
BUSY = seed_user_uid(f"{MARK}_busy")
BUSY_COMPLETIONS = [f"hc_{n:016x}" for n in range(QueryLimit.BULK)]
LAST_COMPLETION = "hc_ffffffffffffffff"

ALL_USERS = [*COUNTED.values(), *ZONED.values(), BUSY]


def at(day: date, hour: int, minute: int = 0, zone: ZoneInfo = VANCOUVER) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=zone)


def travelled(when: datetime) -> time_machine.travel:
    """The clock stood on the instant. The instant is handed over as a number, which moves
    the clock alone: an aware datetime would move the process's zone with it."""
    assert when.tzinfo is not None
    return time_machine.travel(when.timestamp(), tick=False)


@pytest.fixture(scope="module", autouse=True)
def the_app_default_zone_is_the_modules() -> Iterator[None]:
    """No learner here has chosen a zone, so a hub method follows the app default: Vancouver."""
    with pytest.MonkeyPatch.context() as environment:
        environment.delenv(TIMEZONE_ENV_VAR, raising=False)
        yield


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        active: dict[str, str],
        paused: dict[str, list[str]],
        zoned: dict[str, dict[str, str]],
        busy: list[str],
    ) -> None:
        self.services = services
        self.active = active
        self.paused = paused
        self.zoned = zoned
        self.busy = busy

    def done_on_w(self, name: str) -> set[str]:
        """Every fourth paused habit of a counted learner, the first among them."""
        return set(self.paused[name][::4])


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


async def _daily_habit(
    client: httpx.AsyncClient, driver: AsyncDriver, user: str, title: str, zone: ZoneInfo
) -> str:
    """A daily habit of ``user``'s, created at the door and begun at 08:00 on BEGAN in ``zone``."""
    assert (await client.get(f"/sign-in/{user}")).status_code == 200
    habit = await create(
        client,
        "habits",
        f"{MARK} {title}",
        recurrence_pattern=RecurrencePattern.DAILY.value,
        target_days_per_week=7,
    )
    async with driver.session() as session:
        result = await session.run(
            """
            MATCH (:User {uid: $user})-[:OWNS]->(h:Habit {uid: $habit})
            SET h.created_at = datetime($began)
            RETURN count(h) AS dated
            """,
            user=user,
            habit=habit,
            began=at(BEGAN, 8, zone=zone).isoformat(),
        )
        record = await result.single()
        assert record is not None and record["dated"] == 1, (user, habit)
    return habit


async def _paused_daily_habits(driver: AsyncDriver, user: str, name: str, count: int) -> list[str]:
    """``count`` paused daily habits of ``user``'s, each begun on BEGAN."""
    uids = [f"habit.{MARK}-{name}-paused-{n}" for n in range(count)]
    async with driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $user})
            UNWIND $uids AS uid
            CREATE (h:Entity:Habit {uid: uid, title: uid, entity_type: $type, status: $paused,
                                    user_uid: $user, recurrence_pattern: $daily,
                                    target_days_per_week: 7,
                                    created_at: datetime($began), updated_at: datetime($began)})
            CREATE (u)-[:OWNS]->(h)
            """,
            user=user,
            uids=uids,
            type=EntityType.HABIT.value,
            paused=EntityStatus.PAUSED.value,
            daily=RecurrencePattern.DAILY.value,
            began=at(BEGAN, 8).isoformat(),
        )
    return uids


async def _completions_on_w(driver: AsyncDriver, user: str, habit: str, uids: list[str]) -> None:
    """``user``'s completions of ``habit`` at 09:00 on W in Vancouver, stored as the writer stores one."""
    stamp = at(W, 9).astimezone(UTC).replace(tzinfo=None).isoformat()
    async with driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $user})
            UNWIND $uids AS uid
            CREATE (c:HabitCompletion {uid: uid, habit_uid: $habit, user_uid: $user,
                                       completed_at: $stamp, created_at: $stamp,
                                       updated_at: $stamp})
            CREATE (u)-[:OWNS]->(c)
            """,
            user=user,
            habit=habit,
            uids=uids,
            stamp=stamp,
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    record = services.habits.completions.record_completion
    await _wipe(driver)
    async with signed_in_client(skuel_app, COUNTED["few"], MARK) as client:
        async with driver.session() as session:
            await session.run(
                "UNWIND $users AS uid MERGE (u:User {uid: uid}) SET u.title = uid",
                users=ALL_USERS,
            )

        active: dict[str, str] = {}
        paused: dict[str, list[str]] = {}
        for name, count in PAUSED_HABITS.items():
            user = COUNTED[name]
            active[name] = await _daily_habit(client, driver, user, f"{name} active", VANCOUVER)
            paused[name] = await _paused_daily_habits(driver, user, name, count)
            with zone_scope(VANCOUVER), travelled(at(W, 9)):
                for habit in paused[name][::4]:
                    kept = await record(habit, user)
                    assert kept.is_ok, (name, habit, kept)

        zoned: dict[str, dict[str, str]] = {}
        for name, zone in ZONES.items():
            user = ZONED[name]
            zoned[name] = {
                title: await _daily_habit(client, driver, user, f"{name} {title}", zone)
                for title in COMPLETED
            }
            for title, completions in COMPLETED.items():
                for day, hour, minute in completions:
                    with zone_scope(zone), travelled(at(day, hour, minute, zone)):
                        kept = await record(zoned[name][title], user)
                        assert kept.is_ok, (name, title, kept)

        busy = await _paused_daily_habits(driver, BUSY, "busy", 2)
        await _completions_on_w(driver, BUSY, busy[0], BUSY_COMPLETIONS)
        await _completions_on_w(driver, BUSY, busy[1], [LAST_COMPLETION])
        yield Env(services, active, paused, zoned, busy)
    await _wipe(driver)


async def _rich(env: Env, user: str) -> RichUserContext:
    """The builder itself, past the context cache."""
    built = await env.services.context.context_builder.build_rich(user)
    assert built.is_ok, built
    return built.value


def _hub(env: Env, context: RichUserContext) -> Any:  # boundary: the composed hub
    hub = env.services.context_intelligence.create(context)
    hub.zpd_service = None
    return hub


def _said(items: Any) -> dict[str, str]:  # boundary: a Result of calendar items
    assert items.is_ok, items
    return {item.source_uid: (item.occurrence_data or {}).get("status") for item in items.value}


# =============================================================================
# The counter
# =============================================================================


async def test_the_premise_the_counter_sees_one_statement_for_each_read_in_a_loop(
    env: Env,
) -> None:
    """A completions read sent once for each of the learner's forty-one habits is counted
    forty-one times: a read made per habit would not pass for one read."""
    habits = [env.active["many"], *env.paused["many"]]
    completions = env.services.habits.completions

    async def one_read_for_each_habit() -> list[Any]:  # boundary: Results of completions
        with zone_scope(VANCOUVER):
            return [
                await completions.get_completions_for_habit(habit, start_date=W, end_date=W)
                for habit in habits
            ]

    read, sent = await statements_sent_by(one_read_for_each_habit)

    assert all(result.is_ok for result in read), read
    assert len(habits) == 1 + PAUSED_HABITS["many"]
    assert len(sent) == len(habits)
    assert sum(len(result.value) for result in read) == len(env.done_on_w("many"))


# =============================================================================
# Two learners who differ in how many habits they have
# =============================================================================


async def test_the_day_read_sends_the_same_statements_for_few_habits_and_for_many(
    env: Env,
) -> None:
    """Each habit is answered, the done ones as done, and forty habits cost the graph no
    more statements than three."""
    calendar = env.services.calendar
    said: dict[str, dict[str, str]] = {}
    sent: dict[str, int] = {}
    with zone_scope(VANCOUVER), travelled(at(W, 12)):
        assert today_in(current_zone()) == W
        for name, user in COUNTED.items():
            items, statements = await statements_sent_by(
                lambda user=user: calendar.habit_items_for_day(user, W)
            )
            said[name] = _said(items)
            sent[name] = len(statements)

    for name in COUNTED:
        done = env.done_on_w(name)
        assert len(done) == len(env.paused[name][::4]) >= 1
        assert said[name] == {
            env.active[name]: PENDING,
            **{habit: DONE if habit in done else PENDING for habit in env.paused[name]},
        }
    assert sent["many"] == sent["few"], sent


async def test_a_day_holding_more_completions_than_a_page_answers_every_habit(env: Env) -> None:
    """The busy learner's day holds one completion more than a page, and the second
    habit's only completion is the last the read reaches. Both habits read done, for
    one statement more than a day that fits a page."""
    calendar = env.services.calendar
    often, once = env.busy
    driver: AsyncDriver = env.services.neo4j_driver
    async with driver.session() as session:
        result = await session.run(
            """
            MATCH (c:HabitCompletion {user_uid: $user})
            WITH c ORDER BY c.uid
            RETURN count(c) AS completions, last(collect(c.habit_uid)) AS last_names
            """,
            user=BUSY,
        )
        stored = await result.single()
    assert stored is not None
    assert stored["completions"] == QueryLimit.BULK + 1
    assert stored["last_names"] == once

    with zone_scope(VANCOUVER), travelled(at(W, 12)):
        items, statements = await statements_sent_by(lambda: calendar.habit_items_for_day(BUSY, W))
        _, a_page = await statements_sent_by(
            lambda: calendar.habit_items_for_day(COUNTED["few"], W)
        )
        the_day_after = await calendar.habit_items_for_day(BUSY, AFTER)

    assert _said(items) == {often: DONE, once: DONE}
    assert len(statements) == len(a_page) + 1
    assert _said(the_day_after) == {often: PENDING, once: PENDING}


async def test_the_daily_plan_sends_the_same_statements_for_few_habits_and_for_many(
    env: Env,
) -> None:
    """The plan offers each learner's one active habit, pending today, and reads the
    calendar's day for it."""
    offered: dict[str, tuple[str, ...]] = {}
    sent: dict[str, int] = {}
    with zone_scope(VANCOUVER), travelled(at(W, 12)):
        for name, user in COUNTED.items():
            hub = _hub(env, await _rich(env, user))
            plan, statements = await statements_sent_by(hub.get_ready_to_work_on_today)
            assert plan.is_ok, (name, plan)
            offered[name] = tuple(plan.value.habits)
            sent[name] = len(statements)

    assert offered == {name: (env.active[name],) for name in COUNTED}
    assert sent["many"] == sent["few"], sent


async def test_the_schedule_sends_the_same_statements_for_few_habits_and_for_many(
    env: Env,
) -> None:
    """The schedule-aware recommendations offer each learner's one active habit, and read
    the calendar's day for it."""
    offered: dict[str, list[str]] = {}
    sent: dict[str, int] = {}
    with zone_scope(VANCOUVER), travelled(at(W, 12)):
        for name, user in COUNTED.items():
            hub = _hub(env, await _rich(env, user))
            answered, statements = await statements_sent_by(
                lambda hub=hub: hub.get_schedule_aware_recommendations(max_recommendations=50)
            )
            assert answered.is_ok, (name, answered)
            offered[name] = [
                rec.uid for rec in answered.value if rec.entity_type == EntityType.HABIT.value
            ]
            sent[name] = len(statements)

    assert offered == {name: [env.active[name]] for name in COUNTED}
    assert sent["many"] == sent["few"], sent


# =============================================================================
# One learner per zone
# =============================================================================


@IN_EACH_ZONE
async def test_the_premise_a_late_and_an_early_completion_are_on_another_utc_day(
    name: str,
) -> None:
    """West of UTC the late completion is on the next UTC day, east of it the early one is
    on the UTC day before; the process clock is UTC's throughout."""
    zone = ZONES[name]
    utc_days: dict[str, date] = {}
    for title in ("late", "early"):
        ((day, hour, minute),) = COMPLETED[title]
        with zone_scope(zone), travelled(at(day, hour, minute, zone)):
            assert today_in(current_zone()) == W
            assert datetime.now().date() == datetime.now(UTC).date(), "the process clock is UTC's"
            utc_days[title] = datetime.now(UTC).date()

    assert (
        utc_days
        == {
            "vancouver": {"late": AFTER, "early": W},
            "utc": {"late": W, "early": W},
            "tokyo": {"late": W, "early": BEFORE},
        }[name]
    )


@IN_EACH_ZONE
async def test_one_read_answers_each_habit_by_its_own_completions_on_the_day(
    env: Env, name: str
) -> None:
    """A completion counts for the habit it names, on the day it falls on in the learner's
    zone: late or early on the day, or twice, the habit is done; a completion on the day
    before or the day after leaves the day pending."""
    zone, user, habits = ZONES[name], ZONED[name], env.zoned[name]
    said: dict[date, dict[str, str]] = {}
    with zone_scope(zone), travelled(at(AFTER, 12, zone=zone)):
        for day in EXPECTED:
            by_uid = _said(await env.services.calendar.habit_items_for_day(user, day))
            said[day] = {title: by_uid[habit] for title, habit in habits.items()}
            assert by_uid.keys() == set(habits.values())

    assert said == EXPECTED
