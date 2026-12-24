"""
In the period, from the real doors to the Analytics page
=========================================================

``GET /ui/analytics/view`` shows, for a week or a month, the things whose life
overlaps it (``core/services/analytics/period.py`` states the rule). Three learners:

    life      one thing per case, each made at its type's create door on the day its
              row names and moved through the status, decide and outcome doors on the
              day its row names
    pending   one choice, never decided
    many      101 of each type (1,001 principles), every one in the week
    reviewer  eight choices made before both weeks, reviewed at the review door at
              the minute each row of ``REVIEWED`` names
    after     one choice, decided last week and reviewed this week

Every read is made on Wednesday 6 January 2027 at noon in ``America/Vancouver``, with
the clock held there: "This week" is Monday 4 to Sunday 10 January and "Last week" is
Monday 28 December to Sunday 3 January, whatever hour the run starts at.

The module makes the app default zone ``America/Vancouver`` whatever the run's
environment names. The app runs bootstrapped over its own graph
(``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import json
import re
from contextlib import AsyncExitStack
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
import time_machine

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.services.analytics_service import NO_FIGURE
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
WEDNESDAY = date(2027, 1, 6)  # the day of the reads
TUESDAY = WEDNESDAY - DAY  # a day this week, already past
THURSDAY = WEDNESDAY + DAY  # a day this week, still ahead
LAST_WEEK = date(2026, 12, 30)  # the Wednesday of last week
EARLIER = WEDNESDAY - 40 * DAY  # before both weeks
LATER = WEDNESDAY + 40 * DAY  # after both weeks

THIS_WEEK = "period=week_current"
THE_WEEK_BEFORE = "period=week_last"

DOMAINS = ("tasks", "habits", "goals", "events", "choices", "principles")
EVERYTHING = {
    "tasks": "get_user_tasks",
    "habits": "get_user_habits",
    "goals": "get_user_goals",
    "events": "get_user_events",
    "choices": "get_user_choices",
    "principles": "get_user_principles",
}

USERS = ["life", "pending", "many", "reviewer", "after"]
MARKS = {name: f"zzzaitp{name}" for name in USERS}
UIDS = {name: seed_user_uid(MARKS[name]) for name in USERS}


def _iso(day: date) -> str:
    return day.isoformat()


def _at(day: date) -> str:
    return f"{day.isoformat()}T17:00:00"


# One row per thing: (segment, name, the day it is made, the create door's fields, the
# acts that follow). An act is one of
#   ("status", day, word)        the status door, on that day
#   ("pause_goal", day)          the goals facade's pause (the status door takes no "paused")
#   ("decide", day, rationale)   two options added, the first one picked
#   ("outcome", day, score)      the outcome door
#   ("stored", property, value)  a property no door of the app writes, set in the graph
Seed = tuple[str, str, date, dict[str, Any], list[tuple[Any, ...]]]  # boundary: JSON bodies
LIFE: list[Seed] = [
    # ---- goals: start_date, target_date, achieved_date
    ("goals", "ongoing", EARLIER, {"start_date": _iso(EARLIER), "target_date": None}, []),
    ("goals", "starts_later", EARLIER, {"start_date": _iso(LATER), "target_date": None}, []),
    ("goals", "undated", EARLIER, {"start_date": None, "target_date": None}, []),
    ("goals", "target_only", EARLIER, {"start_date": None, "target_date": _iso(THURSDAY)}, []),
    (
        "goals",
        "past_its_target",
        EARLIER,
        {"start_date": _iso(EARLIER), "target_date": _iso(LAST_WEEK)},
        [],
    ),
    (
        "goals",
        "achieved_this_week_target_later",
        EARLIER,
        {"start_date": _iso(EARLIER), "target_date": _iso(LATER)},
        [("status", TUESDAY, "completed")],
    ),
    (
        "goals",
        "achieved_last_week_target_this_week",
        EARLIER,
        {"start_date": _iso(EARLIER), "target_date": _iso(THURSDAY)},
        [("status", LAST_WEEK, "completed")],
    ),
    (
        "goals",
        "paused",
        EARLIER,
        {"start_date": _iso(EARLIER), "target_date": None},
        [("pause_goal", TUESDAY)],
    ),
    (
        "goals",
        "archived",
        EARLIER,
        {"start_date": _iso(EARLIER), "target_date": _iso(THURSDAY)},
        [("status", TUESDAY, "archived")],
    ),
    (
        "goals",
        "cancelled",
        EARLIER,
        {"start_date": _iso(EARLIER), "target_date": _iso(THURSDAY)},
        [("status", TUESDAY, "cancelled")],
    ),
    (
        "goals",
        "failed",
        EARLIER,
        {"start_date": _iso(EARLIER), "target_date": _iso(THURSDAY)},
        [("stored", "status", "failed")],
    ),
    # ---- tasks: scheduled_date, due_date, completion_date
    ("tasks", "due_this_week", EARLIER, {"due_date": _iso(THURSDAY)}, []),
    ("tasks", "due_earlier_still_open", EARLIER, {"due_date": _iso(LAST_WEEK)}, []),
    ("tasks", "due_later", EARLIER, {"due_date": _iso(LATER)}, []),
    ("tasks", "scheduled_earlier_no_due", EARLIER, {"scheduled_date": _iso(EARLIER + DAY)}, []),
    (
        "tasks",
        "due_earlier_completed_this_week",
        EARLIER,
        {"due_date": _iso(LAST_WEEK)},
        [("status", TUESDAY, "completed")],
    ),
    (
        "tasks",
        "due_this_week_completed_last_week",
        EARLIER,
        {"due_date": _iso(THURSDAY)},
        [("status", LAST_WEEK, "completed")],
    ),
    (
        "tasks",
        "cancelled",
        EARLIER,
        {"due_date": _iso(THURSDAY)},
        [("status", TUESDAY, "cancelled")],
    ),
    ("tasks", "failed", EARLIER, {"due_date": _iso(THURSDAY)}, [("stored", "status", "failed")]),
    (
        "tasks",
        "in_progress",
        EARLIER,
        {"due_date": _iso(THURSDAY)},
        [("status", TUESDAY, "active")],
    ),
    # ---- habits: the day made, or a started_at only a file sets
    ("habits", "made_earlier", EARLIER, {}, []),
    ("habits", "made_this_week", TUESDAY, {}, []),
    ("habits", "paused", EARLIER, {}, [("status", TUESDAY, "paused")]),
    ("habits", "archived", EARLIER, {}, [("status", TUESDAY, "archived")]),
    (
        "habits",
        "made_this_week_started_earlier",
        TUESDAY,
        {},
        [("stored", "started_at", f"{_iso(EARLIER)}T09:00:00")],
    ),
    # ---- events: event_date; no duration is stored for a start and an end
    (
        "events",
        "this_week",
        EARLIER,
        {"event_date": _iso(THURSDAY), "start_time": "09:00", "end_time": "10:30"},
        [],
    ),
    (
        "events",
        "last_week",
        EARLIER,
        {"event_date": _iso(LAST_WEEK), "start_time": "09:00", "end_time": "10:00"},
        [],
    ),
    (
        "events",
        "later",
        EARLIER,
        {"event_date": _iso(LATER), "start_time": "09:00", "end_time": "10:00"},
        [],
    ),
    (
        "events",
        "this_week_completed",
        EARLIER,
        {"event_date": _iso(TUESDAY), "start_time": "09:00", "end_time": "10:00"},
        [("status", TUESDAY, "completed")],
    ),
    (
        "events",
        "this_week_cancelled",
        EARLIER,
        {"event_date": _iso(THURSDAY), "start_time": "09:00", "end_time": "10:00"},
        [("status", TUESDAY, "cancelled")],
    ),
    # ---- choices: the day made, decided_at
    ("choices", "made_earlier", EARLIER, {}, []),
    (
        "choices",
        "deadline_this_week_made_earlier",
        EARLIER,
        {"decision_deadline": _at(THURSDAY)},
        [],
    ),
    (
        "choices",
        "decided_this_week_in_full",
        EARLIER,
        {},
        [("decide", TUESDAY, "because it fits"), ("outcome", TUESDAY, 5)],
    ),
    ("choices", "decided_this_week_bare", EARLIER, {}, [("decide", TUESDAY, None)]),
    ("choices", "decided_last_week", EARLIER, {}, [("decide", LAST_WEEK, None)]),
    ("choices", "archived", EARLIER, {}, [("status", TUESDAY, "archived")]),
    # ---- principles: the day made, or an adopted_date only a file sets
    ("principles", "made_earlier", EARLIER, {}, []),
    ("principles", "made_this_week", TUESDAY, {}, []),
    ("principles", "paused", EARLIER, {}, [("status", TUESDAY, "paused")]),
    ("principles", "archived", EARLIER, {}, [("status", TUESDAY, "archived")]),
    ("principles", "adopted_later", EARLIER, {}, [("stored", "adopted_date", _iso(LATER))]),
]

SUNDAY_BEFORE = date(2027, 1, 3)  # the last day of last week
MONDAY = date(2027, 1, 4)  # the first day of this week
LAST_MONDAY = date(2026, 12, 28)  # the first day of last week
SUNDAY_BEFORE_THAT = date(2026, 12, 27)  # the day before last week


def _minute(day: date, hour: int, minute: int) -> datetime:
    """A minute of ``day`` on the zone's clock."""
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE)


