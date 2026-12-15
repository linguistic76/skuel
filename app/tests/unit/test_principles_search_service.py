#!/usr/bin/env python3
"""
PrinciplesSearchService Test Suite
====================================

Tests for search and discovery operations in PrinciplesSearchService.

Principles override the harmonized time-query surface with semantics
tailored to long-lived values rather than due dates:
- ``get_active`` is the shared not-terminal read, ordered by strength.
- ``get_overdue`` delegates to ``get_needing_review(days_threshold=90)``.
- ``get_upcoming`` expresses "approaching the 90-day review threshold"
  via ``backend.get_principles_due_for_review``.
"""

from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from core.constants import QueryLimit
from core.models.enums import EntityStatus
from core.models.enums.principle_enums import AlignmentLevel, PrincipleCategory, PrincipleStrength
from core.models.principle.principle import Principle
from core.models.principle.principle_dto import PrincipleDTO
from core.services.principles.principles_search_service import PrinciplesSearchService
from core.services.user import UserContext
from core.utils.result_simplified import ErrorCategory, Errors, Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

# ============================================================================
# FIXTURES
# ============================================================================


@pytest.fixture
def mock_backend() -> Any:
    backend = Mock()
    backend.find_by = AsyncMock(return_value=Result.ok([]))
    backend.get = AsyncMock()
    backend.get_related_uids = AsyncMock(return_value=Result.ok([]))
    backend.get_principles_due_for_review = AsyncMock(return_value=Result.ok([]))
    backend.get_principles_needing_review = AsyncMock(return_value=Result.ok([]))
    backend.get_principles_by_category = AsyncMock(return_value=Result.ok([]))
    backend.get_related_principles_by_traversal = AsyncMock(return_value=Result.ok([]))
    # Temporal reads: get_active reads active; upcoming and overdue are overridden
    backend.upcoming = AsyncMock(return_value=Result.ok([]))
    backend.overdue = AsyncMock(return_value=Result.ok([]))
    backend.active = AsyncMock(return_value=Result.ok([]))
    return backend


@pytest.fixture
def search_service(mock_backend) -> PrinciplesSearchService:
    return PrinciplesSearchService(backend=mock_backend)


def _principle(
    uid: str,
    *,
    title: str = "Principle",
    strength: PrincipleStrength = PrincipleStrength.MODERATE,
    category: PrincipleCategory = PrincipleCategory.PERSONAL,
    status: EntityStatus = EntityStatus.ACTIVE,
    last_review_date: date | None = None,
    current_alignment: AlignmentLevel | None = AlignmentLevel.ALIGNED,
    user_uid: str = "user_demo",
) -> Principle:
    dto = PrincipleDTO(
        uid=uid,
        title=title,
        user_uid=user_uid,
        status=status,
        statement=f"{title}: statement",
        strength=strength,
        principle_category=category,
        last_review_date=last_review_date,
        current_alignment=current_alignment,
        created_at=datetime.now(),
    )
    return Principle.from_dto(dto)


@pytest.fixture
def user_context() -> UserContext:
    return UserContext(user_uid="user_demo", username="test_user")


# ============================================================================
# INITIALIZATION
# ============================================================================


def test_init_with_backend(mock_backend):
    service = PrinciplesSearchService(backend=mock_backend)
    assert service.backend == mock_backend


def test_init_without_backend():
    with pytest.raises(ValueError, match=r"[Bb]ackend is REQUIRED"):
        PrinciplesSearchService(backend=None)


# ============================================================================
# HARMONIZED TIME-QUERY SURFACE — DOMAIN-SPECIFIC OVERRIDES
# ============================================================================


@pytest.mark.asyncio
async def test_get_active_reads_the_status_not_a_flag(search_service, mock_backend):
    """Principles.get_active is the shared read: every status that is not terminal."""
    active = _principle("p:core", strength=PrincipleStrength.CORE)
    mock_backend.active.return_value = Result.ok([active])

    result = await search_service.get_active(user_uid="user_demo", limit=25)

    assert result.is_ok
    assert len(result.value) == 1
    kwargs = mock_backend.active.call_args.kwargs
    assert kwargs["user_uid"] == "user_demo"
    assert kwargs["limit"] == 25
    assert set(kwargs["exclude_statuses"]) == EntityStatus.terminal_values()
    mock_backend.find_by.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_active_sorts_by_strength(search_service, mock_backend):
    """get_active returns CORE before STRONG before MODERATE."""
    core = _principle("p:core", strength=PrincipleStrength.CORE)
    moderate = _principle("p:moderate", strength=PrincipleStrength.MODERATE)
    strong = _principle("p:strong", strength=PrincipleStrength.STRONG)
    mock_backend.active.return_value = Result.ok([moderate, core, strong])

    result = await search_service.get_active(user_uid="user_demo")

    assert result.is_ok
    uids = [p.uid for p in result.value]
    assert uids[0] == "p:core"
    # STRONG precedes MODERATE
    assert uids.index("p:strong") < uids.index("p:moderate")


