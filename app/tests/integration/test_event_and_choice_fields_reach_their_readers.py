"""
Five context fields about events and choices, from the real doors to their readers
==================================================================================

    recurring_event_uids                the events dated today or later that repeat
    missed_event_uids                   the events dated in the seven days before today
                                        that are neither completed nor cancelled
    completed_event_uids                the user's events whose status is completed
    resolved_choice_uids                the user's choices that have been decided
    decisions_aligned_with_principles   how many of the user's choices a principle they
                                        own informs (rich build)

Four learners, each seeded at the real create doors forty days before one Wednesday and
read on that Wednesday at noon:

    main    one event per state of the two event rules (``EVENTS``), one choice per state
            of "decided" and of "informed" (``CHOICES``), four principles and a life path
    other   three events, one choice, one principle: nothing of theirs is main's
    eng     one engaged path step that spawned two choices, one of them decided
    empty   nothing

The readers are the sidebar's Events dot and Choices count, the context dashboard's two
event counts, the Insights cards "What helps many things at once?" and "Am I living
toward my life path?", the profile hub's event and choice counts, and the relationship
service's completed check.

The module makes the app default zone ``America/Vancouver`` whatever the run's
environment names. The day test stands on three instants: on the Wednesday at 23:30 there
the UTC day is already the Thursday.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

import dataclasses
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
from adapters.persistence.neo4j.query.cypher.choice_fragments import (
    build_choice_pending_predicate,
)
from core.models.choice.choice_option import ChoiceOption
from core.models.enums.entity_enums import EntityStatus
from core.models.event.event_request import RecurringInstancesRequest
from core.models.pathways.path_step import PathStep
from core.models.relationship_names import RelationshipName
from core.models.templates.choice_template import ChoiceTemplate
from core.utils.zone_context import DEFAULT_TIMEZONE, TIMEZONE_ENV_VAR, current_zone
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    create,
    seed_published_learning_path,
    signed_in_client,
    write_edge,
)
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

    import httpx
    from neo4j import AsyncDriver

    from core.services.user import UserContext
    from core.services.user.unified_user_context import RichUserContext

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

ZONE = ZoneInfo(DEFAULT_TIMEZONE)
DAY = timedelta(days=1)
WEDNESDAY = date(2027, 1, 6)
SEEDED = WEDNESDAY - 40 * DAY


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE)


NOON = _at(WEDNESDAY, 12)

# name -> (days from the Wednesday, start, end, recurrence the create form sends or
# None, the status the event is then given or None). ``REMOVE`` is a state no door
# makes: the status property absent.
EVENTS: dict[str, tuple[int, str, str, str | None, str | None]] = {
    "up_plain": (3, "10:00", "11:00", None, None),
    "up_weekly": (2, "10:00", "11:00", "weekly", None),
    "up_none": (2, "12:00", "13:00", "none", None),
    "up_daily_completed": (1, "10:00", "11:00", "daily", "completed"),
    "up_weekly_cancelled": (4, "10:00", "11:00", "weekly", "cancelled"),
    "up_weekly_active": (5, "10:00", "11:00", "weekly", "active"),
    "today_later": (0, "15:00", "16:00", None, None),
    "today_ended": (0, "09:00", "10:00", None, None),
    "today_weekly": (0, "17:00", "18:00", "weekly", None),
    "today_completed": (0, "08:00", "09:00", None, "completed"),
    "today_cancelled": (0, "07:00", "08:00", None, "cancelled"),
    "past1": (-1, "10:00", "11:00", None, None),
    "past1_late": (-1, "22:00", "23:59", None, None),
    "past7": (-7, "10:00", "11:00", None, None),
    "past8": (-8, "10:00", "11:00", None, None),
    "past3_weekly": (-3, "10:00", "11:00", "weekly", None),
    "past2_active": (-2, "10:00", "11:00", None, "active"),
    "past2_completed": (-2, "12:00", "13:00", None, "completed"),
    "past2_cancelled": (-2, "14:00", "15:00", None, "cancelled"),
    "past4_no_status": (-4, "10:00", "11:00", None, "REMOVE"),
    "past35_completed": (-35, "10:00", "11:00", None, "completed"),
    "past35_scheduled": (-35, "12:00", "13:00", None, None),
}
OTHER_EVENTS: dict[str, tuple[int, str, str, str | None, str | None]] = {
    "o_past1": (-1, "10:00", "11:00", None, None),
    "o_past2_completed": (-2, "10:00", "11:00", None, "completed"),
    "o_up_weekly": (2, "10:00", "11:00", "weekly", None),
}
# Two more of main's events are made on the Wednesday itself: one created that day and
# dated the day before, and one instance of ``up_weekly`` made by the series creator.
LATE = "created_late_for_yesterday"
INSTANCE = "up_weekly_instance"

DATED_TODAY = {"today_later", "today_ended", "today_weekly", "today_completed", "today_cancelled"}
UPCOMING = DATED_TODAY | {
    "up_plain",
    "up_weekly",
    "up_none",
    "up_daily_completed",
    "up_weekly_cancelled",
    "up_weekly_active",
    INSTANCE,
}
RECURRING = {
    "today_weekly",
    "up_weekly",
    "up_daily_completed",
    "up_weekly_cancelled",
    "up_weekly_active",
}
MISSED = {
    "past1",
    "past1_late",
    "past7",
    "past3_weekly",
    "past2_active",
    "past4_no_status",
    LATE,
}
COMPLETED = {"up_daily_completed", "today_completed", "past2_completed", "past35_completed"}

# name -> how the choice is moved once created: the principles linked to it at the link
# door, an edge written raw from another node (``raw_from``), a decision, a status.
CHOICES: dict[str, dict[str, Any]] = {  # boundary: a seed's links and words
    "c_draft": {},
    "c_decided": {"decide": True},
    "c_decided_outcome": {"decide": True, "outcome": 4},
    "c_completed_undecided": {"status": "completed"},
    "c_archived_undecided": {"status": "archived"},
    "c_archived_decided": {"decide": True, "status": "archived"},
    "c_active_undecided": {"status": "active"},
    "c_inf_pending": {"principles": ["p_active"]},
    "c_inf_decided": {"principles": ["p_active"], "decide": True},
    "c_inf_two": {"principles": ["p_active", "p_second"]},
    "c_inf_paused": {"principles": ["p_paused"]},
    "c_inf_archived_principle": {"principles": ["p_archived"]},
    "c_inf_then_archived_choice": {"principles": ["p_active"], "status": "archived"},
    "c_inf_other_users_principle": {"raw_from": "o_principle"},
    "c_inf_habit_only": {"raw_from": "h_informing"},
}
PRINCIPLES: dict[str, str | None] = {
    "p_active": None,
    "p_second": None,
    "p_paused": "paused",
    "p_archived": "archived",
}
RESOLVED = {
    "c_decided",
    "c_decided_outcome",
    "c_completed_undecided",
    "c_archived_decided",
    "c_inf_decided",
}
NEITHER_PENDING_NOR_DECIDED = {"c_archived_undecided", "c_inf_then_archived_choice"}
PENDING = set(CHOICES) - RESOLVED - NEITHER_PENDING_NOR_DECIDED
INFORMED_BY_AN_OWN_PRINCIPLE = {
    "c_inf_pending",
    "c_inf_decided",
    "c_inf_two",
    "c_inf_paused",
    "c_inf_archived_principle",
    "c_inf_then_archived_choice",
}

USERS = ["main", "other", "eng", "empty"]
MARKS = {name: f"zzzecf{name}" for name in USERS}
UIDS = {name: seed_user_uid(MARKS[name]) for name in USERS}
LIFE_PATH = f"lp.{MARKS['main']}-live-well"
STEP = f"ps.{MARKS['eng']}-step"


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
        uids: dict[str, str],
    ) -> None:
        self.services = services
        self.driver = services.neo4j_driver
        self.clients = clients
        self.uids = uids
        self.names = {uid: name for name, uid in uids.items()}

    def named(self, uids: Any) -> set[str]:  # boundary: any collection of uids
        return {self.names[uid] for uid in uids}

    def in_order(self, uids: Any) -> list[str]:  # boundary: any sequence of uids
        return [self.names[uid] for uid in uids]


def _travel(instant: datetime) -> time_machine.travel:
    """The process clock at ``instant``, handed over as a number: the process stays on
    UTC, as the app's is."""
    return time_machine.travel(instant.timestamp(), tick=False)