# The reviewer's choices: each made before both weeks and never decided, so each is in
# both weeks but the archived one, which is in neither. Beside each, the minutes it is
# reviewed at, and the weeks it then counts as reviewed in.
#
#   name                  reviewed at                           this week   last week
REVIEWED: dict[str, list[datetime]] = {
    "twice": [_minute(TUESDAY, 9, 0), _minute(TUESDAY, 15, 0)],  # once        -
    "before_both": [_minute(EARLIER + DAY, 12, 0)],  #               -           -
    "sunday_2330": [_minute(SUNDAY_BEFORE, 23, 30)],  #              -           once
    "monday_0030": [_minute(MONDAY, 0, 30)],  #                      once        -
    "last_monday_0030": [_minute(LAST_MONDAY, 0, 30)],  #            -           once
    "sunday_before_2330": [_minute(SUNDAY_BEFORE_THAT, 23, 30)],  #  -           -
    "never": [],  #                                                  -           -
    "archived": [_minute(TUESDAY, 12, 0)],  #                        once        -
}
REVIEWED_THIS_WEEK = 3  # twice, monday_0030, archived
REVIEWED_LAST_WEEK = 2  # sunday_2330, last_monday_0030
REVIEWER_TOTAL = 7  # all but the archived one, in either week

# The status each moved thing must hold when the reads start.
MOVED: dict[tuple[str, str], str] = {
    (segment, name): (act[2] if act[0] != "pause_goal" else "paused")
    for segment, name, _made, _fields, acts in LIFE
    for act in acts
    if act[0] in ("status", "pause_goal") or act[:2] == ("stored", "status")
}