@pytest.mark.asyncio
async def test_get_overdue_delegates_to_needing_review_90_days(search_service, mock_backend):
    """get_overdue is thin delegation to get_needing_review(days_threshold=90)."""
    stale = _principle(
        "p:stale",
        last_review_date=today_in(current_zone()) - timedelta(days=120),
    )
    mock_backend.get_principles_needing_review.return_value = Result.ok([stale])

    result = await search_service.get_overdue(user_uid="user_demo", limit=10)

    assert result.is_ok
    assert len(result.value) == 1
    kwargs = mock_backend.get_principles_needing_review.call_args.kwargs
    # 90-day cutoff is today - 90 days
    expected_cutoff = (today_in(current_zone()) - timedelta(days=90)).isoformat()
    assert kwargs["cutoff_date"] == expected_cutoff
    assert kwargs["user_uid"] == "user_demo"
    assert kwargs["limit"] == 10
    assert kwargs["prioritize_never_reviewed"] is True
    # No use of the temporal overdue helper
    mock_backend.overdue.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_overdue_error_propagates(search_service, mock_backend):
    mock_backend.get_principles_needing_review.return_value = Result.fail(
        Errors.database("get_principles_needing_review", "db down")
    )

    result = await search_service.get_overdue(user_uid="user_demo")

    assert result.is_error


@pytest.mark.asyncio
async def test_get_upcoming_uses_review_threshold_helper(search_service, mock_backend):
    """get_upcoming computes a cutoff relative to the 90-day review window."""
    due_soon = _principle(
        "p:due",
        last_review_date=today_in(current_zone()) - timedelta(days=75),
    )
    mock_backend.get_principles_due_for_review.return_value = Result.ok([due_soon])

    result = await search_service.get_upcoming(days_ahead=30, user_uid="user_demo", limit=20)

    assert result.is_ok
    assert len(result.value) == 1
    kwargs = mock_backend.get_principles_due_for_review.call_args.kwargs
    # cutoff = today - (90 - days_ahead) = today - 60
    expected_cutoff = (today_in(current_zone()) - timedelta(days=60)).isoformat()
    assert kwargs["cutoff_date"] == expected_cutoff
    assert kwargs["user_uid"] == "user_demo"
    assert kwargs["limit"] == 20
    mock_backend.upcoming.assert_not_awaited()


# ============================================================================
# PRINCIPLE-SPECIFIC METHODS
# ============================================================================


@pytest.mark.asyncio
async def test_get_by_category(search_service, mock_backend):
    health = _principle("p:health", category=PrincipleCategory.HEALTH)
    mock_backend.find_by.return_value = Result.ok([health.to_dto().to_dict()])

    result = await search_service.get_by_category(PrincipleCategory.HEALTH)

    assert result.is_ok
    assert len(result.value) == 1
    kwargs = mock_backend.find_by.call_args.kwargs
    assert kwargs["category"] == PrincipleCategory.HEALTH.value


@pytest.mark.asyncio
async def test_get_by_status_reads_the_status_property(search_service, mock_backend):
    """get_by_status is the inherited read: a principle's status, as every domain's."""
    mock_backend.find_by.return_value = Result.ok([])

    await search_service.get_by_status(EntityStatus.ARCHIVED, user_uid="user_demo")

    kwargs = mock_backend.find_by.call_args.kwargs
    assert kwargs["status"] == EntityStatus.ARCHIVED.value
    assert kwargs["user_uid"] == "user_demo"
    assert "is_active" not in kwargs


@pytest.mark.asyncio
async def test_get_needing_review_custom_threshold(search_service, mock_backend):
    mock_backend.get_principles_needing_review.return_value = Result.ok([])

    await search_service.get_needing_review(user_uid="user_demo", days_threshold=30, limit=5)

    kwargs = mock_backend.get_principles_needing_review.call_args.kwargs
    expected_cutoff = (today_in(current_zone()) - timedelta(days=30)).isoformat()
    assert kwargs["cutoff_date"] == expected_cutoff
    assert kwargs["limit"] == 5
    assert kwargs["prioritize_never_reviewed"] is True