async def _run(
    env_or_driver: Any,  # boundary: the module's environment, or the driver it holds
    query: str,
    **params: Any,  # boundary: Cypher parameters
) -> list[dict[str, Any]]:  # boundary: a record's columns
    driver = getattr(env_or_driver, "driver", env_or_driver)
    async with driver.session() as session:
        return [dict(record) async for record in await session.run(query, **params)]


async def _move(client: httpx.AsyncClient, segment: str, uid: str, status: str) -> None:
    moved = await client.post(f"/api/{segment}/{uid}/status", data={"status": status})
    assert moved.status_code == 200, (segment, uid, status, moved.text[:300])


async def _decide(driver: AsyncDriver, client: httpx.AsyncClient, uid: str) -> None:
    """Give the choice two options and decide for the first."""
    for title in ("one way", "the other"):
        added = await client.post(f"/api/choices/{uid}/options", json={"title": title})
        assert added.status_code in (200, 201), added.text[:300]
    rows = await _run(driver, "MATCH (c:Choice {uid: $uid}) RETURN c.options AS o", uid=uid)
    stored = rows[0]["o"]
    option_uid = (json.loads(stored) if isinstance(stored, str) else stored)[0]["uid"]
    decided = await client.post(
        f"/api/choices/{uid}/decide", json={"selected_option_uid": option_uid}
    )
    assert decided.status_code == 200, decided.text[:300]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp, in_the_default_zone: None) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    uids: dict[str, str] = {}
    async with AsyncExitStack() as stack:
        with _travel(_at(SEEDED, 12)):
            clients = {
                name: await stack.enter_async_context(
                    signed_in_client(skuel_app, UIDS[name], MARKS[name])
                )
                for name in USERS
            }
            for user, events in (("main", EVENTS), ("other", OTHER_EVENTS)):
                for name, (offset, start, end, recurrence, _move_to) in events.items():
                    fields: dict[str, Any] = {  # boundary: JSON body fields
                        "event_date": (WEDNESDAY + offset * DAY).isoformat(),
                        "start_time": start,
                        "end_time": end,
                    }
                    if recurrence is not None:
                        fields["recurrence_pattern"] = recurrence
                    uids[name] = await create(
                        clients[user], "events", f"{MARKS[user]} {name}", **fields
                    )
            for name in PRINCIPLES:
                uids[name] = await create(clients["main"], "principles", f"{MARKS['main']} {name}")
            uids["o_principle"] = await create(
                clients["other"], "principles", f"{MARKS['other']} o_principle"
            )
            uids["h_informing"] = await create(
                clients["main"], "habits", f"{MARKS['main']} h_informing"
            )
            for name in CHOICES:
                uids[name] = await create(clients["main"], "choices", f"{MARKS['main']} {name}")
            uids["o_choice"] = await create(
                clients["other"], "choices", f"{MARKS['other']} o_choice"
            )

        traveller = _travel(NOON)
        traveller.start()
        try:
            assert datetime.now() == NOON.astimezone(UTC).replace(tzinfo=None)
            main, other = clients["main"], clients["other"]
            uids[LATE] = await create(
                main,
                "events",
                f"{MARKS['main']} {LATE}",
                event_date=(WEDNESDAY - DAY).isoformat(),
                start_time="10:00",
                end_time="11:00",
            )
            instance = await services.events.create_recurring_instances(
                RecurringInstancesRequest(event_uid=uids["up_weekly"], count=1)
            )
            assert instance.is_ok, instance
            uids[INSTANCE] = instance.value[0].uid
            for client, events in ((main, EVENTS), (other, OTHER_EVENTS)):
                for name, (_offset, _start, _end, _recurrence, move_to) in events.items():
                    if move_to == "REMOVE":
                        await _run(
                            driver, "MATCH (e:Event {uid: $uid}) REMOVE e.status", uid=uids[name]
                        )
                    elif move_to:
                        await _move(client, "events", uids[name], move_to)

            for name, spec in CHOICES.items():
                uid = uids[name]
                for principle in spec.get("principles", []):
                    linked = await main.post(
                        "/api/choices/link-principle",
                        json={"choice_uid": uid, "principle_uid": uids[principle]},
                    )
                    assert linked.status_code == 200, (name, principle, linked.text[:300])
                if "raw_from" in spec:  # an edge no door writes
                    await write_edge(
                        driver, uids[spec["raw_from"]], RelationshipName.INFORMS_CHOICE.value, uid
                    )
                if spec.get("decide"):
                    await _decide(driver, main, uid)
                if "outcome" in spec:
                    told = await main.post(
                        f"/api/choices/{uid}/outcome",
                        json={"satisfaction_score": spec["outcome"], "actual_outcome": "it went"},
                    )
                    assert told.status_code == 200, told.text[:300]
                if "status" in spec:
                    await _move(main, "choices", uid, spec["status"])
            # main's principle informs another learner's choice: an edge no door writes
            await write_edge(
                driver, uids["p_active"], RelationshipName.INFORMS_CHOICE.value, uids["o_choice"]
            )
            for name, move_to in PRINCIPLES.items():
                if move_to:
                    await _move(main, "principles", uids[name], move_to)

            # eng: one engaged step whose two choice templates each spawned a choice
            backends = build_production_backends(driver)
            made = await backends["ps_backend"].create(
                PathStep(uid=STEP, title=f"{MARKS['eng']} step")
            )
            assert made.is_ok, made
            for key in ("a", "b"):
                template = ChoiceTemplate(
                    uid=f"ct.{MARKS['eng']}-{key}",
                    title=f"{MARKS['eng']} template {key}",
                    status=EntityStatus.ACTIVE,  # an engagement spawns only ACTIVE templates
                    options=(
                        ChoiceOption(uid=f"opt.{key}1", title="First"),
                        ChoiceOption(uid=f"opt.{key}2", title="Second"),
                    ),
                )
                assert (await backends["choice_template_backend"].create(template)).is_ok
                await write_edge(
                    driver, STEP, RelationshipName.HAS_CHOICE_TEMPLATE.value, template.uid
                )
            engaged = await services.ps_engagement.engage_pathstep(UIDS["eng"], STEP)
            assert engaged.is_ok, engaged
            for row in await _run(
                driver,
                "MATCH (c:Choice {user_uid: $user})-[:SPAWNED_FROM]->(t) "
                "RETURN c.uid AS uid, t.uid AS template",
                user=UIDS["eng"],
            ):
                uids[f"spawned_{row['template'][-1]}"] = row["uid"]
            decided = await clients["eng"].post(
                f"/api/choices/{uids['spawned_a']}/decide", json={"selected_option_uid": "opt.a1"}
            )
            assert decided.status_code == 200, decided.text[:300]

            # main's life path, so the alignment card scores
            await seed_published_learning_path(driver, LIFE_PATH, "Live well")
            designated = await services.lifepath.core.designate_life_path(UIDS["main"], LIFE_PATH)
            assert designated.is_ok, designated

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


