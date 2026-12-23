"""
Four context fields about goals and tasks, from the real doors to their readers
===============================================================================

    goal_deadlines        each active goal's target date
    at_risk_goals         the active goals with a target date whose progress is under the
                          share of their time already used, or whose date has passed
    this_week_task_uids   the tasks due from Monday to Sunday of the user's week
    task_priorities       each open task's priority as a number (rich build)

Eight learners, each seeded at the real create doors forty days before one Wednesday and
read on that Wednesday at noon:

    goals    one goal per state of the rule (``GOALS``): a goal runs from the seeding day
             to forty days after the Wednesday unless its row says otherwise, so half of
             its time is used
    behind   one goal, ten points behind         ok      one goal, ten points ahead
    empty    nothing
    prio     three tasks due the Wednesday, one of each priority
    many     seven tasks due the Wednesday: four low-priority, then three high-priority
    edge     three tasks due the Wednesday: one that states no priority, one completed,
             one cancelled
    week     tasks due around the edges of the week, open and finished

The readers are the sidebar's Goals dot, the three goal planning reads, the daily plan's
goal slot, the two goal risk reads and the Insights "right now" card.

The module makes the app default zone ``America/Vancouver`` whatever the run's
environment names. The week test stands on three instants: on the Sunday at 23:30 there
the UTC day is already the next Monday.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import re
from contextlib import AsyncExitStack
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
import time_machine

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.enums import Priority
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.task.task_update_intent import TaskUpdateIntent
from core.utils.timestamp_helpers import today_in, week_bounds
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

    import httpx

    from core.services.user import UserContext
    from core.services.user.unified_user_context import RichUserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

ZONE = ZoneInfo(DEFAULT_TIMEZONE)
DAY = timedelta(days=1)
WEDNESDAY = date(2027, 1, 6)
MONDAY, SUNDAY = week_bounds(WEDNESDAY)
SEEDED = WEDNESDAY - 40 * DAY
LATER = WEDNESDAY + 40 * DAY


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE)


NOON = _at(WEDNESDAY, 12)

# One goal per state. ``start`` and ``target`` default to the seeding day and forty days
# after the Wednesday; ``progress`` is the percent written through the progress door;
# ``move`` a status the goal is then given.
GOALS: dict[str, dict[str, Any]] = {  # boundary: a seed's dates, percent and status word
    "ahead": {"progress": 60},
    "exact": {"progress": 50},
    "three_points_behind": {"progress": 47},
    "behind": {"progress": 40},
    "untouched": {},
    "exact_at_7_of_50_days": {
        "start": WEDNESDAY - 7 * DAY,
        "target": WEDNESDAY + 43 * DAY,
        "progress": 14,
    },
    # Forty days of sixty, with the percent a tally of two in three is written as: read
    # back as a fraction it is a hair under two thirds, by float rounding alone.
    "two_thirds_by_tally": {"target": WEDNESDAY + 20 * DAY, "progress": 2 / 3 * 100},
    "no_target": {"target": None, "progress": 50},
    "no_start": {"start": None, "progress": 20},
    "no_start_date_passed": {"start": None, "target": WEDNESDAY - DAY, "progress": 50},
    "starts_today": {"start": WEDNESDAY},
    "due_today_half_done": {"target": WEDNESDAY, "progress": 50},
    "due_tomorrow_half_done": {"target": WEDNESDAY + DAY, "progress": 50},
    "due_tomorrow_nearly_done": {"target": WEDNESDAY + DAY, "progress": 99},
    "date_passed_half_done": {"target": WEDNESDAY - DAY, "progress": 50},
    "one_day_long_half_done": {"start": WEDNESDAY, "target": WEDNESDAY, "progress": 50},
    "one_day_long_done": {"start": WEDNESDAY, "target": WEDNESDAY, "progress": 100},
    "date_long_passed_done": {"target": SEEDED + 20 * DAY, "progress": 100},
    "achieved": {"target": WEDNESDAY - DAY, "progress": 80, "move": EntityStatus.COMPLETED.value},
    "cancelled": {"progress": 40, "move": EntityStatus.CANCELLED.value},
    "paused": {"progress": 40, "move": EntityStatus.PAUSED.value},
}
# The goals no longer active once seeded: a goal written to 100 percent is achieved by
# the progress door itself.
NOT_ACTIVE = {"one_day_long_done", "date_long_passed_done", "achieved", "cancelled", "paused"}
AT_RISK = {
    "three_points_behind",
    "behind",
    "untouched",
    "no_start_date_passed",
    "due_today_half_done",
    "due_tomorrow_half_done",
    "date_passed_half_done",
    "one_day_long_half_done",
}
# Behind the share of its time used, whatever its status: the two risk reads' line.
BEHIND = {
    "three_points_behind",
    "behind",
    "untouched",
    "due_today_half_done",
    "due_tomorrow_half_done",
    "date_passed_half_done",
    "one_day_long_half_done",
    "cancelled",
    "paused",
}
SMALL = {"behind": {"progress": 40}, "ok": {"progress": 60}}

TASKS: dict[str, dict[str, dict[str, Any]]] = {  # boundary: a seed's dates and words
    "prio": {
        "high": {"due": WEDNESDAY, "priority": "high"},
        "medium": {"due": WEDNESDAY, "priority": "medium"},
        "low": {"due": WEDNESDAY, "priority": "low"},
    },
    "many": {
        "low_1": {"due": WEDNESDAY, "priority": "low"},
        "low_2": {"due": WEDNESDAY, "priority": "low"},
        "low_3": {"due": WEDNESDAY, "priority": "low"},
        "low_4": {"due": WEDNESDAY, "priority": "low"},
        "high_1": {"due": WEDNESDAY, "priority": "high"},
        "high_2": {"due": WEDNESDAY, "priority": "high"},
        "high_3": {"due": WEDNESDAY, "priority": "high"},
    },
    "edge": {
        "no_priority": {"due": WEDNESDAY, "strip": "priority"},
        "completed": {"due": WEDNESDAY, "priority": "high", "move": EntityStatus.COMPLETED.value},
        "cancelled": {"due": WEDNESDAY, "priority": "high", "move": EntityStatus.CANCELLED.value},
    },
    "week": {
        "monday": {"due": MONDAY},
        "sunday": {"due": SUNDAY},
        "last_sunday": {"due": MONDAY - DAY},
        "next_monday": {"due": SUNDAY + DAY},
        "scheduled_in_the_week_no_due_date": {"scheduled": WEDNESDAY + 2 * DAY},
        "no_dates": {},
        "completed_monday": {"due": MONDAY, "move": EntityStatus.COMPLETED.value},
        "completed_last_sunday": {"due": MONDAY - DAY, "move": EntityStatus.COMPLETED.value},
        "cancelled_sunday": {"due": SUNDAY, "move": EntityStatus.CANCELLED.value},
    },
}
THIS_WEEK = {"monday", "sunday", "completed_monday", "cancelled_sunday"}
LOW_OF_MANY = {"low_1", "low_2", "low_3", "low_4"}
HIGH_OF_MANY = {"high_1", "high_2", "high_3"}

USERS = ["goals", "behind", "ok", "empty", "prio", "many", "edge", "week"]
MARKS = {name: f"zzzgtf{name}" for name in USERS}
UIDS = {name: seed_user_uid(MARKS[name]) for name in USERS}

BEHIND_SCHEDULE = "Behind schedule - need to accelerate progress"


@pytest.fixture(scope="module")
def in_the_default_zone() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as environment:
        environment.delenv(TIMEZONE_ENV_VAR, raising=False)
        assert current_zone() == ZONE
        yield


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        clients: dict[str, httpx.AsyncClient],
        uids: dict[str, dict[str, str]],
    ) -> None:
        self.services = services
        self.clients = clients
        self.uids = uids
        self.names = {uid: name for user in uids.values() for name, uid in user.items()}

    def named(self, uids: Any) -> set[str]:  # boundary: any collection of uids
        return {self.names[uid] for uid in uids}


def _travel(instant: datetime) -> time_machine.travel:
    """The process clock at ``instant``, handed over as a number: the process stays on
    UTC, as the app's is."""
    return time_machine.travel(instant.timestamp(), tick=False)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp, in_the_default_zone: None) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    uids: dict[str, dict[str, str]] = {name: {} for name in USERS}
    async with AsyncExitStack() as stack:
        with _travel(_at(SEEDED, 12)):
            clients = {
                name: await stack.enter_async_context(
                    signed_in_client(skuel_app, UIDS[name], MARKS[name])
                )
                for name in USERS
            }
            for user, goals in (
                ("goals", GOALS),
                *((name, {"only": spec}) for name, spec in SMALL.items()),
            ):
                for name, spec in goals.items():
                    start, target = spec.get("start", SEEDED), spec.get("target", LATER)
                    uids[user][name] = await create(
                        clients[user],
                        "goals",
                        f"{MARKS[user]} {name}",
                        start_date=start.isoformat() if start else None,
                        target_date=target.isoformat() if target else None,
                    )
            for user, tasks in TASKS.items():
                for name, spec in tasks.items():
                    fields: dict[str, Any] = {}  # boundary: JSON body fields
                    if "due" in spec:
                        fields["due_date"] = spec["due"].isoformat()
                    if "scheduled" in spec:
                        fields["scheduled_date"] = spec["scheduled"].isoformat()
                    if "priority" in spec:
                        fields["priority"] = spec["priority"]
                    uids[user][name] = await create(
                        clients[user], "tasks", f"{MARKS[user]} {name}", **fields
                    )

        traveller = _travel(NOON)
        traveller.start()
        try:
            assert datetime.now() == NOON.astimezone(UTC).replace(tzinfo=None)
            for user, goals in (
                ("goals", GOALS),
                *((name, {"only": spec}) for name, spec in SMALL.items()),
            ):
                for name, spec in goals.items():
                    uid = uids[user][name]
                    if "progress" in spec:
                        moved = await services.goals.update_goal_progress(
                            uid, float(spec["progress"])
                        )
                        assert moved.is_ok, (name, moved)
                    if spec.get("move") == EntityStatus.PAUSED.value:
                        moved = await services.goals.pause_goal(uid)
                        assert moved.is_ok, (name, moved)
                    elif "move" in spec:
                        moved = await services.goals.set_status(uid, spec["move"])
                        assert moved.is_ok, (name, moved)
            for user, tasks in TASKS.items():
                for name, spec in tasks.items():
                    uid = uids[user][name]
                    if "move" in spec:
                        moved = await services.tasks.update_task(
                            uid, TaskUpdateIntent(status=spec["move"])
                        )
                        assert moved.is_ok, (name, moved)
                    if "strip" in spec:  # a state no create door makes: the property absent
                        async with services.neo4j_driver.session() as session:
                            await session.run(
                                f"MATCH (t:Task {{uid: $uid}}) REMOVE t.{spec['strip']}", uid=uid
                            )
            # Each learner signed in forty days ago: sign in again on the day of the reads.
            for name, client in clients.items():
                assert (await client.get(f"/sign-in/{UIDS[name]}")).status_code == 200
                await services.user.activity.invalidate_context(UIDS[name], immediate=True)
            yield Env(services, clients, uids)
        finally:
            traveller.stop()


