"""Whether a principle is held is its status, and nothing else.

A principle is active while its status is not terminal — paused included — and
closed once archived. The card's toggle writes the status and the list reads it,
so archiving a principle from its card moves it out of Active and turns the button
into the way back. A dormant principle (archived or paused) is never asked for
review.
"""

from __future__ import annotations

from dataclasses import fields
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fasthtml.common import to_xml

from core.models.enums import EntityStatus
from core.models.enums.principle_enums import PrincipleStrength
from core.models.principle.principle import Principle
from core.models.principle.principle_dto import PrincipleDTO
from core.services.principles.principles_intelligence_service import (
    PrinciplesIntelligenceService,
)
from core.services.principles_service import PrinciplesService
from core.utils.activity_list_views import PRINCIPLE_LIST_VIEW
from core.utils.activity_stats import compute_principle_stats
from core.utils.logging import get_logger
from core.utils.result_simplified import Result
from ui.activities.principles_views import PrincipleCard

USER = "user_test"


def _principle(uid: str, status: EntityStatus) -> Principle:
    return Principle(uid=uid, title=uid, user_uid=USER, status=status)


def test_a_principle_carries_no_second_switch() -> None:
    """``status`` is the one record of whether a principle is held: no field beside
    it can say otherwise."""
    assert "is_active" not in {f.name for f in fields(Principle)}
    assert "is_active" not in {f.name for f in fields(PrincipleDTO)}


@pytest.mark.parametrize(
    ("status", "stage", "dormant"),
    [
        (EntityStatus.ACTIVE, "active", False),
        (EntityStatus.PAUSED, "active", True),
        (EntityStatus.ARCHIVED, "closed", True),
    ],
)
def test_the_status_places_a_principle(status: EntityStatus, stage: str, dormant: bool) -> None:
    principle = _principle("principle_x", status)

    assert PRINCIPLE_LIST_VIEW.stage_of(principle) == stage
    assert principle.is_dormant is dormant
    if dormant:
        assert principle.needs_review() is False
        assert principle.days_until_review_needed() is None


def test_the_cards_toggle_offers_the_other_state() -> None:
    held = to_xml(PrincipleCard(_principle("principle_held", EntityStatus.ACTIVE)))
    archived = to_xml(PrincipleCard(_principle("principle_archived", EntityStatus.ARCHIVED)))
    paused = to_xml(PrincipleCard(_principle("principle_paused", EntityStatus.PAUSED)))

    assert "Mark as archived" in held
    assert "Mark as active" in archived
    assert "Mark as active" in paused


def test_the_active_figure_is_the_active_tab() -> None:
    principles = [
        _principle("principle_a", EntityStatus.ACTIVE),
        _principle("principle_b", EntityStatus.PAUSED),
        _principle("principle_c", EntityStatus.ARCHIVED),
    ]

    assert compute_principle_stats(principles).active == 2
    assert len(PRINCIPLE_LIST_VIEW.select(principles, group="active")) == 2


async def test_the_analytics_summary_counts_as_the_tiles_do() -> None:
    principles = [
        Principle(uid="principle_core", title="a", user_uid=USER, strength=PrincipleStrength.CORE),
        Principle(uid="principle_plain", title="b", user_uid=USER),
        _principle("principle_archived", EntityStatus.ARCHIVED),
    ]
    facade = object.__new__(PrinciplesService)
    facade.core = SimpleNamespace(  # type: ignore[assignment]  # one-method stand-in for the core
        get_all_for_user=AsyncMock(return_value=Result.ok(principles))
    )
    facade.alignment = SimpleNamespace(  # type: ignore[assignment]  # one-method stand-in
        calculate_average_alignment=AsyncMock(return_value=Result.ok(0.5))
    )

    summary = await facade.get_analytics_summary(USER)

    assert summary.is_ok, summary
    assert summary.value["total_principles"] == 3
    assert summary.value["core_count"] == 1
    assert summary.value["active_count"] == 2
    assert summary.value["overall_adherence"] == 0.5


async def test_performance_analytics_counts_active_as_the_active_tab_does() -> None:
    """A paused principle is still held: the analytics figure and the tab agree."""
    principles = [
        _principle("principle_a", EntityStatus.ACTIVE),
        _principle("principle_b", EntityStatus.PAUSED),
        _principle("principle_c", EntityStatus.ARCHIVED),
    ]
    service = object.__new__(PrinciplesIntelligenceService)
    service.backend = SimpleNamespace(  # type: ignore[assignment]  # one-method stand-in
        find_by=AsyncMock(return_value=Result.ok(principles))
    )
    service.logger = get_logger("test.principles.analytics")

    analytics = await service.get_performance_analytics(USER)

    assert analytics.is_ok, analytics
    assert analytics.value["active_principles"] == 2
    assert analytics.value["active_principles"] == PRINCIPLE_LIST_VIEW.count(principles, "active")