# What the "many" learner holds one of, at the door, before the copies.
ONE_IN_THE_WEEK: dict[str, dict[str, Any]] = {  # boundary: JSON bodies
    "tasks": {"due_date": _iso(THURSDAY)},
    "habits": {},
    "goals": {"start_date": _iso(TUESDAY), "target_date": _iso(THURSDAY)},
    "events": {"event_date": _iso(THURSDAY), "start_time": "09:00", "end_time": "10:00"},
    "choices": {},
    "principles": {},
}
COPIES = dict.fromkeys(DOMAINS, 100) | {"principles": 1000}


@pytest.fixture(scope="module")
def in_the_default_zone() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as environment:
        environment.delenv(TIMEZONE_ENV_VAR, raising=False)
        assert current_zone() == ZONE
        yield


def _travel(day: date) -> time_machine.travel:
    """The process clock at noon on ``day`` in the zone, handed over as a number: the
    process stays on UTC, as the app's is."""
    return time_machine.travel(datetime.combine(day, time(12), tzinfo=ZONE).timestamp(), tick=False)


def _travel_to(moment: datetime) -> time_machine.travel:
    """The process clock at ``moment``, handed over as a number like ``_travel``'s."""
    return time_machine.travel(moment.timestamp(), tick=False)


async def _review(client: httpx.AsyncClient, user: str, uid: str, moment: datetime) -> None:
    """One review added at the review door with the clock at ``moment``."""
    with _travel_to(moment):
        assert (await client.get(f"/sign-in/{UIDS[user]}")).status_code == 200
        added = await client.post(f"/api/choices/{uid}/reviews", json={"note": "looked at it"})
        assert added.status_code == 200, added.text[:300]


class Env:
    def __init__(
        self,
        services: Any,  # boundary: the composed Services container
        clients: dict[str, httpx.AsyncClient],
        uids: dict[tuple[str, str], str],
    ) -> None:
        self.services = services
        self.clients = clients
        self.uids = uids


async def _stored(services: Any, uid: str, name: str) -> Any:  # boundary: Services; a raw value
    async with services.neo4j_driver.session() as session:
        rows = await (
            await session.run(f"MATCH (n {{uid: $uid}}) RETURN n.{name} AS value", uid=uid)
        ).data()
    return rows[0]["value"]