# The builder itself, past the context cache: the module seeds after the app may build.
async def _standard(env: Env, user: str) -> UserContext:
    built = await env.services.context.context_builder.build(UIDS[user])
    assert built.is_ok, built
    return built.value


async def _rich(env: Env, user: str) -> RichUserContext:
    built = await env.services.context.context_builder.build_rich(UIDS[user])
    assert built.is_ok, built
    return built.value


if TYPE_CHECKING:
    Build = Callable[[Env, str], Awaitable[UserContext]]

BOTH_DEPTHS = pytest.mark.parametrize("build", [_standard, _rich], ids=["standard", "rich"])


# --------------------------------------------------------------------------------------
# The premise
# --------------------------------------------------------------------------------------


async def test_the_premise_each_goal_is_stored_as_the_module_says(env: Env) -> None:
    goals = (await env.services.goals.get_user_goals(UIDS["goals"])).value
    by_name = {env.names[goal.uid]: goal for goal in goals}

    assert set(by_name) == set(GOALS)
    for name, spec in GOALS.items():
        goal = by_name[name]
        assert goal.start_date == spec.get("start", SEEDED), name
        assert goal.target_date == spec.get("target", LATER), name
    not_active = {name for name, goal in by_name.items() if goal.status != EntityStatus.ACTIVE}
    assert not_active == NOT_ACTIVE
    # the progress door wrote each figure; achieving a goal completes it
    figures = {name: goal.progress_percentage for name, goal in by_name.items()}
    assert figures == {
        name: (100.0 if name == "achieved" else float(spec.get("progress", 0)))
        for name, spec in GOALS.items()
    }