async def test_the_premise_each_event_is_stored_as_the_module_says(env: Env) -> None:
    events = (await env.services.events.get_user_events(UIDS["main"])).value
    by_name = {env.names[event.uid]: event for event in events}

    assert set(by_name) == set(EVENTS) | {LATE, INSTANCE}
    for name, (offset, _start, _end, recurrence, move_to) in EVENTS.items():
        event = by_name[name]
        assert event.event_date == WEDNESDAY + offset * DAY, name
        # the create form's "none" is stored as the word, not as no pattern
        stored = event.recurrence_pattern.value if event.recurrence_pattern else None
        assert stored == recurrence, name
        # a node with no status reads as scheduled
        assert event.status.value == (move_to if move_to not in (None, "REMOVE") else "scheduled")
    assert by_name[LATE].event_date == WEDNESDAY - DAY
    # an instance of a series names its series and carries no pattern of its own
    assert by_name[INSTANCE].recurrence_parent_uid == env.uids["up_weekly"]
    assert by_name[INSTANCE].recurrence_pattern is None
    assert by_name[INSTANCE].event_date > WEDNESDAY
    absent = await _run(
        env, "MATCH (e:Event {uid: $uid}) RETURN e.status AS s", uid=env.uids["past4_no_status"]
    )
    assert absent == [{"s": None}]


