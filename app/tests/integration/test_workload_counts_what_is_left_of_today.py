"""
The workload score counts what is left of today
===============================================

``UserContext.items_left_today`` is the one count the workload score divides: the tasks
due today that are still open and the overdue ones, today's events that are not marked
completed, and the daily habits that recur today and are not done
(``pending_daily_habits``). The score is that count over ``available_minutes_daily // 15``,
capped at 1.0. Each test here builds real contexts over a real graph at both depths;
nothing is stubbed.

**One learner per state.** Each learner owns the items of one state, made at the real
create doors and moved by the real status doors; a habit is then dated by typed ``SET``s
(the door has no field for when a habit began or ends) and its completions are recorded by
the habits' own completion writer at their instants. The clock is travelled in
``America/Vancouver``, which the module makes the app default zone whatever the run's
environment names, so no assertion depends on the day the suite runs or on its zone:

    W 00:15   a Wednesday, a quarter past midnight
    W 12:00   the same Wednesday at noon
    W 23:45   the same Wednesday, when UTC is already on Thursday
    S 12:00   the Saturday after

``HABITS`` names, per habit state and instant, what a learner holding that one habit has
left: ``P`` the habit is daily, recurs on the day and is pending (one item), ``D`` it
recurs and is done, ``N`` it does not recur on the day, ``X`` it is not a daily habit,
``-`` not asked (the state's completion is later than the instant). The same verdicts
are read from the calendar (``CalendarService.habit_items_for_day``), whose pending set
the context's must equal.

``TABLE`` names, per task and event state at Wednesday noon, the count left and the score,
each worked by hand from the seed.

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
from core.models.event.calendar_models import pending_habit_uids
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    import httpx
    from neo4j import AsyncDriver

    from core.services.user import UserContext

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.usefixtures("held_run_clock"),
    NEEDS_THE_APP,
]

MARK = "zzzwlt"
ZONE = ZoneInfo(DEFAULT_TIMEZONE)
W = date(2027, 1, 6)
S = date(2027, 1, 9)
OLD = W - timedelta(days=42)
YESTERDAY = W - timedelta(days=1)
TOMORROW = W + timedelta(days=1)
NEXT_WEEK = W + timedelta(days=7)
THREE_DAYS_AGO = W - timedelta(days=3)

INSTANTS: dict[str, tuple[date, int, int]] = {
    "W 00:15": (W, 0, 15),
    "W 12:00": (W, 12, 0),
    "W 23:45": (W, 23, 45),
    "S 12:00": (S, 12, 0),
}
NOON = "W 12:00"
DEPTHS = pytest.mark.parametrize("depth", ["standard", "rich"])


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE)


def travelled(label: str) -> time_machine.travel:
    day, hour, minute = INSTANTS[label]
    return travelled_to(at(day, hour, minute))


def travelled_to(when: datetime) -> time_machine.travel:
    """A number moves the clock alone; an aware datetime would move the process's zone."""
    return time_machine.travel(when.timestamp(), tick=False)


@pytest.fixture(scope="module", autouse=True)
def the_app_default_zone_is_the_modules() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as environment:
        environment.delenv(TIMEZONE_ENV_VAR, raising=False)
        yield


# ----------------------------------------------------------------------------------------
# The habit states
# ----------------------------------------------------------------------------------------
class Habit:
    def __init__(
        self,
        verdicts: str,
        pattern: RecurrencePattern | None,
        *,
        target: int = 7,
        started: datetime | None = None,
        ends: date | None = None,
        paused: bool = False,
        done: tuple[datetime, ...] = (),
    ) -> None:
        self.verdicts = dict(zip(INSTANTS, verdicts.split(), strict=True))
        self.pattern = pattern
        self.target = target
        self.started = started
        self.ends = ends
        self.paused = paused
        self.done = done