async def test_the_premise_the_day_is_the_wednesday(env: Env) -> None:
    assert today_in(current_zone()) == WEDNESDAY
    assert week_bounds(WEDNESDAY) == (date(2027, 1, 4), date(2027, 1, 10))


# --------------------------------------------------------------------------------------
# The goal fields, at both depths
# --------------------------------------------------------------------------------------


@BOTH_DEPTHS
async def test_each_active_goal_with_a_target_date_has_its_deadline(env: Env, build: Build) -> None:
    context = await build(env, "goals")

    deadlines = {env.names[uid]: day for uid, day in context.goal_deadlines.items()}

    assert deadlines == {
        name: spec.get("target", LATER)
        for name, spec in GOALS.items()
        if name not in NOT_ACTIVE and spec.get("target", LATER) is not None
    }


@BOTH_DEPTHS
async def test_the_goals_at_risk_are_the_ones_behind_or_past_their_date(
    env: Env, build: Build
) -> None:
    context = await build(env, "goals")

    assert len(context.at_risk_goals) == len(set(context.at_risk_goals))
    assert env.named(context.at_risk_goals) == AT_RISK


@BOTH_DEPTHS
@pytest.mark.parametrize(
    ("user", "at_risk", "deadlines"),
    [("behind", {"only"}, 1), ("ok", set(), 1), ("empty", set(), 0), ("prio", set(), 0)],
    ids=["behind", "ok", "empty", "tasks only"],
)
async def test_the_smallest_learners(
    env: Env, build: Build, user: str, at_risk: set[str], deadlines: int
) -> None:
    context = await build(env, user)

    assert env.named(context.at_risk_goals) == at_risk
    assert len(context.goal_deadlines) == deadlines