async def _act(
    services: Any,  # boundary: the composed Services container
    client: httpx.AsyncClient,
    segment: str,
    uid: str,
    act: tuple[Any, ...],  # boundary: one row of ``LIFE``'s acts
) -> None:
    kind = act[0]
    if kind == "stored":
        cast = {"adopted_date": "date($value)", "started_at": "datetime($value)"}
        async with services.neo4j_driver.session() as session:
            await session.run(
                f"MATCH (n {{uid: $uid}}) SET n.{act[1]} = {cast.get(act[1], '$value')}",
                uid=uid,
                value=act[2],
            )
        return
    with _travel(act[1]):
        assert (await client.get(f"/sign-in/{UIDS['life']}")).status_code == 200
        if kind == "status":
            moved = await client.post(f"/api/{segment}/{uid}/status", data={"status": act[2]})
            assert moved.status_code == 200, moved.text[:300]
        elif kind == "pause_goal":
            paused = await services.goals.pause_goal(uid)
            assert paused.is_ok, paused
        elif kind == "decide":
            for title in ("one", "two"):
                added = await client.post(f"/api/choices/{uid}/options", json={"title": title})
                assert added.status_code in (200, 201), added.text[:300]
            options = (await services.choices.get_choice(uid)).value.options
            body = {"selected_option_uid": options[0].uid}
            if act[2]:
                body["decision_rationale"] = act[2]
            decided = await client.post(f"/api/choices/{uid}/decide", json=body)
            assert decided.status_code == 200, decided.text[:300]
        elif kind == "outcome":
            sent = await client.post(
                f"/api/choices/{uid}/outcome",
                json={"satisfaction_score": act[2], "actual_outcome": "it went well"},
            )
            assert sent.status_code == 200, sent.text[:300]
        else:
            raise AssertionError(act)


async def _copy(services: Any, user_uid: str, uid: str, copies: int) -> None:  # boundary: Services
    """``copies`` more of the node ``uid``, each owned by the user under a uid of its own."""
    async with services.neo4j_driver.session() as session:
        rows = await (
            await session.run("MATCH (n {uid: $uid}) RETURN labels(n) AS labels", uid=uid)
        ).data()
        await session.run(
            f"""
            MATCH (u:User {{uid: $user}}), (n {{uid: $uid}})
            UNWIND range(1, $copies) AS i
            CREATE (m:{":".join(rows[0]["labels"])})
            SET m = n {{
                .*,
                uid: $prefix + '_c0de' + right('000000000000' + toString(i), 12),
                title: n.title + ' copy ' + toString(i)
            }}
            CREATE (u)-[:OWNS]->(m)
            """,
            user=user_uid,
            uid=uid,
            copies=copies,
            prefix=uid.split("_", 1)[0],
        )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp, in_the_default_zone: None) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    uids: dict[tuple[str, str], str] = {}
    async with AsyncExitStack() as stack:
        with _travel(EARLIER):
            clients = {
                name: await stack.enter_async_context(
                    signed_in_client(skuel_app, UIDS[name], MARKS[name])
                )
                for name in USERS
            }
            await create(clients["pending"], "choices", f"{MARKS['pending']} never decided")
            for name in REVIEWED:
                uids["reviewer", name] = await create(
                    clients["reviewer"], "choices", f"{MARKS['reviewer']} {name}"
                )
            set_aside = await clients["reviewer"].post(
                f"/api/choices/{uids['reviewer', 'archived']}/status", data={"status": "archived"}
            )
            assert set_aside.status_code == 200, set_aside.text[:300]
            uids["after", "decided_last_week"] = await create(
                clients["after"],
                "choices",
                f"{MARKS['after']} decided last week",
                options=[{"title": "one"}, {"title": "two"}],
            )
        with _travel(LAST_WEEK):
            decided_uid = uids["after", "decided_last_week"]
            assert (await clients["after"].get(f"/sign-in/{UIDS['after']}")).status_code == 200
            options = (await services.choices.get_choice(decided_uid)).value.options
            decided = await clients["after"].post(
                f"/api/choices/{decided_uid}/decide", json={"selected_option_uid": options[0].uid}
            )
            assert decided.status_code == 200, decided.text[:300]
        await _review(clients["after"], "after", decided_uid, _minute(TUESDAY, 12, 0))
        for moment, name in sorted(
            (moment, name) for name, moments in REVIEWED.items() for moment in moments
        ):
            await _review(clients["reviewer"], "reviewer", uids["reviewer", name], moment)
        for made in sorted({seed[2] for seed in LIFE}):
            with _travel(made):
                assert (await clients["life"].get(f"/sign-in/{UIDS['life']}")).status_code == 200
                for segment, name, day, fields, _acts in LIFE:
                    if day == made:
                        uids[segment, name] = await create(
                            clients["life"], segment, f"{MARKS['life']} {name}", **fields
                        )
        # Each act on its own day, earliest first.
        acts = [
            (EARLIER if act[0] == "stored" else act[1], position, segment, name, act)
            for position, (segment, name, _made, _fields, later) in enumerate(LIFE)
            for act in later
        ]
        for _day, _position, segment, name, act in sorted(acts, key=lambda row: row[:2]):
            await _act(services, clients["life"], segment, uids[segment, name], act)

        with _travel(TUESDAY):
            assert (await clients["many"].get(f"/sign-in/{UIDS['many']}")).status_code == 200
            for segment in DOMAINS:
                one = await create(
                    clients["many"],
                    segment,
                    f"{MARKS['many']} {segment}",
                    **ONE_IN_THE_WEEK[segment],
                )
                await _copy(services, UIDS["many"], one, COPIES[segment])

        traveller = _travel(WEDNESDAY)
        traveller.start()
        try:
            # Each learner signed in on an earlier day: sign in again on the day of the reads.
            for name, client in clients.items():
                assert (await client.get(f"/sign-in/{UIDS[name]}")).status_code == 200
            yield Env(services, clients, uids)
        finally:
            traveller.stop()


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