async def test_the_premise_each_choice_is_stored_as_the_module_says(env: Env) -> None:
    choices = (await env.services.choices.get_user_choices(UIDS["main"])).value
    by_name = {env.names[choice.uid]: choice for choice in choices}

    assert set(by_name) == set(CHOICES)
    assert {name for name, choice in by_name.items() if choice.is_decided()} == RESOLVED
    assert {name for name, choice in by_name.items() if choice.is_pending()} == PENDING
    # deciding leaves the status active; one choice is decided by its status alone
    assert by_name["c_decided"].status == EntityStatus.ACTIVE
    assert by_name["c_completed_undecided"].decided_at is None
    informers = await _run(
        env,
        """
        MATCH (:User {uid: $user})-[:OWNS]->(c:Choice)<-[:INFORMS_CHOICE]-(source)
        RETURN c.uid AS choice, collect(source.uid) AS sources
        """,
        user=UIDS["main"],
    )
    assert {env.names[row["choice"]]: env.named(row["sources"]) for row in informers} == {
        "c_inf_pending": {"p_active"},
        "c_inf_decided": {"p_active"},
        "c_inf_two": {"p_active", "p_second"},
        "c_inf_paused": {"p_paused"},
        "c_inf_archived_principle": {"p_archived"},
        "c_inf_then_archived_choice": {"p_active"},
        "c_inf_other_users_principle": {"o_principle"},
        "c_inf_habit_only": {"h_informing"},
    }


