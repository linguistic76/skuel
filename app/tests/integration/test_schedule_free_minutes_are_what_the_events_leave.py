"""
The schedule's free minutes are what the calendar's events leave of the day
===========================================================================

The Insights "right now" card (``GET /insights/hub/right-now``, hub method 8) marks each
task and habit it offers "fits your time" or "longer than the time you have". The time is
the next eight hours less the minutes the user's events take of them, capped at the day's
minutes (``available_minutes_daily``). The workload score takes none of it: a score at its
cap recommends rest, and the work the card offers beside it still fits the day it is
offered for.

Two learners, each built by the real builder over what the real doors stored, on the
default 60-minute day:

    full   four open tasks, two due today and two due next week, and two daily habits.
           The two tasks due today and the two habits are left of today, and four items
           fill the day (4 / (60 // 15)), so the score is at its cap; no event is in the
           horizon, so the day's 60 minutes are free and each task due today (30
           minutes) and each habit (15) fits.
    busy   one task due today, one daily habit, and one event from 12:20 to 20:00. The
           event leaves 20 of the horizon's minutes: the habit (15) fits, the task (30)
           does not. The score is 3 / 4 and takes nothing more.

The module stands on one Wednesday at noon in the app default zone, which it makes
``America/Vancouver`` whatever the run's environment names: the horizon is noon to 20:00
on that day, and "due today" is that Wednesday.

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
from core.models.enums.entity_enums import EntityType
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    import httpx

    from core.models.context_types import ScheduleAwareRecommendation
    from core.services.user.unified_user_context import RichUserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

ZONE = ZoneInfo(DEFAULT_TIMEZONE)
WEDNESDAY = date(2027, 1, 6)
NOON = datetime.combine(WEDNESDAY, time(12), tzinfo=ZONE)

FULL_MARK = "zzzsfmfull"
BUSY_MARK = "zzzsfmbusy"
FULL = seed_user_uid(FULL_MARK)
BUSY = seed_user_uid(BUSY_MARK)

FITS = "fits your time"
TOO_LONG = "longer than the time you have"


@pytest.fixture(scope="module")
def at_noon_on_the_wednesday() -> Iterator[None]:
    """The clock stands on the Wednesday at noon in the module's zone, from before either
    learner signs in to after the last read. The instant is handed over as a number, so
    the process stays on UTC, as the app's is."""
    with pytest.MonkeyPatch.context() as environment:
        environment.delenv(TIMEZONE_ENV_VAR, raising=False)
        assert current_zone() == ZONE
        with time_machine.travel(NOON.timestamp(), tick=False):
            assert datetime.now() == NOON.astimezone(UTC).replace(tzinfo=None)
            yield


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        clients: dict[str, httpx.AsyncClient],
        titles: dict[str, str],
        uids: dict[str, str],
    ) -> None:
        self.services = services
        self.clients = clients
        self.titles = titles
        self.uids = uids


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp, at_noon_on_the_wednesday: None) -> AsyncIterator[Env]:
    today, next_week = WEDNESDAY.isoformat(), (WEDNESDAY + timedelta(days=7)).isoformat()
    titles = {
        "full today 0": f"{FULL_MARK} due today 0",
        "full today 1": f"{FULL_MARK} due today 1",
        "full later 0": f"{FULL_MARK} due next week 0",
        "full later 1": f"{FULL_MARK} due next week 1",
        "full habit 0": f"{FULL_MARK} daily habit 0",
        "full habit 1": f"{FULL_MARK} daily habit 1",
        "busy task": f"{BUSY_MARK} due today",
        "busy habit": f"{BUSY_MARK} daily habit",
        "busy event": f"{BUSY_MARK} long event",
    }
    async with (
        signed_in_client(skuel_app, FULL, FULL_MARK) as full,
        signed_in_client(skuel_app, BUSY, BUSY_MARK) as busy,
    ):
        uids = {
            name: await create(
                full, "tasks", titles[name], due_date=next_week if "later" in name else today
            )
            for name in titles
            if name.startswith(("full today", "full later"))
        }
        for name in ("full habit 0", "full habit 1"):
            uids[name] = await create(
                full,
                "habits",
                titles[name],
                recurrence_pattern=RecurrencePattern.DAILY.value,
                target_days_per_week=7,
            )
        uids["busy task"] = await create(busy, "tasks", titles["busy task"], due_date=today)
        uids["busy habit"] = await create(
            busy,
            "habits",
            titles["busy habit"],
            recurrence_pattern=RecurrencePattern.DAILY.value,
            target_days_per_week=7,
        )
        uids["busy event"] = await create(
            busy,
            "events",
            titles["busy event"],
            event_date=today,
            start_time="12:20",
            end_time="20:00",
        )
        yield Env(skuel_app.state.services, {FULL: full, BUSY: busy}, titles, uids)