DAILY = RecurrencePattern.DAILY
#                                      W 00:15  W 12:00  W 23:45  S 12:00
HABITS: dict[str, Habit] = {
    "daily, never done": Habit("P P P P", DAILY),
    "daily, done today at 09:00": Habit("- D D P", DAILY, done=(at(W, 9),)),
    "daily, done twice today": Habit("- D D P", DAILY, done=(at(W, 9), at(W, 10))),
    "daily, done yesterday at noon": Habit("P P P P", DAILY, done=(at(YESTERDAY, 12),)),
    # 23:30 on Tuesday in Vancouver is Wednesday in UTC: not done on Wednesday
    "daily, done at 23:30 yesterday": Habit("P P P P", DAILY, done=(at(YESTERDAY, 23, 30),)),
    "daily, done at 00:30 today": Habit("- D D P", DAILY, done=(at(W, 0, 30),)),
    # 23:30 on Wednesday in Vancouver is Thursday in UTC: done on Wednesday
    "daily, done at 23:30 today": Habit("- - D P", DAILY, done=(at(W, 23, 30),)),
    "weekdays": Habit("P P P N", RecurrencePattern.WEEKDAYS, target=5),
    "weekends": Habit("N N N P", RecurrencePattern.WEEKENDS, target=2),
    "daily, ended yesterday": Habit("N N N N", DAILY, ends=YESTERDAY),
    "daily, ends today": Habit("P P P N", DAILY, ends=W),
    "daily, starts tomorrow": Habit("N N N P", DAILY, started=at(TOMORROW, 8)),
    "daily, starts today": Habit("P P P P", DAILY, started=at(W, 8)),
    # 23:30 on Wednesday in Vancouver is Thursday in UTC: it starts on Wednesday
    "daily, starts at 23:30 today": Habit("P P P P", DAILY, started=at(W, 23, 30)),
    "daily, paused": Habit("X X X X", DAILY, paused=True),
    "weekly": Habit("X X X X", RecurrencePattern.WEEKLY, target=1),
    "no recurrence stored": Habit("X X X X", None),
}
LATE_TODAY = "daily, done at 23:30 today"
LATE_YESTERDAY = "daily, done at 23:30 yesterday"