async def test_the_link_door_refuses_another_learners_principle(env: Env) -> None:
    """So a choice informed by one is a state only a raw edge makes."""
    refused = await env.clients["main"].post(
        "/api/choices/link-principle",
        json={"choice_uid": env.uids["c_draft"], "principle_uid": env.uids["o_principle"]},
    )
    assert refused.status_code == 404, refused.text[:300]


# --------------------------------------------------------------------------------------
# The event fields
# --------------------------------------------------------------------------------------


@BOTH_DEPTHS
async def test_recurring_is_the_upcoming_events_that_repeat(env: Env, build: Build) -> None:
    """A pattern other than "none", whatever the event's status. An event dated before
    today is not upcoming; an instance of a series carries no pattern."""
    context = await build(env, "main")

    assert env.named(context.upcoming_event_uids) == UPCOMING
    assert env.named(context.recurring_event_uids) == RECURRING
    # a part of the upcoming list, in its order, each event once
    assert context.recurring_event_uids == [
        uid for uid in context.upcoming_event_uids if uid in set(context.recurring_event_uids)
    ]
    assert len(context.recurring_event_uids) == len(set(context.recurring_event_uids))


@BOTH_DEPTHS
async def test_missed_is_the_last_seven_days_neither_completed_nor_cancelled(
    env: Env, build: Build
) -> None:
    """Seven days back is in and eight is out; an event dated today is not missed,
    whatever the hour; scheduled, active and no status at all count."""
    context = await build(env, "main")

    assert env.named(context.missed_event_uids) == MISSED