async def _view(env: Env, user: str, segment: str, period: str) -> str:
    page = await env.clients[user].get(f"/ui/analytics/view?analytics_domain={segment}&{period}")
    assert page.status_code == 200, page.text[:300]
    return page.text


async def _tiles(env: Env, user: str, segment: str, period: str) -> dict[str, str]:
    """The view's stat cards, label to value, as the page shows them."""
    cards = re.findall(
        r'uppercase tracking-wide">([^<]+)</span>\s*<div class="mt-1">\s*<span[^>]*>([^<]+)</span>',
        await _view(env, user, segment, period),
    )
    assert cards, segment
    return dict(cards)


async def _report_lines(env: Env, user: str, segment: str, period: str) -> dict[str, str]:
    """The figures of the view's markdown report, ``- **Label**: value`` by label."""
    return dict(
        re.findall(r"- \*\*([^*]+)\*\*: ([^\s<]+)", await _view(env, user, segment, period))
    )


# --------------------------------------------------------------------------------------
# The premise
# --------------------------------------------------------------------------------------


async def test_the_premise_the_clock_and_each_thing_s_status(env: Env) -> None:
    assert today_in(current_zone()) == WEDNESDAY
    assert len(env.uids) == len(LIFE) + len(REVIEWED) + 1
    for (segment, name), word in MOVED.items():
        assert await _stored(env.services, env.uids[segment, name], "status") == word, (
            segment,
            name,
        )


async def test_the_premise_the_dates_each_door_stored(env: Env) -> None:
    services, uids = env.services, env.uids
    # completing stamps the day in the learner's zone
    assert str(
        await _stored(services, uids["tasks", "due_earlier_completed_this_week"], "completion_date")
    ) == _iso(TUESDAY)
    assert str(
        await _stored(services, uids["goals", "achieved_this_week_target_later"], "achieved_date")
    ) == _iso(TUESDAY)
    assert str(
        await _stored(
            services, uids["goals", "achieved_last_week_target_this_week"], "achieved_date"
        )
    ) == _iso(LAST_WEEK)
    # no door set these: the things have no dates of their own
    assert await _stored(services, uids["goals", "undated"], "start_date") is None
    assert await _stored(services, uids["goals", "undated"], "target_date") is None
    assert await _stored(services, uids["tasks", "scheduled_earlier_no_due"], "due_date") is None
    assert await _stored(services, uids["habits", "made_earlier"], "started_at") is None
    assert await _stored(services, uids["principles", "made_earlier"], "adopted_date") is None
    assert await _stored(services, uids["choices", "made_earlier"], "decision_deadline") is None
    assert await _stored(services, uids["events", "this_week"], "duration_minutes") is None


# --------------------------------------------------------------------------------------
# Goals
# --------------------------------------------------------------------------------------


async def test_goals_this_week(env: Env) -> None:
    """In play in the week: ongoing, target_only, past_its_target (carried forward) and
    paused. The paused one is paced and is not under Active Goals. The goal achieved on
    Tuesday is the week's one completion, its target date forty days on; the one achieved
    last week is not here, its target date on Thursday. Undated, starting later,
    archived, cancelled and failed are in no figure."""
    assert await _tiles(env, "life", "goals", THIS_WEEK) == {
        "Active Goals": "3",
        "On Track": "3",
        "At Risk": "1",
        "Avg Progress": "0.0%",
    }
    report = await _report_lines(env, "life", "goals", THIS_WEEK)
    assert report["Total Completed"] == "1"
    assert report["Completion Rate"] == "20.0"  # one of the five goals in the week


