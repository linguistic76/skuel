"""
A milestone makes no report
===========================

The analytics service's three milestone handlers are subscribed on the app's bus and
staged: a goal achieved, a learning path completed and a habit streak milestone each
generate no report and save no file. A milestone report waits for a place its learner
can open one.

One learner with a goal and a habit made at the real create doors. Each test gives the
composed analytics service its own empty report directory and records each report the
service is asked for. The goal is achieved at its status door; each of the three events
is then published on the app's own bus. After each, the directory is empty and no report
was asked for, and the test then asks for one and hands it to the service's writer: the
recorder sees it and its file lands in the directory read.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.events import publish_event
from core.events.goal_events import GoalAchieved
from core.events.habit_events import HabitStreakMilestone
from core.events.learning_events import LearningPathCompleted
from core.models.enums import AnalyticsDomain
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    create,
    seed_published_learning_path,
    signed_in_client,
)
from tests.integration._analytics_reports_rig import files, the_writer_fills_this_directory
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from pathlib import Path

    import httpx

    from core.events.base import BaseEvent

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzamnr"
USER = seed_user_uid(MARK)
PATH = f"lp.{MARK}.walked"
HTMX = {"HX-Request": "true"}
MILESTONES = ["goal", "path", "streak-7", "streak-30", "streak-100", "streak-365"]


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        client: httpx.AsyncClient,
        goal_uid: str,
        habit_uid: str,
    ) -> None:
        self.services = services
        self.analytics = services.analytics
        self.client = client
        self.goal_uid = goal_uid
        self.habit_uid = habit_uid

    def milestone(self, name: str) -> BaseEvent:
        if name == "goal":
            return GoalAchieved(goal_uid=self.goal_uid, user_uid=USER)
        if name == "path":
            return LearningPathCompleted(path_uid=PATH, user_uid=USER, kus_mastered=1)
        return HabitStreakMilestone(
            habit_uid=self.habit_uid,
            user_uid=USER,
            streak_length=int(name.removeprefix("streak-")),
            milestone_name=name,
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    async with signed_in_client(skuel_app, USER, MARK) as client:
        goal_uid = await create(client, "goals", f"{MARK} goal")
        habit_uid = await create(client, "habits", f"{MARK} habit")
        await seed_published_learning_path(services.neo4j_driver, PATH, f"{MARK} path")
        yield Env(services, client, goal_uid, habit_uid)


@pytest.fixture
def reports(env: Env, tmp_path: Path) -> Iterator[Path]:
    """The composed analytics service's report directory for one test: new and empty."""
    with pytest.MonkeyPatch.context() as service:
        service.setattr(env.analytics, "report_dir", tmp_path)
        assert files(env.analytics, tmp_path) == []
        yield tmp_path


@pytest.fixture
def asked(env: Env) -> Iterator[list[AnalyticsDomain]]:
    """The domain of each report the composed service is asked for during one test."""
    reports_asked: list[AnalyticsDomain] = []
    generate = env.analytics.generate_report

    async def recorded(
        user_uid: str,
        analytics_domain: AnalyticsDomain,
        *args: Any,  # boundary: the period, passed through
        **kwargs: Any,  # boundary: the period, passed through
    ) -> Any:  # boundary: the service's own Result
        reports_asked.append(analytics_domain)
        return await generate(user_uid, analytics_domain, *args, **kwargs)

    with pytest.MonkeyPatch.context() as service:
        service.setattr(env.analytics, "generate_report", recorded)
        yield reports_asked


async def _nothing_was_made(env: Env, reports: Path, asked: list[AnalyticsDomain]) -> None:
    """No report asked for and no file saved; then one of each, seen where it was looked for."""
    await env.services.event_bus.wait_for_pending_tasks(timeout_seconds=30)
    assert asked == []
    assert files(env.analytics, reports) == []

    await the_writer_fills_this_directory(env.analytics, USER, reports)
    assert asked == [AnalyticsDomain.GOALS]


def _subscribed(bus: Any, event_type: type, handler: Any) -> bool:  # boundary: the app's bus
    """Whether the bus holds ``handler`` for ``event_type``: taking it off drops one."""
    held = bus.get_handler_count(event_type)
    bus.unsubscribe(event_type, handler)
    dropped = held - bus.get_handler_count(event_type)
    if dropped:
        bus.subscribe(event_type, handler)
    return dropped == 1


async def test_each_handler_is_subscribed_on_the_apps_bus(env: Env) -> None:
    bus = env.services.event_bus
    analytics = env.analytics

    assert _subscribed(bus, GoalAchieved, analytics.handle_goal_achieved)
    assert _subscribed(bus, LearningPathCompleted, analytics.handle_learning_path_completed)
    assert _subscribed(bus, HabitStreakMilestone, analytics.handle_habit_streak_milestone)
    # A handler the bootstrap subscribes nowhere is not held.
    assert not _subscribed(bus, GoalAchieved, analytics.handle_habit_streak_milestone)


@pytest.mark.parametrize("name", MILESTONES)
async def test_a_milestone_published_on_the_bus_makes_no_report(
    env: Env, reports: Path, asked: list[AnalyticsDomain], name: str
) -> None:
    assert await publish_event(env.services.event_bus, env.milestone(name))

    await _nothing_was_made(env, reports, asked)


async def test_a_goal_achieved_at_its_status_door_makes_no_report(
    env: Env, reports: Path, asked: list[AnalyticsDomain]
) -> None:
    bus = env.services.event_bus
    achieved: list[GoalAchieved] = []
    bus.subscribe(GoalAchieved, achieved.append)
    try:
        posted = await env.client.post(
            f"/api/goals/{env.goal_uid}/status", data={"status": "completed"}, headers=HTMX
        )
        assert posted.status_code == 200, posted.text

        await _nothing_was_made(env, reports, asked)
    finally:
        bus.unsubscribe(GoalAchieved, achieved.append)
    # The door published the milestone the handler is subscribed to.
    assert [event.goal_uid for event in achieved] == [env.goal_uid]