@BOTH_DEPTHS
async def test_completed_is_every_completed_event_whatever_its_date(env: Env, build: Build) -> None:
    """One is dated thirty-five days back, outside the rich build's window; one tomorrow."""
    context = await build(env, "main")

    assert env.named(context.completed_event_uids) == COMPLETED


@pytest.mark.parametrize(
    ("instant", "missed", "recurring"),
    [
        (NOON, MISSED, RECURRING),
        (_at(WEDNESDAY, 23, 30), MISSED, RECURRING),
        (
            _at(WEDNESDAY + DAY, 0, 30),
            (MISSED - {"past7"}) | {"today_later", "today_ended", "today_weekly"},
            RECURRING - {"today_weekly"},
        ),
    ],
    ids=["wednesday noon", "wednesday 23:30", "thursday 00:30"],
)
@BOTH_DEPTHS
async def test_the_day_is_the_users_day(
    env: Env, build: Build, instant: datetime, missed: set[str], recurring: set[str]
) -> None:
    """At 23:30 on the Wednesday the UTC day is the Thursday, and nothing has moved. An
    hour later the Wednesday's open events are missed and the event of eight days ago is
    not."""
    with _travel(instant):
        assert (instant.astimezone(UTC).date() - instant.date()).days == (
            1 if instant.hour == 23 else 0
        )
        context = await build(env, "main")

    assert env.named(context.missed_event_uids) == missed
    assert env.named(context.recurring_event_uids) == recurring
    assert env.named(context.completed_event_uids) == COMPLETED


@BOTH_DEPTHS
async def test_each_learner_has_only_their_own_events(env: Env, build: Build) -> None:
    other, empty = await build(env, "other"), await build(env, "empty")

    assert env.in_order(other.recurring_event_uids) == ["o_up_weekly"]
    assert env.named(other.missed_event_uids) == {"o_past1"}
    assert env.named(other.completed_event_uids) == {"o_past2_completed"}
    assert empty.recurring_event_uids == []
    assert empty.missed_event_uids == set()
    assert empty.completed_event_uids == set()


# --------------------------------------------------------------------------------------
# The choice fields
# --------------------------------------------------------------------------------------


@BOTH_DEPTHS
async def test_resolved_is_every_decided_choice(env: Env, build: Build) -> None:
    """A decision recorded, or the status completed: the choices ``Choice.is_decided``
    names, one of them touched last forty days ago and archived since."""
    context = await build(env, "main")
    choices = (await env.services.choices.get_user_choices(UIDS["main"])).value

    assert env.named(context.resolved_choice_uids) == RESOLVED
    assert context.resolved_choice_uids == {c.uid for c in choices if c.is_decided()}
    assert set(context.pending_choice_uids) == {c.uid for c in choices if c.is_pending()}
    assert not context.resolved_choice_uids & set(context.pending_choice_uids)


@BOTH_DEPTHS
async def test_each_learner_has_only_their_own_decided_choices(env: Env, build: Build) -> None:
    assert env.named((await build(env, "eng")).resolved_choice_uids) == {"spawned_a"}
    assert (await build(env, "other")).resolved_choice_uids == set()
    assert (await build(env, "empty")).resolved_choice_uids == set()