# --------------------------------------------------------------------------------------
# The readers of the goal fields
# --------------------------------------------------------------------------------------


def _goals_dot(badges: str) -> str:
    found = re.search(r'id="sidebar-badge-goals".*?title="Status: (\w+)"', badges, re.DOTALL)
    assert found, badges[:600]
    return found.group(1)


@pytest.mark.parametrize(
    ("user", "dot"),
    [("goals", "critical"), ("behind", "critical"), ("ok", "healthy"), ("empty", "healthy")],
)
async def test_the_sidebar_dot_is_critical_for_a_goal_at_risk(
    env: Env, user: str, dot: str
) -> None:
    badges = await env.clients[user].get("/api/sidebar/badges")

    assert badges.status_code == 200, badges.text[:300]
    assert _goals_dot(badges.text) == dot


async def _goal_rows(
    env: Env, path: str
) -> dict[str, dict[str, Any]]:  # boundary: the door's JSON rows
    answered = await env.clients["goals"].get(path)
    assert answered.status_code == 200, answered.text[:300]
    return {env.names[row["uid"]]: row for row in answered.json()}


async def test_the_advancing_goals_say_which_are_at_risk_and_how_far_their_date_is(
    env: Env,
) -> None:
    """``GET /api/goals/advancing`` reads the rich context."""
    rows = await _goal_rows(env, "/api/goals/advancing?limit=50")

    assert rows, "no goal is advancing: the read proves nothing"
    assert {name for name, row in rows.items() if row["is_at_risk"]} == AT_RISK & set(rows)
    assert AT_RISK & set(rows), "no goal at risk is advancing: the read proves nothing"
    for name, row in rows.items():
        target = GOALS[name].get("target", LATER)
        assert row["days_to_deadline"] == ((target - WEDNESDAY).days if target else None), name