async def test_goals_last_week(env: Env) -> None:
    """The goal with only a target date begins on Thursday: not yet. The goal achieved
    on Tuesday was in play all last week and is not a completion of it; the one achieved
    on 30 December is."""
    assert await _tiles(env, "life", "goals", THE_WEEK_BEFORE) == {
        "Active Goals": "2",
        "On Track": "2",
        "At Risk": "1",
        "Avg Progress": "0.0%",
    }
    report = await _report_lines(env, "life", "goals", THE_WEEK_BEFORE)
    assert report["Total Completed"] == "1"
    assert report["Completion Rate"] == "20.0"


# --------------------------------------------------------------------------------------
# Tasks
# --------------------------------------------------------------------------------------


async def test_tasks_this_week(env: Env) -> None:
    """Counted: due_this_week, due_earlier_still_open (carried forward, and overdue),
    scheduled_earlier_no_due (ongoing), due_earlier_completed_this_week and in_progress.
    Not counted: due later, completed last week, cancelled, failed."""
    page = await _view(env, "life", "tasks", THIS_WEEK)
    tiles = await _tiles(env, "life", "tasks", THIS_WEEK)

    assert tiles == {
        "Total Tasks": "5",
        "Completed": "1",
        "In Progress": "1",
        "Pending": "3",
        "Completion Rate": "20.0%",
    }
    assert "1 Overdue Tasks" in page


async def test_tasks_last_week(env: Env) -> None:
    """Counted: due_earlier_still_open (due 30 December), scheduled_earlier_no_due, the
    task completed on Tuesday (due 30 December, open all that week) and the one completed
    on 30 December, which is the week's completion though it was due this Thursday."""
    tiles = await _tiles(env, "life", "tasks", THE_WEEK_BEFORE)

    assert tiles["Total Tasks"] == "4"
    assert tiles["Completed"] == "1"
    assert tiles["Completion Rate"] == "25.0%"


# --------------------------------------------------------------------------------------
# Habits, principles and choices: no dates of their own
# --------------------------------------------------------------------------------------


async def test_habits_are_in_from_the_day_they_began(env: Env) -> None:
    this_week = await _view(env, "life", "habits", THIS_WEEK)
    last_week = await _view(env, "life", "habits", THE_WEEK_BEFORE)
    mark = MARKS["life"]

    # made_earlier, made_this_week, made_this_week_started_earlier; paused is not active
    assert (await _tiles(env, "life", "habits", THIS_WEEK))["Active Habits"] == "3"
    # made_earlier and the habit a file dates forty days back
    assert (await _tiles(env, "life", "habits", THE_WEEK_BEFORE))["Active Habits"] == "2"
    # a paused habit keeps its streak line; an archived one has none
    assert f"{mark} paused" in this_week
    assert f"{mark} archived" not in this_week
    assert f"{mark} made_this_week_started_earlier" in last_week
    assert f"{mark} made_this_week<" in this_week
    assert f"{mark} made_this_week<" not in last_week
    # started this week: the one made on Tuesday with no earlier start of its own
    assert (await _report_lines(env, "life", "habits", THIS_WEEK))["Started Count"] == "1"
    assert (await _report_lines(env, "life", "habits", THE_WEEK_BEFORE))["Started Count"] == "0"


async def test_principles_are_in_from_the_day_they_were_made(env: Env) -> None:
    this_week = _text(await _view(env, "life", "principles", THIS_WEEK))
    last_week = _text(await _view(env, "life", "principles", THE_WEEK_BEFORE))

    # made_earlier, made_this_week, paused; not archived, not the one adopted later
    assert "Total Principles 3" in this_week
    # a paused principle is in play, so Active equals Total
    assert "Active Principles 3" in this_week
    assert "Total Principles 2" in last_week
    assert "Active Principles 2" in last_week
    # the one made on Tuesday
    assert "Adopted Count 1" in this_week
    assert "Adopted Count 0" in last_week


