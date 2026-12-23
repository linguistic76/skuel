"""
The Analytics page's goal numbers, from the real doors to the page
=================================================================

``GET /ui/analytics/view?analytics_domain=goals`` shows four numbers about the goals
in the picked period that are in play (``core/services/analytics/period.py`` says which
goals a period holds):

    Active Goals    the ones whose status is active
    On Track        the ones the pace rule does not call at risk
    At Risk         the ones behind the share of their time used, or past their target
                    date (``core/models/goal/pace.py``)
    Avg Progress    the mean of each one's own progress, as a percent

A paused goal is in the last three and is not under Active Goals.

Three learners, each seeded at the real create door forty days before one Wednesday and
read on that Wednesday at noon:

    goals     one goal per state (``GOALS``): a goal runs from the seeding day to forty
              days after the Wednesday unless its row says otherwise, so half of its
              time is used
    undated   an ongoing goal (a start date, no target date) and a goal with no dates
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
    # Begins thirty days after the Wednesday: in February, and in no period before it.
    "starts_in_february": {"start": WEDNESDAY + 30 * DAY},
}
# The goals in play over a period that holds every seeded date. The archived and the
# cancelled goal are in no period; the achieved one is the period's completion.
IN_PLAY = set(GOALS) - {"archived", "achieved", "cancelled"}
AT_RISK = {
    "three_points_behind",
    "untouched",
    "due_today_half_done",
    "date_passed_half_done",
    "no_start_date_passed",
    "paused",
}
ON_TRACK = {
    "ahead",
    "exact",
    "nearly_done",
    "two_thirds_by_tally",
    "no_target",
    "starts_in_february",
}
# In play and not under Active Goals.
NOT_ACTIVE = {"paused"}
# The goals in play in January 2027, the Wednesday's month: every one that has begun.
IN_PLAY_IN_JANUARY = IN_PLAY - {"starts_in_february"}
UNDATED: dict[str, dict[str, Any]] = {  # boundary: a seed's dates and percent
    "ongoing": {"target": None, "progress": 30},
    "no_dates": {"start": None, "target": None},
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
async def env(skuel_app: FastHTMLApp, in_the_default_zone: None) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    uids: dict[str, dict[str, str]] = {name: {} for name in USERS}
    seeds = (("goals", GOALS), ("undated", UNDATED))
    async with AsyncExitStack() as stack:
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


async def test_the_premise_the_states_cover_every_goal_in_play_once() -> None:
    assert AT_RISK | ON_TRACK == IN_PLAY
    assert len(AT_RISK) + len(ON_TRACK) == len(IN_PLAY)


# --------------------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------------------


async def test_the_page_shows_each_goals_own_progress_and_pace_verdict(env: Env) -> None:
    numbers = await _page_numbers(env, "goals", EVERY_DATE)

    assert numbers == {
        "Active Goals": "11",
        "On Track": "6",
        "At Risk": "6",
        "Avg Progress": "46.9%",
    }
    # Twelve goals in play, the paused one paced and averaged and not under Active Goals.
    assert (len(IN_PLAY), len(IN_PLAY - NOT_ACTIVE)) == (12, 11)
    assert (len(ON_TRACK), len(AT_RISK)) == (6, 6)
    assert _mean_percent(IN_PLAY) == 46.9


async def test_the_page_for_this_month_counts_the_goals_that_have_begun(env: Env) -> None:
    """A goal is in January whatever its target date, once it has begun and while it is
    in play: the goal whose date passed on Tuesday and the one due in February alike. The
    goal that begins in February is not."""
    numbers = await _page_numbers(env, "goals", "period=month_current")

    assert numbers == {
        "Active Goals": "10",
        "On Track": "5",
        "At Risk": "6",
        "Avg Progress": "51.2%",
    }
    assert len(IN_PLAY_IN_JANUARY - NOT_ACTIVE) == 10
    assert len(ON_TRACK & IN_PLAY_IN_JANUARY) == 5
    assert _mean_percent(IN_PLAY_IN_JANUARY) == 51.2


async def test_an_ongoing_goal_is_in_the_period_and_a_goal_with_no_dates_is_in_none(
    env: Env,
) -> None:
    """The learner's two goals: one started forty days ago with no target date, which is
    never behind its pace, and one with neither date."""
    for period in (EVERY_DATE, "period=month_current", "period=week_current"):
        assert await _page_numbers(env, "undated", period) == {
            "Active Goals": "1",
            "On Track": "1",
            "At Risk": "0",
            "Avg Progress": "30.0%",
        }, period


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
    # One goal achieved of the thirteen in the period: the twelve in play and it.
    for line in (
        "- **Total Active**: 11",
        "- **Total Completed**: 1",
        "- **On Track Count**: 6",
        "- **At Risk Count**: 6",
        "- **Avg Progress Percentage**: 46.9",
        "- **Completion Rate**: 7.7",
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
    # January: the eleven goals in play that have begun, and the one achieved on the 6th.
    assert review["goal_progress_analysis"] == {
        "on_track": 5,
        "at_risk": 6,
        "avg_progress": 51.2,
        "completion_rate": 8.3,
    }
    assert review["monthly_trends"]["completion_trends"]["goals"] == 51.2
    assert "Goal progress: 51.2%. On track: 5, At risk: 6." in review["summary"]
