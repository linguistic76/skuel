"""A principle set aside is dormant, by one definition.

Archived or paused by its status, or switched off by ``is_active``: either way the
principle is not the user's active principle. The Active tab, the "active" figures,
the card's toggle and the review cadence all read ``Principle.is_dormant``, so
archiving a principle from its card moves it out of Active and turns the button into
the way back.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fasthtml.common import to_xml

from core.models.enums import EntityStatus
from core.models.enums.principle_enums import PrincipleStrength
from core.models.principle.principle import Principle
from core.services.principles_service import PrinciplesService
from core.utils.activity_stats import compute_principle_stats
from core.utils.result_simplified import Result
from ui.activities.principles_views import PrincipleCard

USER = "user_test"


def _principle(uid: str, status: EntityStatus, *, flag: bool = True) -> Principle:
    return Principle(uid=uid, title=uid, user_uid=USER, status=status, is_active=flag)


@pytest.mark.parametrize(
    ("status", "flag", "dormant"),
    [
        (EntityStatus.ACTIVE, True, False),
        (EntityStatus.ACTIVE, False, True),
        (EntityStatus.PAUSED, True, True),
        (EntityStatus.ARCHIVED, True, True),
        (EntityStatus.ARCHIVED, False, True),
    ],
)
def test_dormant_is_the_status_or_the_flag(status: EntityStatus, flag: bool, dormant: bool) -> None:
    principle = _principle("principle_x", status, flag=flag)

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


def test_the_active_figure_leaves_out_the_dormant() -> None:
    principles = [
        _principle("principle_a", EntityStatus.ACTIVE),
        _principle("principle_b", EntityStatus.ARCHIVED),
        _principle("principle_c", EntityStatus.PAUSED),
        _principle("principle_d", EntityStatus.ACTIVE, flag=False),
    ]

    assert compute_principle_stats(principles).active == 1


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