async def test_the_stalled_goals_say_which_are_at_risk(env: Env) -> None:
    """``GET /api/goals/stalled`` reads the standard context."""
    rows = await _goal_rows(env, "/api/goals/stalled")

    assert set(rows) == {"untouched", "starts_today"}
    assert rows["untouched"]["is_at_risk"] is True
    assert rows["starts_today"]["is_at_risk"] is False
    assert {row["days_to_deadline"] for row in rows.values()} == {40}


async def test_the_achievable_goals_say_how_far_their_date_is(env: Env) -> None:
    """``GET /api/goals/achievable`` reads the standard context."""
    rows = await _goal_rows(env, "/api/goals/achievable")

    assert set(rows) == {"due_tomorrow_nearly_done"}
    assert rows["due_tomorrow_nearly_done"]["is_at_risk"] is False
    assert rows["due_tomorrow_nearly_done"]["days_to_deadline"] == 1


async def test_the_daily_plan_names_a_goal_at_risk_with_its_date_passed(env: Env) -> None:
    """The plan's goal slot holds two: the nearly done goal due tomorrow, then a half
    done goal a day past its date, which its deadline and its risk rank second. Two
    goals are in that state and rank the same; with neither field written the second
    place is the goal ten points ahead."""
    hub = env.services.context_intelligence.create(await _rich(env, "goals"))
    hub.zpd_service = None

    plan = await hub.get_ready_to_work_on_today()

    assert plan.is_ok, plan
    first, second = (env.names[uid] for uid in plan.value.goals)
    assert first == "due_tomorrow_nearly_done"
    assert second in {"date_passed_half_done", "no_start_date_passed"}


@pytest.mark.parametrize("path", ["/goals/risk-assessment", "/goals/predict-success"])
async def test_the_risk_reads_say_behind_schedule_for_a_goal_behind_its_pace(
    env: Env, path: str
) -> None:
    """Three points behind says it; done says nothing, on a one-day goal and on a goal
    long past its date."""
    said: set[str] = set()
    for name, uid in env.uids["goals"].items():
        answered = await env.clients["goals"].get(f"{path}?uid={uid}")
        assert answered.status_code == 200, (name, answered.text[:300])
        if BEHIND_SCHEDULE in answered.json()["risk_factors"]:
            said.add(name)

    assert said == BEHIND


# --------------------------------------------------------------------------------------
# The task fields
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("instant", "week"),
    [
        (NOON, THIS_WEEK),
        (_at(SUNDAY, 23, 30), THIS_WEEK),
        (_at(SUNDAY + DAY, 0, 30), {"next_monday"}),
    ],
    ids=["wednesday noon", "sunday 23:30", "next monday 00:30"],
)
@BOTH_DEPTHS
async def test_this_week_is_monday_to_sunday_of_the_users_week(
    env: Env, build: Build, instant: datetime, week: set[str]
) -> None:
    """Whatever the task's status. At 23:30 on the Sunday the UTC day is the Monday."""
    with _travel(instant):
        assert (instant.astimezone(UTC).date() - instant.date()).days == (
            1 if instant.hour == 23 else 0
        )
        context = await build(env, "week")

    assert len(context.this_week_task_uids) == len(set(context.this_week_task_uids))
    assert env.named(context.this_week_task_uids) == week