@pytest.mark.asyncio
async def test_get_prioritized_reads_only_the_principles_still_held(
    search_service, mock_backend, user_context
):
    """The read itself leaves the terminal statuses out, before its row cap: a paused
    principle is ranked, an archived one is never fetched."""
    core = _principle("p:core", strength=PrincipleStrength.CORE)
    paused = _principle(
        "p:paused", strength=PrincipleStrength.EXPLORING, status=EntityStatus.PAUSED
    )
    mock_backend.active.return_value = Result.ok([paused, core])

    result = await search_service.get_prioritized(user_context, limit=5)

    assert result.is_ok
    assert {p.uid for p in result.value} == {"p:core", "p:paused"}
    kwargs = mock_backend.active.call_args.kwargs
    assert kwargs["user_uid"] == "user_demo"
    assert set(kwargs["exclude_statuses"]) == EntityStatus.terminal_values()
    assert kwargs["limit"] == QueryLimit.MAXIMUM
    mock_backend.find_by.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_related_principles_skips_category_fallback_when_category_is_none(
    search_service, mock_backend
):
    """A principle with no category must not send None into the category query.

    ``Principle.category`` is ``principle_category.value`` falling back to
    ``domain.value``. A model built with neither holds None: below, the row's
    explicit nulls read through ``from_dict``/``from_dto``. The backend's read
    yields no such model (its mapper reads an absent or null ``domain`` as the
    field default), so this holds the guard for a model from any other source.
    Cypher's ``= null`` matches zero rows silently, so without the guard the
    answer would be an empty result by accident; this asserts it is one on purpose.
    """
    row = {
        "uid": "p:bare",
        "title": "Bare",
        "user_uid": "user_demo",
        "status": EntityStatus.ACTIVE.value,
        "domain": None,
        "principle_category": None,
    }
    bare = Principle.from_dto(PrincipleDTO.from_dict(row))
    # Precondition this test exists for: the model holds no category.
    assert bare.category is None

    mock_backend.get_related_principles_by_traversal.return_value = Result.ok([])
    mock_backend.get.return_value = Result.ok(bare)

    result = await search_service.get_related_principles("p:bare")

    assert result.is_ok
    assert result.value == []
    mock_backend.get_principles_by_category.assert_not_called()


@pytest.mark.asyncio
async def test_a_failed_traversal_is_the_answer_and_the_category_read_never_stands_in(
    search_service, mock_backend
):
    """The category read answers only an empty traversal, never a failed one."""
    mock_backend.get_related_principles_by_traversal.return_value = Result.fail(
        Errors.system("stored value unreadable", operation="get_related_principles_by_traversal")
    )

    result = await search_service.get_related_principles("p:any")

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.SYSTEM
    mock_backend.get.assert_not_called()
    mock_backend.get_principles_by_category.assert_not_called()


# ============================================================================
# RELATIONSHIP TRAVERSAL SCOPING (ADR-085 G3)
# ============================================================================


@pytest.mark.asyncio
async def test_get_for_goal_scopes_traversal_to_user(search_service, mock_backend):
    """ADR-085 G3 pin — the traversal read carries user + visibility.

    get_for_goal had NO user parameter at all; the traversal
    returned every user's principles guiding the goal. The scoping now rides
    in the Cypher via the one composition point.
    """
    from core.models.enums import SearchVisibility
    from core.models.enums.neo_labels import NeoLabel
    from core.models.relationship_names import RelationshipName

    mock_backend.relationship_traversal = AsyncMock(return_value=Result.ok([]))

    result = await search_service.get_for_goal("goal:1", user_uid="user_demo")

    assert result.is_ok
    kwargs = mock_backend.relationship_traversal.await_args.kwargs
    assert kwargs["user_uid"] == "user_demo"
    assert kwargs["visibility"] is SearchVisibility.OWNER_ONLY
    # The principles that support the goal: SUPPORTS_GOAL into it, from principles only.
    assert kwargs["source_uid"] == "goal:1"
    assert kwargs["relationship_type"] == RelationshipName.SUPPORTS_GOAL.value
    assert kwargs["direction"] == "incoming"
    assert kwargs["target_label"] is NeoLabel.PRINCIPLE


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