async def test_aligned_counts_the_choices_a_principle_of_the_learners_informs(env: Env) -> None:
    """Decided or not, archived or not, whatever the principle's status now; a choice
    two principles inform counts once; another learner's principle and a habit do not
    count. It is the count the integration score divides."""
    context = await _rich(env, "main")

    assert context.decisions_aligned_with_principles == len(INFORMED_BY_AN_OWN_PRINCIPLE) == 6
    assert context.principle_integration_score == pytest.approx(6 / len(CHOICES))
    assert context.decisions_against_principles == 0
    # another learner's choice that main's principle informs is no choice of main's
    assert (await _rich(env, "other")).decisions_aligned_with_principles == 0
    assert (await _rich(env, "empty")).decisions_aligned_with_principles == 0


async def test_the_standard_build_does_not_count_aligned_choices(env: Env) -> None:
    """The count is read by the rich build's statement."""
    assert (await _standard(env, "main")).decisions_aligned_with_principles == 0


# --------------------------------------------------------------------------------------
# The three lists beside them hold what they held
# --------------------------------------------------------------------------------------


@BOTH_DEPTHS
@pytest.mark.parametrize("user", USERS)
async def test_upcoming_today_and_pending_are_read_as_before(
    env: Env, build: Build, user: str
) -> None:
    """Each list against a statement that matches only its own rows, in its order."""
    today = WEDNESDAY.isoformat()
    day = "date(left(toString(e.event_date), 10))"
    upcoming = await _run(
        env,
        f"MATCH (:User {{uid: $user}})-[:OWNS]->(e:Event) WHERE {day} >= date($today) "
        "RETURN collect(e.uid) AS uids",
        user=UIDS[user],
        today=today,
    )
    dated_today = await _run(
        env,
        f"MATCH (:User {{uid: $user}})-[:OWNS]->(e:Event) WHERE {day} = date($today) "
        "AND NOT coalesce(e.status, '') IN $closed RETURN collect(e.uid) AS uids",
        user=UIDS[user],
        today=today,
        closed=sorted(EntityStatus.closed_values()),
    )
    pending = await _run(
        env,
        "MATCH (:User {uid: $user})-[:OWNS]->(choice:Choice) "
        f"WHERE {build_choice_pending_predicate('choice')} RETURN collect(choice.uid) AS uids",
        user=UIDS[user],
    )

    context = await build(env, user)

    assert context.upcoming_event_uids == upcoming[0]["uids"]
    assert context.today_event_uids == dated_today[0]["uids"]
    assert context.pending_choice_uids == pending[0]["uids"]
    if user == "main":
        assert env.named(context.upcoming_event_uids) == UPCOMING
        assert env.named(context.today_event_uids) == DATED_TODAY - {"today_cancelled"}
        assert env.named(context.pending_choice_uids) == PENDING


# --------------------------------------------------------------------------------------
# The readers
# --------------------------------------------------------------------------------------


def _badge(html: str, slug: str) -> tuple[str, str]:
    """A sidebar row's count text and the colour of its dot."""
    row = html.split(f'id="sidebar-badge-{slug}"', 1)[1].split('id="sidebar-badge-', 1)[0]
    count = re.search(r">\s*(\d+(?:/\d+)?)\s*<", row)
    dot = re.search(r"bg-(success|warning|error)", row)
    assert count is not None and dot is not None, row
    return count.group(1), dot.group(1)


async def _sidebar(env: Env, user: str) -> str:
    await env.services.user.activity.invalidate_context(UIDS[user], immediate=True)
    badges = await env.clients[user].get("/api/sidebar/badges")
    assert badges.status_code == 200, badges.text[:300]
    return badges.text


async def test_the_sidebar_counts_decided_choices_and_marks_missed_events(env: Env) -> None:
    main = await _sidebar(env, "main")
    # eight pending of the thirteen pending or decided; the two archived undecided are neither
    assert _badge(main, "choices")[0] == f"{len(PENDING)}/{len(PENDING) + len(RESOLVED)}" == "8/13"
    # four events today of the twelve dated today or later; seven missed: the dot is yellow
    assert _badge(main, "events") == ("4/12", "warning")
    # six choices informed and none recorded against: the dot stays green
    assert _badge(main, "principles") == ("2/2", "success")

    assert _badge(await _sidebar(env, "eng"), "choices")[0] == "1/2"
    assert _badge(await _sidebar(env, "other"), "events") == ("1", "warning")
    empty = await _sidebar(env, "empty")
    assert _badge(empty, "events") == ("0", "success")
    assert _badge(empty, "choices") == ("0", "success")