async def test_choices_are_in_from_the_day_they_were_made(env: Env) -> None:
    """This week: made_earlier, the one with a deadline, and the two decided on Tuesday.
    The choice decided last week is not here; the archived one is in no period."""
    assert await _tiles(env, "life", "choices", THIS_WEEK) == {
        "Total Choices": "4",
        "Reviewed": "0",
    }
    # last week the two decided on Tuesday were still open, and one more was decided
    assert await _tiles(env, "life", "choices", THE_WEEK_BEFORE) == {
        "Total Choices": "5",
        "Reviewed": "0",
    }


async def test_decision_quality_is_over_the_choices_decided_in_the_period(env: Env) -> None:
    """Tuesday's two decisions score 1.0 (rationale, outcome, satisfaction 5) and 0.3
    (a bare decision); last week's one bare decision scores 0.3."""
    this_week = await _report_lines(env, "life", "choices", THIS_WEEK)
    last_week = await _report_lines(env, "life", "choices", THE_WEEK_BEFORE)

    assert this_week["Decision Quality Avg"] == "0.65"
    assert this_week["Decided Count"] == "2"
    assert last_week["Decision Quality Avg"] == "0.3"
    assert last_week["Decided Count"] == "1"


async def test_with_no_decided_choice_the_figure_shows_no_number(env: Env) -> None:
    report = await _report_lines(env, "pending", "choices", THIS_WEEK)

    assert await _tiles(env, "pending", "choices", THIS_WEEK) == {
        "Total Choices": "1",
        "Reviewed": "0",
    }
    assert report["Decision Quality Avg"] == NO_FIGURE
    assert report["Decided Count"] == "0"


async def test_the_premise_each_review_is_stored_at_its_minute(env: Env) -> None:
    """The door stamps the process clock: each stored instant is the minute its row
    names, and the two Sunday-night ones are already Monday on the UTC calendar."""
    for name, moments in REVIEWED.items():
        stored = await _stored(env.services, env.uids["reviewer", name], "reviews")
        rows = [] if stored == [] else json.loads(stored)
        assert [datetime.fromisoformat(row["reviewed_at"]).replace(tzinfo=UTC) for row in rows] == [
            moment.astimezone(UTC) for moment in moments
        ], name
    assert _minute(SUNDAY_BEFORE, 23, 30).astimezone(UTC).date() == MONDAY
    assert _minute(SUNDAY_BEFORE_THAT, 23, 30).astimezone(UTC).date() == LAST_MONDAY
    assert await _stored(env.services, env.uids["reviewer", "archived"], "status") == "archived"


async def test_reviewed_counts_the_choices_holding_a_review_dated_in_the_period(env: Env) -> None:
    """Derived by hand in ``REVIEWED``'s table. This week: the choice reviewed twice
    on Tuesday (once), the one reviewed at 00:30 on Monday, and the archived one. Last
    week: the one reviewed at 23:30 on its Sunday and the one at 00:30 on its Monday.
    A day is a day on the learner's clock: 23:30 on Sunday is Sunday."""
    assert await _tiles(env, "reviewer", "choices", THIS_WEEK) == {
        "Total Choices": str(REVIEWER_TOTAL),
        "Reviewed": str(REVIEWED_THIS_WEEK),
    }
    assert await _tiles(env, "reviewer", "choices", THE_WEEK_BEFORE) == {
        "Total Choices": str(REVIEWER_TOTAL),
        "Reviewed": str(REVIEWED_LAST_WEEK),
    }


async def test_reviewed_can_be_more_than_total_choices(env: Env) -> None:
    """The one choice was decided last week, so it is in last week and not in this
    one; its review is dated this Tuesday."""
    assert await _tiles(env, "after", "choices", THIS_WEEK) == {
        "Total Choices": "0",
        "Reviewed": "1",
    }
    assert await _tiles(env, "after", "choices", THE_WEEK_BEFORE) == {
        "Total Choices": "1",
        "Reviewed": "0",
    }


@pytest.mark.parametrize(
    ("user", "period", "reviewed"),
    [
        ("reviewer", THIS_WEEK, REVIEWED_THIS_WEEK),
        ("reviewer", THE_WEEK_BEFORE, REVIEWED_LAST_WEEK),
        ("after", THIS_WEEK, 1),
        ("life", THIS_WEEK, 0),
    ],
)
async def test_the_report_and_its_download_show_the_tile_s_figure(
    env: Env, user: str, period: str, reviewed: int
) -> None:
    tiles = await _tiles(env, user, "choices", period)
    report = await _report_lines(env, user, "choices", period)
    download = await env.clients[user].get(
        f"/ui/analytics/download?analytics_domain=choices&{period}"
    )

    assert download.status_code == 200, download.text[:300]
    assert tiles["Reviewed"] == str(reviewed)
    assert report["Reviewed Count"] == str(reviewed)
    assert f"- **Reviewed Count**: {reviewed}\n" in download.text


