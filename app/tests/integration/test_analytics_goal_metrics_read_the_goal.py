"""
The Analytics page's goal numbers, from the real doors to the page
=================================================================

``GET /ui/analytics/view?analytics_domain=goals`` shows four numbers about the goals
whose target date falls in the picked period and that are not completed or cancelled:

    Active Goals    how many there are
    On Track        the ones still pursued that the pace rule does not call at risk
    At Risk         the ones still pursued that are behind the share of their time used,
                    or past their target date (``core/models/goal/pace.py``)
    Avg Progress    the mean of each one's own progress, as a percent

Three learners, each seeded at the real create door forty days before one Wednesday and
read on that Wednesday at noon:

    goals     one goal per state (``GOALS``): a goal runs from the seeding day to forty
              days after the Wednesday unless its row says otherwise, so half of its
              time is used
    undated   two active goals with no target date
    empty     nothing

The same figures leave through the monthly life review
(``GET /api/analytics/monthly-life-review``), which is read here for January.

The module makes the app default zone ``America/Vancouver`` whatever the run's
environment names. The app runs bootstrapped over its own graph
(``tests/integration/_activity_link_rig.py``).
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
from core.models.enums.entity_enums import EntityStatus
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from pathlib import Path

    import httpx

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

ZONE = ZoneInfo(DEFAULT_TIMEZONE)
DAY = timedelta(days=1)
WEDNESDAY = date(2027, 1, 6)
SEEDED = WEDNESDAY - 40 * DAY
LATER = WEDNESDAY + 40 * DAY
NOON = datetime.combine(WEDNESDAY, time(12), tzinfo=ZONE)

# One goal per state. ``start`` and ``target`` default to the seeding day and forty days
# after the Wednesday; ``progress`` is the percent written through the progress door;
# ``move`` a status the goal is then given.
GOALS: dict[str, dict[str, Any]] = {  # boundary: a seed's dates, percent and status word
    "ahead": {"progress": 60},
    "exact": {"progress": 50},
    "three_points_behind": {"progress": 47},
    "untouched": {},
    "nearly_done": {"progress": 99},
    # Forty days of sixty, with the percent a tally of two in three is written as.
    "two_thirds_by_tally": {"target": WEDNESDAY + 20 * DAY, "progress": 2 / 3 * 100},
    "due_today_half_done": {"target": WEDNESDAY, "progress": 50},
    "date_passed_half_done": {"target": WEDNESDAY - DAY, "progress": 50},
    "no_start_date_passed": {"start": None, "target": WEDNESDAY - DAY, "progress": 50},
    "no_target": {"target": None, "progress": 50},
    "paused": {"progress": 40, "move": EntityStatus.PAUSED.value},
    "archived": {"progress": 40, "move": EntityStatus.ARCHIVED.value},
    "achieved": {"target": WEDNESDAY - DAY, "progress": 80, "move": EntityStatus.COMPLETED.value},
    "cancelled": {"progress": 40, "move": EntityStatus.CANCELLED.value},
}
# What the page counts over a period that holds every seeded date: a target date in
# the period, and neither completed nor cancelled.
COUNTED = set(GOALS) - {"no_target", "achieved", "cancelled"}
AT_RISK = {
    "three_points_behind",
    "untouched",
    "due_today_half_done",
    "date_passed_half_done",
    "no_start_date_passed",
    "paused",
}
ON_TRACK = {"ahead", "exact", "nearly_done", "two_thirds_by_tally"}
# The archived goal is counted and averaged, and is neither.
SET_ASIDE = {"archived"}
# The goals whose target date is in January 2027, the Wednesday's month.
DUE_IN_JANUARY = {
    "two_thirds_by_tally",
    "due_today_half_done",
    "date_passed_half_done",
    "no_start_date_passed",
}
UNDATED: dict[str, dict[str, Any]] = {  # boundary: a seed's dates and percent
    "first": {"target": None, "progress": 30},
    "second": {"start": None, "target": None},
}

USERS = ["goals", "undated", "empty"]
MARKS = {name: f"zzzagm{name}" for name in USERS}
UIDS = {name: seed_user_uid(MARKS[name]) for name in USERS}

EVERY_DATE = f"period=custom&start_date={SEEDED - DAY}&end_date={LATER + DAY}"


def _mean_percent(names: set[str]) -> float:
    return round(sum(float(GOALS[name].get("progress", 0)) for name in names) / len(names), 1)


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


def _travel(instant: datetime) -> time_machine.travel:
    """The process clock at ``instant``, handed over as a number: the process stays on
    UTC, as the app's is."""
    return time_machine.travel(instant.timestamp(), tick=False)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(
    skuel_app: FastHTMLApp, in_the_default_zone: None, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    uids: dict[str, dict[str, str]] = {name: {} for name in USERS}
    seeds = (("goals", GOALS), ("undated", UNDATED))
    # The goal moved to completed below saves a report file: under the run's own directory.
    reports: Path = tmp_path_factory.mktemp("analytics_reports")
    async with AsyncExitStack() as stack:
        environment = stack.enter_context(pytest.MonkeyPatch.context())
        environment.setattr(services.analytics, "report_dir", reports)
        with _travel(datetime.combine(SEEDED, time(12), tzinfo=ZONE)):
            clients = {
                name: await stack.enter_async_context(
                    signed_in_client(skuel_app, UIDS[name], MARKS[name])
                )
                for name in USERS
            }
            for user, goals in seeds:
                for name, spec in goals.items():
                    start, target = spec.get("start", SEEDED), spec.get("target", LATER)
                    uids[user][name] = await create(
                        clients[user],
                        "goals",
                        f"{MARKS[user]} {name}",
                        start_date=start.isoformat() if start else None,
                        target_date=target.isoformat() if target else None,
                    )

        traveller = _travel(NOON)
        traveller.start()
        try:
            assert datetime.now() == NOON.astimezone(UTC).replace(tzinfo=None)
            for user, goals in seeds:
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
            # Each learner signed in forty days ago: sign in again on the day of the reads.
            for name, client in clients.items():
                assert (await client.get(f"/sign-in/{UIDS[name]}")).status_code == 200
            yield Env(services, clients, uids)
        finally:
            traveller.stop()


async def _page_numbers(env: Env, user: str, period: str) -> dict[str, str]:
    """The four stat cards of the goals view, label to value, as the page shows them."""
    page = await env.clients[user].get(f"/ui/analytics/view?analytics_domain=goals&{period}")
    assert page.status_code == 200, page.text[:300]
    cards = re.findall(
        r'uppercase tracking-wide">([^<]+)</span>\s*<div class="mt-1">\s*<span[^>]*>([^<]+)</span>',
        page.text,
    )
    assert [label for label, _ in cards] == ["Active Goals", "On Track", "At Risk", "Avg Progress"]
    return dict(cards)


# --------------------------------------------------------------------------------------
# The premise
# --------------------------------------------------------------------------------------


async def test_the_premise_each_goal_is_stored_as_the_module_says(env: Env) -> None:
    assert today_in(current_zone()) == WEDNESDAY
    goals = (await env.services.goals.get_user_goals(UIDS["goals"])).value
    names = {uid: name for name, uid in env.uids["goals"].items()}
    by_name = {names[goal.uid]: goal for goal in goals}

    assert set(by_name) == set(GOALS)
    for name, spec in GOALS.items():
        goal = by_name[name]
        assert goal.start_date == spec.get("start", SEEDED), name
        assert goal.target_date == spec.get("target", LATER), name
        assert goal.status.value == spec.get("move", EntityStatus.ACTIVE.value), name
        expected = 100.0 if name == "achieved" else float(spec.get("progress", 0))
        assert goal.progress_percentage == expected, name


async def test_the_premise_the_states_cover_every_counted_goal_once() -> None:
    assert AT_RISK | ON_TRACK | SET_ASIDE == COUNTED
    assert len(AT_RISK) + len(ON_TRACK) + len(SET_ASIDE) == len(COUNTED)


# --------------------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------------------


async def test_the_page_shows_each_goals_own_progress_and_pace_verdict(env: Env) -> None:
    numbers = await _page_numbers(env, "goals", EVERY_DATE)

    assert numbers == {
        "Active Goals": "11",
        "On Track": "4",
        "At Risk": "6",
        "Avg Progress": "50.2%",
    }
    # The archived goal is counted and is in neither group: the two sum to one less.
    assert (len(COUNTED), len(ON_TRACK), len(AT_RISK)) == (11, 4, 6)
    assert _mean_percent(COUNTED) == 50.2


async def test_the_page_for_this_month_counts_the_goals_due_in_it(env: Env) -> None:
    numbers = await _page_numbers(env, "goals", "period=month_current")

    assert numbers == {
        "Active Goals": "4",
        "On Track": "1",
        "At Risk": "3",
        "Avg Progress": "54.2%",
    }
    assert ON_TRACK.intersection(DUE_IN_JANUARY) == {"two_thirds_by_tally"}
    assert _mean_percent(DUE_IN_JANUARY) == 54.2


async def test_a_goal_with_no_target_date_is_in_no_period(env: Env) -> None:
    numbers = await _page_numbers(env, "undated", EVERY_DATE)

    assert numbers == {
        "Active Goals": "0",
        "On Track": "0",
        "At Risk": "0",
        "Avg Progress": "0.0%",
    }


async def test_a_learner_with_no_goals_reads_zeros(env: Env) -> None:
    numbers = await _page_numbers(env, "empty", EVERY_DATE)

    assert numbers == {
        "Active Goals": "0",
        "On Track": "0",
        "At Risk": "0",
        "Avg Progress": "0.0%",
    }


async def test_the_pages_markdown_carries_the_same_figures(env: Env) -> None:
    page = await env.clients["goals"].get(f"/ui/analytics/view?analytics_domain=goals&{EVERY_DATE}")

    assert page.status_code == 200, page.text[:300]
    for line in (
        "- **Total Active**: 11",
        "- **Total Completed**: 1",
        "- **On Track Count**: 4",
        "- **At Risk Count**: 6",
        "- **Avg Progress Percentage**: 50.2",
        "- **Completion Rate**: 8.3",
    ):
        assert line in page.text, line


# --------------------------------------------------------------------------------------
# The other door the figures leave through
# --------------------------------------------------------------------------------------


async def test_the_monthly_life_review_answers_the_same_figures(env: Env) -> None:
    answered = await env.clients["goals"].get(
        "/api/analytics/monthly-life-review?year=2027&month=1"
    )

    assert answered.status_code == 200, answered.text[:300]
    review = answered.json()
    assert review["goal_progress_analysis"] == {
        "on_track": 1,
        "at_risk": 3,
        "avg_progress": 54.2,
        "completion_rate": 20.0,
    }
    assert review["monthly_trends"]["completion_trends"]["goals"] == 54.2
    assert "Goal progress: 54.2%. On track: 1, At risk: 3." in review["summary"]