# The builder itself, past the context cache: the module seeds after the app may build.
async def _rich(env: Env, user: str) -> RichUserContext:
    built = await env.services.context.context_builder.build_rich(user)
    assert built.is_ok, built
    return built.value


async def _schedule(env: Env, user: str) -> tuple[int, list[ScheduleAwareRecommendation]]:
    """The free minutes of the next eight hours, and every recommendation ranked on them."""
    intelligence = env.services.context_intelligence.create(await _rich(env, user))
    free = await intelligence._calculate_available_minutes(8)
    offered = await intelligence.get_schedule_aware_recommendations(max_recommendations=50)
    assert free.is_ok and offered.is_ok, (free, offered)
    return free.value, offered.value


def _fit(offered: list[ScheduleAwareRecommendation], kind: EntityType) -> dict[str, bool]:
    return {rec.uid: rec.fits_available_time for rec in offered if rec.entity_type == kind.value}


async def test_the_premise_each_day_is_what_the_module_says(env: Env) -> None:
    full, busy = await _rich(env, FULL), await _rich(env, BUSY)

    assert (full.available_minutes_daily, busy.available_minutes_daily) == (60, 60)
    assert set(full.active_task_uids) == {
        env.uids[name] for name in env.uids if name.startswith(("full today", "full later"))
    }
    assert set(full.today_task_uids) == {env.uids["full today 0"], env.uids["full today 1"]}
    assert (full.today_event_uids, full.overdue_task_uids) == ([], [])
    assert set(full.daily_habits) == {env.uids["full habit 0"], env.uids["full habit 1"]}
    assert full.pending_daily_habits == full.daily_habits
    assert full.items_left_today() == 4
    assert (full.current_workload_score, full.is_overwhelmed) == (1.0, True)

    assert busy.active_task_uids == [env.uids["busy task"]]
    assert busy.today_task_uids == [env.uids["busy task"]]
    assert busy.today_event_uids == [env.uids["busy event"]]
    assert busy.daily_habits == [env.uids["busy habit"]]
    assert busy.pending_daily_habits == [env.uids["busy habit"]]
    assert (busy.current_workload_score, busy.is_overwhelmed) == (0.75, False)


async def test_a_day_at_its_cap_has_its_sixty_minutes_and_each_task_due_today_fits(
    env: Env,
) -> None:
    free, offered = await _schedule(env, FULL)

    assert free == 60
    assert _fit(offered, EntityType.TASK) == {
        env.uids["full today 0"]: True,
        env.uids["full today 1"]: True,
    }
    assert _fit(offered, EntityType.HABIT) == {
        env.uids["full habit 0"]: True,
        env.uids["full habit 1"]: True,
    }
    # the score still recommends rest, ahead of the work
    assert offered[0].recommendation_type == "rest"


async def test_the_event_alone_takes_minutes_from_a_busy_day(env: Env) -> None:
    """Noon to 20:00, less 12:20 to 20:00: twenty minutes, whatever the score."""
    free, offered = await _schedule(env, BUSY)

    assert free == 20
    assert _fit(offered, EntityType.HABIT) == {env.uids["busy habit"]: True}
    assert _fit(offered, EntityType.TASK) == {env.uids["busy task"]: False}
    assert [rec for rec in offered if rec.recommendation_type == "rest"] == []


async def test_the_card_says_what_fits(env: Env) -> None:
    full = await env.clients[FULL].get("/insights/hub/right-now")
    busy = await env.clients[BUSY].get("/insights/hub/right-now")

    assert full.status_code == 200, full.text
    assert env.titles["full today 0"] in full.text and env.titles["full today 1"] in full.text
    assert "Take a Break" in full.text
    assert (full.text.count(FITS), full.text.count(TOO_LONG)) == (4, 0)

    assert busy.status_code == 200, busy.text
    assert env.titles["busy task"] in busy.text and env.titles["busy habit"] in busy.text
    assert "Take a Break" not in busy.text
    assert (busy.text.count(FITS), busy.text.count(TOO_LONG)) == (1, 1)
