"""A node's nested records come back as their declared types from every read.

A node stores a list of records — a goal's milestones, a choice's options, a
principle's expressions and alignment history — as one JSON string. Held here
against a real graph, for the three reads that do not go through ``backend.get``:

- ``PrinciplesBackend.get_user_items_in_range`` reads its nodes through the
  mapper, as its sibling backends do;
- so does the shared date-range read (``user_activity_range``), whose models a
  service hands on;
- the pending-choices read (``get_pending_choices``), which the daily plan
  reaches, hands a service the node's stored properties, which the service reads
  through the DTO.

Each returns the records the model was created with.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

import pytest

from core.models.choice.choice import Choice
from core.models.choice.choice_option import ChoiceOption
from core.models.enums.principle_enums import AlignmentLevel
from core.models.goal.goal import Goal
from core.models.goal.milestone import Milestone
from core.models.principle.principle import Principle
from core.models.principle.principle_types import AlignmentAssessment, PrincipleExpression
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from core.models.type_hints import UserUID

pytestmark = pytest.mark.asyncio


def _today() -> date:
    return today_in(current_zone())


async def _user(driver: AsyncDriver, name: str) -> UserUID:
    uid = seed_user_uid(name)
    async with driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = $uid, u.created_at = datetime()",
            uid=uid,
        )
    return uid


async def test_a_principle_in_range_comes_back_with_its_history_and_expressions(
    services, principles_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, "nested_principle_range")
    history = (
        AlignmentAssessment(
            assessed_date=_today() - timedelta(days=2),
            alignment_level=AlignmentLevel.PARTIAL,
            evidence="Interrupted twice",
            reflection="Slow down",
        ),
        AlignmentAssessment(
            assessed_date=_today() - timedelta(days=1),
            alignment_level=AlignmentLevel.ALIGNED,
            evidence="Listened through",
            kind="reflection",
        ),
    )
    expressions = (
        PrincipleExpression(context="work", behavior="Ask before advising", example="1:1s"),
        PrincipleExpression(context="family", behavior="Phone away at dinner"),
    )
    created = await principles_backend.create(
        Principle(
            uid="principle.nested.range",
            title="Listen first",
            user_uid=user,
            adopted_date=_today() - timedelta(days=3),
            alignment_history=history,
            expressions=expressions,
        )
    )
    assert created.is_ok, created

    window = (_today() - timedelta(days=30), _today() + timedelta(days=1))
    from_backend = await principles_backend.get_user_items_in_range(user, *window)
    from_service = await services.principles.get_user_items_in_range(user, *window)

    for result in (from_backend, from_service):
        assert result.is_ok, result
        (principle,) = result.value
        assert type(principle) is Principle
        assert principle.alignment_history == history
        assert principle.expressions == expressions
        assert principle.alignment_history[-1].alignment_level is AlignmentLevel.ALIGNED


async def test_a_goal_in_range_comes_back_with_its_milestones(
    services, goals_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, "nested_goal_range")
    milestones = (
        Milestone(
            uid="m1",
            title="Outline",
            target_date=_today() + timedelta(days=7),
            achieved_date=_today(),
            is_completed=True,
            required_knowledge_uids=("ku.nested.one", "ku.nested.two"),
        ),
        Milestone(uid="m2", title="Draft"),
    )
    created = await goals_backend.create(
        Goal(
            uid="goal.nested.range",
            title="Write the guide",
            user_uid=user,
            target_date=_today() + timedelta(days=30),
            milestones=milestones,
        )
    )
    assert created.is_ok, created

    result = await services.goals.get_user_items_in_range(
        user_uid=user,
        start_date=_today() - timedelta(days=7),
        end_date=_today() + timedelta(days=60),
        include_completed=True,
    )

    assert result.is_ok, result
    (goal,) = result.value
    assert type(goal) is Goal
    assert goal.milestones == milestones
    assert goal.milestones[0].target_date == _today() + timedelta(days=7)
    assert goal.milestones[1].target_date is None


async def test_a_pending_choice_comes_back_with_its_options(
    services, choices_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, "nested_choice_pending")
    options = (
        ChoiceOption(uid="o1", title="Stay", dependencies=("goal.nested.a",), tags=("near",)),
        ChoiceOption(uid="o2", title="Move", risk_level=0.8),
    )
    created = await choices_backend.create(
        Choice(uid="choice.nested.pending", title="Where to live", user_uid=user, options=options)
    )
    assert created.is_ok, created

    result = await services.choices.get_pending_choices(user)

    assert result.is_ok, result
    assert [choice.uid for choice in result.value] == ["choice.nested.pending"]
    assert result.value[0].options == options
