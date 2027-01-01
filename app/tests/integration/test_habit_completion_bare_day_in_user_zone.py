"""
A habit completed for a day is completed on that day in the user's zone
=======================================================================

A completion asked for by its day alone (``"2027-01-06"``) is stamped at that day's first
instant in the user's zone, so every reader that asks which day it fell on in that zone
answers the day that was asked for. Two doors hand ``HabitsService.track_habit`` a day:

- the calendar's per-day door, ``POST /cal/habit/{uid}/complete`` ("Mark Complete" in the
  item-details modal), through ``CalendarService.record_habit_occurrence``;
- ``POST /api/habits/track``, whose ``date`` may also carry a time: that string is the
  instant it names, as written.

Each test reads the real services over a real graph; nothing is stubbed. Every habit is
created at the habits' real create door and then dated by a typed ``SET`` (the door has no
field for when a habit began). The clock is travelled by a number, so the process stays on
UTC, as the app's is.

**One learner per zone** (``America/Vancouver``, ``UTC``, ``Asia/Tokyo``), each at a local
time whose UTC day is another day where the zone has one: the service method runs in the
learner's zone (``zone_scope``), whatever the app default is.

**One learner for what a completion's day feeds**: a streak, ``last_completed``, and the
adherence of a weekends habit and a weekdays habit, which count a completion only on a day
of their kind.

**Two learners over HTTP**, on the app default zone, which the module makes
``America/Vancouver`` whatever the run's environment names. Each signs in on the travelled
clock: a session cookie is refused at an instant earlier than the one it was signed at, so
one signed on the run's clock stops working once the run's date passes the travelled one.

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
from core.models.enums.habit_enums import CompletionStatus
from core.utils.timestamp_helpers import as_utc, day_of, today_in
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone, zone_scope
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    import httpx
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzbdz"
VANCOUVER = ZoneInfo("America/Vancouver")
assert VANCOUVER.key == DEFAULT_TIMEZONE, "the HTTP learners are on the app default zone"

W = date(2027, 1, 6)
FRIDAY, SATURDAY, MONDAY = date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 11)
assert (W.weekday(), FRIDAY.weekday(), SATURDAY.weekday(), MONDAY.weekday()) == (2, 4, 5, 0)
BEGAN = W - timedelta(days=42)  # every habit here began six weeks before W

# Per learner: the zone, the local time on W the door is used at, and the UTC day then.
ZONES: dict[str, tuple[ZoneInfo, time, date]] = {
    "vancouver": (VANCOUVER, time(23, 45), W + timedelta(days=1)),
    "utc": (ZoneInfo("UTC"), time(12), W),
    "tokyo": (ZoneInfo("Asia/Tokyo"), time(1), W - timedelta(days=1)),
}
IN_EACH_ZONE = pytest.mark.parametrize("name", list(ZONES))

USERS = {name: seed_user_uid(f"{MARK}_{name}") for name in ZONES}
FEEDS = seed_user_uid(f"{MARK}_feeds")
DOOR = seed_user_uid(f"{MARK}_door")
TRACK = seed_user_uid(f"{MARK}_track")
ALL_USERS = [*USERS.values(), FEEDS, DOOR, TRACK]

PENDING, DONE = CompletionStatus.PENDING.value, CompletionStatus.DONE.value


def travelled(when: datetime) -> time_machine.travel:
    """The clock stood on the instant. The instant is handed over as a number, which moves
    the clock alone: an aware datetime would move the process's zone with it."""
    assert when.tzinfo is not None
    return time_machine.travel(when.timestamp(), tick=False)


def at(day: date, hour: int, minute: int = 0, zone: ZoneInfo = VANCOUVER) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=zone)


def first_instant(day: date, zone: ZoneInfo) -> datetime:
    """The day's first instant in the zone, as aware UTC."""
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


def stored_first_instant(day: date, zone: ZoneInfo = VANCOUVER) -> str:
    """The day's first instant in the zone as a completion stores it: an aware UTC string."""
    return first_instant(day, zone).isoformat()