@BOTH_DEPTHS
async def test_a_learner_with_no_task_due_this_week_has_none(env: Env, build: Build) -> None:
    assert (await build(env, "goals")).this_week_task_uids == []
    assert env.named((await build(env, "prio")).this_week_task_uids) == set(TASKS["prio"])


async def test_each_open_task_carries_its_priority_as_a_number(env: Env) -> None:
    prio, edge, many = await _rich(env, "prio"), await _rich(env, "edge"), await _rich(env, "many")

    def by_name(context: RichUserContext) -> dict[str, float]:
        return {env.names[uid]: number for uid, number in context.task_priorities.items()}

    assert {name: spec["priority"] for name, spec in TASKS["prio"].items()} == {
        "high": Priority.HIGH.value,
        "medium": Priority.MEDIUM.value,
        "low": Priority.LOW.value,
    }
    assert by_name(prio) == {"high": 1.0, "medium": 0.5, "low": 0.25}
    assert by_name(edge) == {"no_priority": 0.5}
    assert by_name(many) == {
        **dict.fromkeys(LOW_OF_MANY, 0.25),
        **dict.fromkeys(HIGH_OF_MANY, 1.0),
    }


async def test_the_standard_build_writes_no_priority_numbers(env: Env) -> None:
    """The numbers are read from the rich build's task rows."""
    assert (await _standard(env, "prio")).task_priorities == {}


# --------------------------------------------------------------------------------------
# The "right now" card
# --------------------------------------------------------------------------------------


async def _offered_tasks(env: Env, user: str) -> list[tuple[str, float]]:
    hub = env.services.context_intelligence.create(await _rich(env, user))
    offered = await hub.get_schedule_aware_recommendations(max_recommendations=50)
    assert offered.is_ok, offered
    return [
        (env.names[rec.uid], rec.priority_score)
        for rec in offered.value
        if rec.entity_type == EntityType.TASK.value
    ]


async def _card(env: Env, user: str) -> str:
    card = await env.clients[user].get("/insights/hub/right-now")
    assert card.status_code == 200, card.text[:300]
    assert "couldn't be answered" not in card.text, card.text[:500]
    return card.text


def _title(user: str, name: str) -> str:
    return f"{MARKS[user]} {name}<"


async def test_the_card_ranks_todays_tasks_by_their_priority(env: Env) -> None:
    assert await _offered_tasks(env, "prio") == [("high", 1.0), ("medium", 0.5), ("low", 0.25)]

    card = await _card(env, "prio")

    places = [card.index(_title("prio", name)) for name in ("high", "medium", "low")]
    assert places == sorted(places)


async def test_the_card_offers_the_three_high_priority_tasks_of_seven_due_today(env: Env) -> None:
    """Four low-priority tasks and three high-priority ones are due today, and the card
    offers three: the three high-priority ones, in whatever order the build lists the
    seven. Three taken before the ranking are those three in one listing of 35."""
    context = await _rich(env, "many")
    assert env.named(context.today_task_uids) == LOW_OF_MANY | HIGH_OF_MANY

    offered = await _offered_tasks(env, "many")

    assert len(offered) == 3
    assert {name for name, _ in offered} == HIGH_OF_MANY
    assert {score for _, score in offered} == {1.0}

    card = await _card(env, "many")

    assert all(_title("many", name) in card for name in HIGH_OF_MANY)
    assert not any(_title("many", name) in card for name in LOW_OF_MANY)


async def test_the_card_offers_no_finished_task_due_today(env: Env) -> None:
    context = await _rich(env, "edge")
    # the three are due today, and the build says so of each: only one is open
    assert env.named(context.today_task_uids) == {"no_priority", "completed", "cancelled"}
    assert env.named(context.active_task_uids) == {"no_priority"}

    assert await _offered_tasks(env, "edge") == [("no_priority", 0.5)]

    card = await _card(env, "edge")

    assert _title("edge", "no_priority") in card
    assert _title("edge", "completed") not in card
    assert _title("edge", "cancelled") not in card