async def test_the_dashboard_counts_recurring_and_missed_events(env: Env) -> None:
    await env.services.user.activity.invalidate_context(UIDS["main"], immediate=True)
    dashboard = await env.clients["main"].get("/api/context/dashboard")
    assert dashboard.status_code == 200, dashboard.text[:300]

    assert dashboard.json()["events"] == {
        "today_count": 4,
        "upcoming_count": len(UPCOMING),
        "recurring_count": len(RECURRING),
        "missed_count": len(MISSED),
    }


async def test_the_leverage_card_counts_a_decided_spawned_choice(env: Env) -> None:
    """One of the step's two spawned choices is decided: one of two, not none of one."""
    hub = env.services.context_intelligence.create(await _rich(env, "eng"))
    synergies = await hub.get_cross_domain_synergies()
    assert synergies.is_ok, synergies
    step = [s for s in synergies.value if s.source_uid == STEP]
    assert [s.synergy_score for s in step] == [pytest.approx(0.6)]

    await env.services.user.activity.invalidate_context(UIDS["eng"], immediate=True)
    card = await env.clients["eng"].get("/insights/hub/synergies")
    assert card.status_code == 200, card.text[:300]
    assert "1/2 completable spawned items complete (50%)" in card.text


async def test_the_life_path_card_reads_the_aligned_choices(env: Env) -> None:
    """Six aligned and none against is a ratio of one: 0.40 of the principle score, with
    the 0.15 a learner with no per-domain figure gets and 0.30 of the integration score."""
    hub = env.services.context_intelligence.create(await _rich(env, "main"))
    alignment = await hub.calculate_life_path_alignment()
    assert alignment.is_ok, alignment
    assert alignment.value.principle_score == pytest.approx(0.40 + 0.15 + 0.30 * 6 / len(CHOICES))

    await env.services.user.activity.invalidate_context(UIDS["main"], immediate=True)
    card = await env.clients["main"].get("/insights/hub/alignment")
    assert card.status_code == 200, card.text[:300]
    assert re.search(r"Principles\s*(<[^>]+>\s*)*67%", card.text), card.text[:1500]


async def test_the_profile_hub_counts_attended_events_and_choices(env: Env) -> None:
    hub = await env.services.user.get_profile_hub_data(UIDS["main"])
    assert hub.is_ok, hub
    stats = hub.value.domain_stats

    assert stats.events.attended == len(COMPLETED) == 4
    assert stats.choices.pending == len(PENDING) == 8
    assert stats.choices.resolved == len(RESOLVED) == 5

    nothing = (await env.services.user.get_profile_hub_data(UIDS["empty"])).value.domain_stats
    assert (nothing.events.attended, nothing.choices.pending, nothing.choices.resolved) == (0, 0, 0)


@BOTH_DEPTHS
async def test_the_completed_check_reads_the_completed_events(env: Env, build: Build) -> None:
    """The relationship service looks an entity up in the context's completed set of
    its domain when the entity it holds does not say completed itself."""
    context = await build(env, "main")
    events = (await env.services.events.get_user_events(UIDS["main"])).value
    by_name = {env.names[event.uid]: event for event in events}
    relationships = env.services.events.relationships
    # the event as a reader that read it before it was completed still holds it
    stale = dataclasses.replace(by_name["past2_completed"], status=EntityStatus.SCHEDULED)

    assert relationships._is_completed(stale, context) is True
    assert relationships._is_completed(by_name["past1"], context) is False