# --------------------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------------------


async def test_events_are_the_ones_dated_in_the_period(env: Env) -> None:
    """Three events this week, whatever their status. Hours: 09:00 to 10:30 and two of
    09:00 to 10:00, none with a stored duration."""
    assert await _tiles(env, "life", "events", THIS_WEEK) == {
        "Total Events": "3",
        "Upcoming": "1",
        "Completed": "1",
        "Hours Scheduled": "3.5",
    }
    assert await _tiles(env, "life", "events", THE_WEEK_BEFORE) == {
        "Total Events": "1",
        "Upcoming": "0",
        "Completed": "0",
        "Hours Scheduled": "1.0",
    }


# --------------------------------------------------------------------------------------
# More than a page of them
# --------------------------------------------------------------------------------------


async def test_the_premise_the_many_learner_owns_more_than_a_page(env: Env) -> None:
    for segment in DOMAINS:
        everything = await getattr(getattr(env.services, segment), EVERYTHING[segment])(
            UIDS["many"]
        )
        assert len(everything.value) == COPIES[segment] + 1, segment


@pytest.mark.parametrize(
    ("segment", "label", "count"),
    [
        ("tasks", "Total Tasks", 101),
        ("habits", "Active Habits", 101),
        ("goals", "Active Goals", 101),
        ("events", "Total Events", 101),
        ("choices", "Total Choices", 101),
    ],
)
async def test_the_hundred_and_first_is_counted(
    env: Env, segment: str, label: str, count: int
) -> None:
    assert (await _tiles(env, "many", segment, THIS_WEEK))[label] == str(count)


async def test_the_thousand_and_first_principle_is_counted(env: Env) -> None:
    assert "Total Principles 1001" in _text(await _view(env, "many", "principles", THIS_WEEK))


# --------------------------------------------------------------------------------------
# The other door the figures leave through
# --------------------------------------------------------------------------------------


async def test_the_weekly_life_summary_answers_the_same_figures(env: Env) -> None:
    answered = await env.clients["life"].get("/api/analytics/weekly-life-summary")

    assert answered.status_code == 200, answered.text[:300]
    layer = answered.json()["layer_1_activities"]
    assert layer["tasks"]["total_count"] == 5
    assert layer["tasks"]["completed_count"] == 1
    assert layer["habits"]["total_active"] == 3
    assert layer["goals"]["total_active"] == 3
    assert layer["goals"]["total_completed"] == 1
    assert layer["events"]["total_hours_scheduled"] == 3.5
    assert layer["choices"]["total_choices"] == 4
    assert layer["choices"]["decision_quality_avg"] == 0.65
    assert layer["choices"]["reviewed_count"] == 0
    assert layer["principles"]["total_principles"] == 3


async def test_the_weekly_life_summary_answers_the_reviewed_figure(env: Env) -> None:
    answered = await env.clients["reviewer"].get("/api/analytics/weekly-life-summary")

    assert answered.status_code == 200, answered.text[:300]
    choices = answered.json()["layer_1_activities"]["choices"]
    assert choices["total_choices"] == REVIEWER_TOTAL
    assert choices["reviewed_count"] == REVIEWED_THIS_WEEK


@pytest.mark.parametrize(
    ("year", "achievements"),
    [
        # 2026: the goal achieved on Dec 30; the habits begun in it and still in play
        # (made_earlier, paused, the one a file dates back); the principles made in it
        # and in play (made_earlier, paused); the choice decided on Dec 30.
        (
            2026,
            {
                "goals_completed": 1,
                "habits_established": 3,
                "principles_defined": 2,
                "key_decisions": 1,
            },
        ),
        # 2027: the goal achieved on Jan 5; the habit made that day; the principle made
        # that day and the one a file adopts in February; Tuesday's two decisions. The
        # habits, principles and open choices carried in from 2026 are in the year and
        # are not its achievements.
        (
            2027,
            {
                "goals_completed": 1,
                "habits_established": 1,
                "principles_defined": 2,
                "key_decisions": 2,
            },
        ),
    ],
)
async def test_the_yearly_review_counts_what_happened_in_the_year(
    env: Env, year: int, achievements: dict[str, int]
) -> None:
    answered = await env.clients["life"].get(f"/api/analytics/yearly-review?year={year}")

    assert answered.status_code == 200, answered.text[:300]
    assert answered.json()["year_achievements"] == achievements