@pytest.fixture(scope="module", autouse=True)
def the_app_default_zone_is_the_modules() -> Iterator[None]:
    """No learner here has chosen a zone, so a request follows the app default: Vancouver."""
    with pytest.MonkeyPatch.context() as environment:
        environment.delenv(TIMEZONE_ENV_VAR, raising=False)
        yield


class Env:
    def __init__(
        self,
        client: httpx.AsyncClient,
        services: Any,  # boundary: the composed Services container
        driver: AsyncDriver,
        habits: dict[str, str],
    ) -> None:
        self.client = client
        self.services = services
        self.driver = driver
        self.habits = habits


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


async def _habit(
    env_client: httpx.AsyncClient,
    driver: AsyncDriver,
    user: str,
    title: str,
    pattern: RecurrencePattern,
    zone: ZoneInfo,
) -> str:
    """A habit of ``user``'s, created at the door and begun at 08:00 on BEGAN in ``zone``."""
    await _sign_in(env_client, user)
    days = {RecurrencePattern.WEEKDAYS: 5, RecurrencePattern.WEEKENDS: 2}.get(pattern, 7)
    habit = await create(
        env_client,
        "habits",
        f"{MARK} {title}",
        recurrence_pattern=pattern.value,
        target_days_per_week=days,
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


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    await _wipe(driver)
    async with signed_in_client(skuel_app, DOOR, MARK) as client:
        async with driver.session() as session:
            await session.run(
                "UNWIND $users AS uid MERGE (u:User {uid: uid}) SET u.title = uid",
                users=ALL_USERS,
            )
        daily = RecurrencePattern.DAILY
        habits = {
            name: await _habit(client, driver, USERS[name], name, daily, zone)
            for name, (zone, _, _) in ZONES.items()
        }
        for title, pattern in (
            ("feeds daily", daily),
            ("feeds weekends", RecurrencePattern.WEEKENDS),
            ("feeds weekdays", RecurrencePattern.WEEKDAYS),
        ):
            habits[title] = await _habit(client, driver, FEEDS, title, pattern, VANCOUVER)
        habits["door"] = await _habit(client, driver, DOOR, "door", daily, VANCOUVER)
        habits["track"] = await _habit(client, driver, TRACK, "track", daily, VANCOUVER)
        yield Env(client, services, driver, habits)
    await _wipe(driver)


async def _stored_stamps(env: Env, habit: str) -> list[str]:
    """Every completion node of the habit, as stored."""
    async with env.driver.session() as session:
        result = await session.run(
            "MATCH (c:HabitCompletion {habit_uid: $habit}) "
            "RETURN toString(c.completed_at) AS at ORDER BY at",
            habit=habit,
        )
        return [record["at"] async for record in result]


async def _calendar_says(env: Env, user: str, habit: str, days: list[date]) -> dict[date, Any]:
    """What the calendar says of the habit on each day, in the current zone."""
    said: dict[date, Any] = {}  # boundary: a status, or None for no occurrence
    for day in days:
        items = await env.services.calendar.habit_items_for_day(user, day)
        assert items.is_ok, (day, items)
        said[day] = {
            item.source_uid: (item.occurrence_data or {}).get("status") for item in items.value
        }.get(habit)
    return said


# =============================================================================
# The calendar's door, one learner per zone
# =============================================================================


@IN_EACH_ZONE
async def test_the_premise_the_door_is_used_when_utc_is_on_the_day_the_table_names(
    name: str,
) -> None:
    """In Vancouver the door is used when UTC is a day ahead, in Tokyo when UTC is a day
    behind; the process clock is UTC's throughout."""
    zone, local_time, utc_day = ZONES[name]
    with zone_scope(zone), travelled(datetime.combine(W, local_time, tzinfo=zone)):
        assert today_in(current_zone()) == W
        assert datetime.now(UTC).date() == utc_day
        assert datetime.now().date() == utc_day, "the process clock is UTC's"
    assert {utc_day - W for _, _, utc_day in ZONES.values()} == {
        timedelta(days=-1),
        timedelta(0),
        timedelta(days=1),
    }


@IN_EACH_ZONE
async def test_a_day_completed_at_the_calendars_door_reads_done_on_that_day(
    env: Env, name: str
) -> None:
    """The day reads done, the day before and the day after still read pending, and a
    second use of the door answers the first completion and writes nothing."""
    zone, local_time, _ = ZONES[name]
    user, habit = USERS[name], env.habits[name]
    days = [W - timedelta(days=1), W, W + timedelta(days=1)]

    with zone_scope(zone), travelled(datetime.combine(W, local_time, tzinfo=zone)):
        before = await _calendar_says(env, user, habit, days)
        first = await env.services.calendar.record_habit_occurrence(user, habit, W.isoformat())
        after_first = await _calendar_says(env, user, habit, days)
        stamps_after_first = await _stored_stamps(env, habit)
        second = await env.services.calendar.record_habit_occurrence(user, habit, W.isoformat())
        after_second = await _calendar_says(env, user, habit, days)
        stamps_after_second = await _stored_stamps(env, habit)
        stored = await env.services.habits.get(habit)

    assert before == dict.fromkeys(days, PENDING)
    assert first.is_ok, first
    assert after_first == {days[0]: PENDING, W: DONE, days[2]: PENDING}
    assert len(stamps_after_first) == 1

    assert second.is_ok, second
    assert second.value.uid == first.value.uid
    assert stamps_after_second == stamps_after_first
    assert after_second == after_first

    assert stored.is_ok, stored
    assert stored.value.total_completions == 1
    assert stored.value.current_streak == 1
    assert day_of(stored.value.last_completed, zone) == W

    assert as_utc(first.value.completed_at) == first_instant(W, zone)
    assert stamps_after_first == [stored_first_instant(W, zone)]


# =============================================================================
# What a completion's day feeds
# =============================================================================


async def test_a_day_completed_at_the_door_extends_the_streak_it_follows(env: Env) -> None:
    """Kept on Friday evening as it happened, then Saturday completed at the door: two days
    running, the last of them Saturday."""
    habit = env.habits["feeds daily"]
    with zone_scope(VANCOUVER):
        with travelled(at(FRIDAY, 20)):
            kept = await env.services.habits.completions.record_completion(habit, FEEDS)
            assert kept.is_ok, kept
            assert datetime.now().date() == SATURDAY, "Friday evening is Saturday in UTC"
        with travelled(at(SATURDAY, 23, 45)):
            done = await env.services.calendar.record_habit_occurrence(
                FEEDS, habit, SATURDAY.isoformat()
            )
            said = await _calendar_says(env, FEEDS, habit, [FRIDAY, SATURDAY])
            stored = await env.services.habits.get(habit)
            streak = await env.services.habits.get_habit_streak(habit)

    assert done.is_ok, done
    assert said == {FRIDAY: DONE, SATURDAY: DONE}
    assert stored.is_ok, stored
    assert stored.value.total_completions == 2
    assert stored.value.current_streak == 2
    assert stored.value.best_streak == 2
    assert day_of(stored.value.last_completed, VANCOUVER) == SATURDAY
    assert streak.is_ok and streak.value["current_streak"] == 2, streak


async def test_a_day_completed_at_the_door_counts_for_a_habit_of_that_kind_of_day(
    env: Env,
) -> None:
    """A weekends habit completed for a Saturday and a weekdays habit completed for a
    Monday each kept one of the days their adherence expects."""
    weekends, weekdays = env.habits["feeds weekends"], env.habits["feeds weekdays"]
    with zone_scope(VANCOUVER):
        with travelled(at(SATURDAY, 10)):
            saturday = await env.services.calendar.record_habit_occurrence(
                FEEDS, weekends, SATURDAY.isoformat()
            )
        with travelled(at(MONDAY, 9)):
            monday = await env.services.calendar.record_habit_occurrence(
                FEEDS, weekdays, MONDAY.isoformat()
            )
        with travelled(at(MONDAY, 12)):
            read = [
                (await env.services.habits.get(weekends)).value,
                (await env.services.habits.get(weekdays)).value,
            ]
            rates = await env.services.habits.get_adherence_rates(read)

    assert saturday.is_ok and monday.is_ok, (saturday, monday)
    assert rates.is_ok, rates
    # The thirty days to Monday the 11th hold nine weekend days and twenty-one weekdays.
    assert rates.value == {weekends: pytest.approx(1 / 9), weekdays: pytest.approx(1 / 21)}
    assert [day_of(habit.last_completed, VANCOUVER) for habit in read] == [SATURDAY, MONDAY]


# =============================================================================
# Over HTTP, on the app default zone
# =============================================================================


async def test_completed_at_the_calendars_door_the_habit_is_no_longer_offered(env: Env) -> None:
    """Late on W in Vancouver, when UTC is on the day after: ``GET /api/context/next-action``
    and the Insights "right now" card name the learner's habit, and neither names it once
    the day is completed at ``POST /cal/habit/{uid}/complete``. A second post answers
    completed and writes nothing."""
    habit, title = env.habits["door"], f"{MARK} door"
    with travelled(at(W, 23, 45)):
        await _sign_in(env.client, DOOR)
        before = await env.client.get("/api/context/next-action")
        card_before = await env.client.get("/insights/hub/right-now")
        posted = await env.client.post(
            f"/cal/habit/{habit}/complete", data={"on_date": W.isoformat()}
        )
        after = await env.client.get("/api/context/next-action")
        card_after = await env.client.get("/insights/hub/right-now")
        stamps = await _stored_stamps(env, habit)
        again = await env.client.post(
            f"/cal/habit/{habit}/complete", data={"on_date": W.isoformat()}
        )
        stamps_again = await _stored_stamps(env, habit)
        said = await _calendar_says(env, DOOR, habit, [W - timedelta(days=1), W])

    assert before.status_code == 200, before.text
    assert before.json()["recommended_action"]["at_risk_habits"] == [habit]
    assert card_before.status_code == 200 and title in card_before.text, card_before.text

    assert posted.status_code == 200, posted.text
    assert "Completed ✓" in posted.text
    assert stamps == [stored_first_instant(W)]

    assert after.status_code == 200, after.text
    assert after.json()["recommended_action"]["at_risk_habits"] == []
    assert card_after.status_code == 200 and title not in card_after.text, card_after.text

    assert again.status_code == 200 and "Completed ✓" in again.text, again.text
    assert stamps_again == stamps
    assert said == {W - timedelta(days=1): PENDING, W: DONE}


async def test_tracked_by_its_day_a_completion_is_on_that_day_and_a_time_is_its_instant(
    env: Env,
) -> None:
    """``POST /api/habits/track``: a ``date`` with no time is that day in the learner's zone;
    a ``date`` with a time is the instant it names, read in UTC without an offset, and is
    stored in UTC."""
    habit = env.habits["track"]
    monday, tuesday, sunday = W - timedelta(days=2), W - timedelta(days=1), W - timedelta(days=3)
    sent = {
        "a day": monday.isoformat(),
        "a time": f"{tuesday.isoformat()}T18:30:00",
        "a time with an offset": f"{sunday.isoformat()}T20:00:00+02:00",
    }
    with travelled(at(W, 12)):
        await _sign_in(env.client, TRACK)
        answered = {
            what: await env.client.post(
                "/api/habits/track", json={"habit_uid": habit, "date": text}
            )
            for what, text in sent.items()
        }
        stamps = await _stored_stamps(env, habit)
        days = [W - timedelta(days=n) for n in range(4, -1, -1)]
        with zone_scope(VANCOUVER):
            said = await _calendar_says(env, TRACK, habit, days)

    assert {what: response.status_code for what, response in answered.items()} == dict.fromkeys(
        sent, 201
    )
    assert {what: response.json()["completed_at"] for what, response in answered.items()} == {
        "a day": stored_first_instant(monday),
        "a time": "2027-01-05T18:30:00+00:00",
        "a time with an offset": "2027-01-03T18:00:00+00:00",
    }
    assert stamps == [
        "2027-01-03T18:00:00+00:00",
        stored_first_instant(monday),
        "2027-01-05T18:30:00+00:00",
    ]
    # 18:30 UTC on Tuesday and 18:00 UTC on Sunday are each that day's morning in Vancouver.
    assert said == {
        W - timedelta(days=4): PENDING,
        sunday: DONE,
        monday: DONE,
        tuesday: DONE,
        W: PENDING,
    }