# ----------------------------------------------------------------------------------------
# The task and event states, at Wednesday noon. name -> (items left, minutes in the day).
# The score is items / max(minutes // 15, 1), capped at 1.0.
# ----------------------------------------------------------------------------------------
TABLE: dict[str, tuple[int, int]] = {
    "nothing": (0, 60),
    "one task due today, open": (1, 60),
    "one task due today, completed": (0, 60),
    "one task due today, cancelled": (0, 60),
    "one task due three days ago, open": (1, 60),
    "one task due tomorrow": (0, 60),
    # blocked is an open status, so a blocked task due today is still left of today
    "one task blocked, due today": (1, 60),
    # overdue_task_uids holds no blocked task, so one past its day is not counted
    "one task blocked, past due": (0, 60),
    # today_task_uids lists by due date: a task scheduled today and due later is not counted
    "one task scheduled today, due next week": (0, 60),
    # The task door dates a task made with neither date to the day it was made:
    "twenty tasks made with no date, today": (20, 60),
    "twenty tasks made with no date, three days ago": (20, 60),
    "twenty tasks scheduled next week, no due date": (0, 60),
    "twenty tasks due next week": (0, 60),
    "one event today at 15:00": (1, 60),
    # an event whose time has passed and which nobody marked is still counted
    "one event today from 08:00 to 09:00": (1, 60),
    "one event today, completed": (0, 60),
    "one event today, cancelled": (0, 60),
    "one event tomorrow": (0, 60),
    # 20 due next week + 1 due today + 1 overdue + 1 completed today, 1 event,
    # 2 daily habits of which 1 is done: 2 tasks + 1 event + 1 habit over 300 // 15
    "mixed, over a 300-minute day": (4, 300),
    "one task due today, over a zero-minute day": (1, 0),
    "five tasks due today": (5, 60),
    # the five due later are open and are not left of today
    "five tasks due today and five due next week": (5, 60),
    "four daily habits, all done today": (0, 60),
    "four daily habits, none done": (4, 60),
    # 4 of 75 // 15 items is 0.8: near capacity, not at it
    "four tasks due today, over a 75-minute day": (4, 75),
}
SCORES = {name: min(1.0, items / max(minutes // 15, 1)) for name, (items, minutes) in TABLE.items()}
# worked by hand, so the comprehension above is held to them
assert SCORES["mixed, over a 300-minute day"] == 0.2
assert SCORES["one task due today, open"] == 0.25
assert SCORES["one task due today, over a zero-minute day"] == 1.0
assert SCORES["five tasks due today"] == 1.0
assert SCORES["four tasks due today, over a 75-minute day"] == 0.8
assert SCORES["twenty tasks due next week"] == 0.0

USERS = {name: seed_user_uid(f"{MARK}_{n}") for n, name in enumerate([*HABITS, *TABLE])}
ALL_USERS = list(USERS.values())
BARE_HABIT = f"habit.{MARK}-no-recurrence-stored"


async def _run(
    driver: AsyncDriver,
    query: str,
    **params: Any,  # boundary: Cypher parameters
) -> list[dict[str, Any]]:  # boundary: Neo4j record values
    async with driver.session() as session:
        return [dict(record) async for record in await session.run(query, **params)]


async def _wipe(driver: AsyncDriver) -> None:
    await _run(
        driver,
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


async def _date_habit(
    driver: AsyncDriver, user: str, habit: str, *, started: datetime | None, ends: date | None
) -> None:
    """The habit began six weeks before the Wednesday; the door has no field for these."""
    rows = await _run(
        driver,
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
        began=at(OLD, 8).astimezone(UTC).isoformat(),
        started=started.astimezone(UTC).isoformat() if started else None,
        ends=ends.isoformat() if ends else None,
    )
    assert rows[0]["dated"] == 1, (user, habit)


async def _seed_bare_habit(driver: AsyncDriver, user: str) -> str:
    """A habit node holding no recurrence, which the create door cannot make."""
    began = at(OLD, 8).astimezone(UTC).isoformat()
    await _run(
        driver,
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
        began=began,
    )
    return BARE_HABIT


async def _status(
    client: httpx.AsyncClient, driver: AsyncDriver, segment: str, uid: str, status: EntityStatus
) -> None:
    """The real status door, and the status it left stored."""
    answered = await client.post(f"/api/{segment}/{uid}/status", data={"status": status.value})
    assert answered.status_code == 200, (segment, status, answered.text)
    stored = await _run(driver, "MATCH (n {uid: $uid}) RETURN n.status AS status", uid=uid)
    assert stored[0]["status"] == status.value, (segment, uid, stored)


async def _due(driver: AsyncDriver, uid: str, day: date) -> None:
    """Re-date a task, keeping the type the door stored."""
    rows = await _run(
        driver,
        """
        MATCH (t:Task {uid: $uid})
        SET t.due_date = CASE WHEN valueType(t.due_date) STARTS WITH 'STRING'
                              THEN $day ELSE date($day) END
        RETURN count(t) AS dated
        """,
        uid=uid,
        day=day.isoformat(),
    )
    assert rows[0]["dated"] == 1, uid


class Env:
    def __init__(
        self,
        client: httpx.AsyncClient,
        services: Any,  # boundary: the composed Services container
        habit_uids: dict[str, str],
    ) -> None:
        self.client = client
        self.services = services
        self.habit_uids = habit_uids


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    await _wipe(driver)
    habit_uids: dict[str, str] = {}
    async with signed_in_client(skuel_app, ALL_USERS[0], MARK) as client:
        await _run(
            driver,
            "UNWIND $users AS uid MERGE (u:User {uid: uid}) SET u.title = uid",
            users=ALL_USERS,
        )

        async def daily_habit(user: str, title: str, state: Habit) -> str:
            assert state.pattern is not None
            uid = await create(
                client,
                "habits",
                f"{MARK} {title}",
                recurrence_pattern=state.pattern.value,
                target_days_per_week=state.target,
            )
            await _date_habit(driver, user, uid, started=state.started, ends=state.ends)
            if state.paused:
                await _status(client, driver, "habits", uid, EntityStatus.PAUSED)
            for when in state.done:
                with travelled_to(when):
                    kept = await services.habits.completions.record_completion(uid, user)
                    assert kept.is_ok, (title, kept)
            return uid

        for name, state in HABITS.items():
            user = USERS[name]
            await _sign_in(client, user)
            if state.pattern is None:
                habit_uids[name] = await _seed_bare_habit(driver, user)
            else:
                habit_uids[name] = await daily_habit(user, name, state)

        today, tomorrow, next_week = W.isoformat(), TOMORROW.isoformat(), NEXT_WEEK.isoformat()
        with travelled_to(at(W, 9)):
            for name, (_, minutes) in TABLE.items():
                user = USERS[name]
                await _sign_in(client, user)
                if minutes != 60:
                    saved = await services.user.update_preferences(
                        user, {"available_minutes_daily": minutes}
                    )
                    assert saved.is_ok, saved

                async def task(title: str, **fields: Any) -> str:  # boundary: JSON body fields
                    return await create(client, "tasks", f"{MARK} {title}", **fields)

                async def event(day: str, start: str = "15:00", end: str = "16:00") -> str:
                    return await create(
                        client,
                        "events",
                        f"{MARK} event",
                        event_date=day,
                        start_time=start,
                        end_time=end,
                    )

                async def habit(title: str, *, done: bool, user: str = user) -> None:
                    uid = await daily_habit(user, title, Habit("P P P P", DAILY))
                    if done:
                        kept = await services.habits.completions.record_completion(uid, user)
                        assert kept.is_ok, kept

                if name == "one task due today, open":
                    await task("due today", due_date=today)
                elif name == "one task due today, completed":
                    uid = await task("done today", due_date=today)
                    await _status(client, driver, "tasks", uid, EntityStatus.COMPLETED)
                elif name == "one task due today, cancelled":
                    uid = await task("cancelled today", due_date=today)
                    await _status(client, driver, "tasks", uid, EntityStatus.CANCELLED)
                elif name == "one task due three days ago, open":
                    await _due(driver, await task("overdue", due_date=today), THREE_DAYS_AGO)
                elif name == "one task due tomorrow":
                    await task("due tomorrow", due_date=tomorrow)
                elif name == "one task blocked, due today":
                    uid = await task("blocked today", due_date=today)
                    await _status(client, driver, "tasks", uid, EntityStatus.BLOCKED)
                elif name == "one task blocked, past due":
                    uid = await task("blocked past", due_date=today)
                    await _due(driver, uid, THREE_DAYS_AGO)
                    await _status(client, driver, "tasks", uid, EntityStatus.BLOCKED)
                elif name == "one task scheduled today, due next week":
                    await task("scheduled today", scheduled_date=today, due_date=next_week)
                elif name == "twenty tasks made with no date, today":
                    for n in range(20):
                        await task(f"undated {n}")
                elif name == "twenty tasks made with no date, three days ago":
                    with travelled_to(at(THREE_DAYS_AGO, 9)):
                        await _sign_in(client, user)
                        for n in range(20):
                            await task(f"undated earlier {n}")
                    await _sign_in(client, user)
                elif name == "twenty tasks scheduled next week, no due date":
                    for n in range(20):
                        await task(f"scheduled {n}", scheduled_date=next_week)
                elif name == "twenty tasks due next week":
                    for n in range(20):
                        await task(f"later {n}", due_date=next_week)
                elif name == "one event today at 15:00":
                    await event(today)
                elif name == "one event today from 08:00 to 09:00":
                    await event(today, "08:00", "09:00")
                elif name == "one event today, completed":
                    await _status(
                        client, driver, "events", await event(today), EntityStatus.COMPLETED
                    )
                elif name == "one event today, cancelled":
                    await _status(
                        client, driver, "events", await event(today), EntityStatus.CANCELLED
                    )
                elif name == "one event tomorrow":
                    await event(tomorrow)
                elif name == "mixed, over a 300-minute day":
                    for n in range(20):
                        await task(f"mixed later {n}", due_date=next_week)
                    await task("mixed due today", due_date=today)
                    await _due(driver, await task("mixed overdue", due_date=today), THREE_DAYS_AGO)
                    uid = await task("mixed done", due_date=today)
                    await _status(client, driver, "tasks", uid, EntityStatus.COMPLETED)
                    await event(today)
                    await habit("mixed pending", done=False)
                    await habit("mixed done", done=True)
                elif name == "one task due today, over a zero-minute day":
                    await task("zero due today", due_date=today)
                elif name == "five tasks due today":
                    for n in range(5):
                        await task(f"cap {n}", due_date=today)
                elif name == "five tasks due today and five due next week":
                    for n in range(5):
                        await task(f"ten {n}", due_date=today)
                        await task(f"ten later {n}", due_date=next_week)
                elif name == "four daily habits, all done today":
                    for n in range(4):
                        await habit(f"all done {n}", done=True)
                elif name == "four daily habits, none done":
                    for n in range(4):
                        await habit(f"none done {n}", done=False)
                elif name == "four tasks due today, over a 75-minute day":
                    for n in range(4):
                        await task(f"near {n}", due_date=today)
                else:
                    assert name == "nothing", name

        await _sign_in(client, ALL_USERS[0])
        yield Env(client, services, habit_uids)
    await _wipe(driver)


async def _build(env: Env, depth: str, user: str) -> UserContext:
    builder = env.services.context.context_builder
    built = await (builder.build_rich(user) if depth == "rich" else builder.build(user))
    assert built.is_ok, (depth, user, built)
    context: UserContext = built.value
    return context


def _asked(label: str) -> list[tuple[str, str]]:
    return [
        (name, state.verdicts[label])
        for name, state in HABITS.items()
        if state.verdicts[label] != "-"
    ]


# ----------------------------------------------------------------------------------------
# The premises
# ----------------------------------------------------------------------------------------
async def test_the_premise_the_module_is_dated_as_its_docstring_says() -> None:
    assert ZONE.key == "America/Vancouver"
    assert (W.weekday(), S.weekday()) == (2, 5)
    # the late instant, and the two late completions, sit on a different day in UTC
    assert at(W, 23, 45).astimezone(UTC).date() == TOMORROW
    assert at(W, 23, 30).astimezone(UTC).date() == TOMORROW
    assert at(YESTERDAY, 23, 30).astimezone(UTC).date() == W
    for label in INSTANTS:
        verdicts = {verdict for _, verdict in _asked(label)}
        assert {"P", "N", "X"} <= verdicts, label
    assert {"D"} <= {verdict for _, verdict in _asked("W 23:45")}


@pytest.mark.parametrize("label", list(INSTANTS))
async def test_the_premise_the_calendar_says_what_each_habit_state_expects(
    env: Env, label: str
) -> None:
    """The verdicts in ``HABITS`` are the calendar's own, read here from its day items."""
    with travelled(label):
        today = today_in(current_zone())
        assert today == INSTANTS[label][0]
        for name, verdict in _asked(label):
            items = await env.services.calendar.habit_items_for_day(USERS[name], today)
            assert items.is_ok, (name, items)
            pending = env.habit_uids[name] in pending_habit_uids(items.value)
            listed = any(item.source_uid == env.habit_uids[name] for item in items.value)
            if verdict == "P":
                assert pending, (label, name)
            elif verdict == "D":
                assert listed and not pending, (label, name)
            elif verdict == "N":
                assert not listed, (label, name)


# ----------------------------------------------------------------------------------------
# The habits left today
# ----------------------------------------------------------------------------------------
@DEPTHS
@pytest.mark.parametrize("label", list(INSTANTS))
async def test_a_daily_habit_is_left_when_it_recurs_today_and_is_not_done(
    env: Env, label: str, depth: str
) -> None:
    with travelled(label):
        for name, verdict in _asked(label):
            context = await _build(env, depth, USERS[name])
            uid = env.habit_uids[name]

            assert context.daily_habits == ([] if verdict == "X" else [uid]), (label, name)
            assert context.pending_daily_habits == ([uid] if verdict == "P" else []), (label, name)
            assert context.items_left_today() == (1 if verdict == "P" else 0), (label, name)
            assert context.current_workload_score == (0.25 if verdict == "P" else 0.0), (
                label,
                name,
            )


@DEPTHS
@pytest.mark.parametrize("label", list(INSTANTS))
async def test_the_habits_left_are_the_calendars_pending_daily_habits(
    env: Env, label: str, depth: str
) -> None:
    """The context's set against ``CalendarService.habit_items_for_day``'s, state by state."""
    with travelled(label):
        today = today_in(current_zone())
        compared = 0
        for name, _ in _asked(label):
            user = USERS[name]
            items = await env.services.calendar.habit_items_for_day(user, today)
            assert items.is_ok, (name, items)
            pending_on_the_calendar = pending_habit_uids(items.value)
            context = await _build(env, depth, user)

            assert context.pending_daily_habits == [
                uid for uid in context.daily_habits if uid in pending_on_the_calendar
            ], (label, name)
            compared += 1
        assert compared == len(_asked(label)) >= 12


@DEPTHS
async def test_a_completion_late_today_reaches_the_build_that_night(env: Env, depth: str) -> None:
    """Done at 23:30 in the user's zone and read at 23:45, when UTC is on the next day:
    the completion is among the stamps the build reads, and it fell on today. The
    completion at 23:30 the evening before, a Wednesday in UTC, did not."""
    with travelled("W 23:45"):
        late_today = await _build(env, depth, USERS[LATE_TODAY])
        late_yesterday = await _build(env, depth, USERS[LATE_YESTERDAY])

    assert late_today.daily_habits == [env.habit_uids[LATE_TODAY]]
    assert late_today.pending_daily_habits == []
    assert late_today.current_workload_score == 0.0
    assert late_yesterday.pending_daily_habits == [env.habit_uids[LATE_YESTERDAY]]
    assert late_yesterday.current_workload_score == 0.25


# ----------------------------------------------------------------------------------------
# The count and the score
# ----------------------------------------------------------------------------------------
@DEPTHS
@pytest.mark.parametrize("name", list(TABLE))
async def test_the_score_is_what_is_left_of_today_over_the_days_capacity(
    env: Env, name: str, depth: str
) -> None:
    items, minutes = TABLE[name]
    with travelled(NOON):
        context = await _build(env, depth, USERS[name])

    assert context.available_minutes_daily == minutes
    assert context.current_workload_score == SCORES[name], name
    assert context.items_left_today() == items, name
    assert context.is_overwhelmed is (SCORES[name] >= 1.0)


@DEPTHS
async def test_the_mixed_day_counts_each_kind_once(env: Env, depth: str) -> None:
    """23 tasks open, 1 completed today, 1 event, 2 daily habits: 2 tasks (one due today,
    one overdue), the event and the habit not yet done are left."""
    with travelled(NOON):
        context = await _build(env, depth, USERS["mixed, over a 300-minute day"])

    assert len(context.active_task_uids) == 22
    assert len(context.today_task_uids) == 2  # the open one and the completed one
    assert len(context.overdue_task_uids) == 1
    assert len(context.today_event_uids) == 1
    assert (len(context.daily_habits), len(context.pending_daily_habits)) == (2, 1)
    assert context.items_left_today() == 4
    assert context.current_workload_score == 4 / 20


@DEPTHS
@pytest.mark.parametrize(
    ("name", "level", "text"),
    [
        (
            "five tasks due today",
            "at_capacity",
            "You're at your daily capacity (5 items left today) — be selective about taking on more.",
        ),
        (
            "five tasks due today and five due next week",
            "at_capacity",
            "You're at your daily capacity (5 items left today) — be selective about taking on more.",
        ),
        (
            "one task due today, over a zero-minute day",
            "at_capacity",
            "You're at your daily capacity (1 item left today) — be selective about taking on more.",
        ),
        (
            "four tasks due today, over a 75-minute day",
            "high",
            "You're near your daily capacity (4 items left today) — be selective about taking on more.",
        ),
    ],
)
async def test_the_warning_names_the_count_the_score_was_made_from(
    env: Env, name: str, level: str, text: str, depth: str
) -> None:
    with travelled(NOON):
        context = await _build(env, depth, USERS[name])

    assert context.get_capacity_warnings()["workload"] == {
        "level": level,
        "score": SCORES[name],
        "items_left_today": TABLE[name][0],
        "message": text,
    }


@DEPTHS
@pytest.mark.parametrize(
    "name",
    [
        "twenty tasks due next week",
        "four daily habits, all done today",
        "mixed, over a 300-minute day",
    ],
)
async def test_a_day_with_room_left_gets_no_workload_warning(
    env: Env, name: str, depth: str
) -> None:
    with travelled(NOON):
        context = await _build(env, depth, USERS[name])

    assert "workload" not in context.get_capacity_warnings()


# ----------------------------------------------------------------------------------------
# The doors
# ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "name",
    ["mixed, over a 300-minute day", "twenty tasks due next week", "five tasks due today"],
)
async def test_the_dashboard_reports_the_score(env: Env, name: str) -> None:
    with travelled(NOON):
        await _sign_in(env.client, USERS[name])
        response = await env.client.get("/api/context/dashboard")

    assert response.status_code == 200, response.text
    assert response.json()["capacity"]["current_workload"] == SCORES[name]


async def test_the_search_banner_says_how_many_items_are_left_today(env: Env) -> None:
    """The banner reads a context already built for the learner; it builds none."""
    user = USERS["five tasks due today and five due next week"]
    with travelled(NOON):
        await _sign_in(env.client, user)
        warmed = await env.services.user.get_rich_unified_context(user)
        assert warmed.is_ok, warmed
        response = await env.client.get("/search/results", params={"query": MARK})

    assert response.status_code == 200, response.text
    assert "You&#x27;re at your daily capacity (5 items left today)" in response.text or (
        "You're at your daily capacity (5 items left today)" in response.text
    )
    assert "active items" not in response.text
