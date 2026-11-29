# mypy: disable-error-code="attr-defined"
"""
Unit tests for EventsService facade orchestration methods.

Tests focus on explicit orchestration logic — NOT pure delegation methods.
"""

from unittest.mock import AsyncMock, Mock

import pytest

from core.models.event.event_update_intent import EventUpdateIntent
from core.services.events_service import EventsService
from core.services.mixins.link_edge_guard import (
    GOAL_FAR_END,
    HABIT_FAR_END,
    AdmittedFarEnds,
)
from core.utils.result_simplified import Errors, Result
from tests.helpers.knowledge_intelligence_stand_in import UnconsultedKnowledgeIntelligence

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_backend() -> Mock:
    backend = Mock()
    backend.create = AsyncMock(return_value=Result.ok({}))
    backend.get = AsyncMock(return_value=Result.ok(None))
    backend.update = AsyncMock(return_value=Result.ok({}))
    backend.delete = AsyncMock(return_value=Result.ok(True))
    backend.list = AsyncMock(return_value=Result.ok(([], 0)))
    backend.get_many = AsyncMock(return_value=Result.ok([]))
    backend.create_relationships_batch = AsyncMock(return_value=Result.ok(0))
    backend.get_related_uids = AsyncMock(return_value=Result.ok([]))
    return backend


@pytest.fixture
def mock_graph_intel() -> Mock:
    return Mock()


@pytest.fixture
def events_service(mock_backend: Mock, mock_graph_intel: Mock) -> EventsService:
    service = EventsService(
        backend=mock_backend,
        graph_intel=mock_graph_intel,
        cross_domain_query=AsyncMock(),
        activity_knowledge_intelligence=UnconsultedKnowledgeIntelligence(),
        event_bus=None,
    )
    # Replace sub-services with AsyncMocks AFTER construction
    service.core = AsyncMock()
    service.relationships = AsyncMock()
    service.intelligence = AsyncMock()
    service.search = AsyncMock()
    service.habits = AsyncMock()
    service.learning = AsyncMock()
    service.progress = AsyncMock()
    service.scheduling = AsyncMock()
    return service


# ---------------------------------------------------------------------------
# TestEventsServiceRelationships
# ---------------------------------------------------------------------------


class TestEventsServiceRelationships:
    @pytest.mark.asyncio
    async def test_link_event_to_knowledge_converts_count_to_bool_true(
        self, events_service: EventsService
    ) -> None:
        """link_event_to_knowledge converts Result[int] → Result[bool] (True when count > 0)."""
        events_service.relationships.create_relationships_batch = AsyncMock(
            return_value=Result.ok(2)  # 2 relationships created
        )

        result = await events_service.link_event_to_knowledge(
            "event_abc", ["ku_python_xyz", "ku_math_abc"]
        )

        assert result.is_ok
        assert result.value is True

    @pytest.mark.asyncio
    async def test_link_event_to_knowledge_converts_zero_count_to_false(
        self, events_service: EventsService
    ) -> None:
        """link_event_to_knowledge returns False when no relationships were created."""
        events_service.relationships.create_relationships_batch = AsyncMock(
            return_value=Result.ok(0)  # 0 relationships created
        )

        result = await events_service.link_event_to_knowledge("event_abc", [])

        assert result.is_ok
        assert result.value is False

    @pytest.mark.asyncio
    async def test_link_event_to_knowledge_propagates_error(
        self, events_service: EventsService
    ) -> None:
        """link_event_to_knowledge propagates error from relationships sub-service."""
        events_service.relationships.create_relationships_batch = AsyncMock(
            return_value=Result.fail(Errors.database("query", "DB error"))
        )

        result = await events_service.link_event_to_knowledge("event_abc", ["ku_abc"])

        assert result.is_error


# ---------------------------------------------------------------------------
# TestUpdateEventEdges — milestone_celebration_for_goal / reinforces_habit_uid
# are single graph edges (CELEBRATES_GOAL / REINFORCES_HABIT). ADR-066 sentinel
# contract: UNSET = untouched, None = explicit clear (the picker's clear button
# → "" → None), value = set. Regression guard for the edge-clear UX gap.
# ---------------------------------------------------------------------------


class TestUpdateEventEdges:
    @pytest.mark.asyncio
    async def test_clearing_goal_edge_replaces_it_with_nothing(
        self, events_service: EventsService
    ) -> None:
        """milestone_celebration_for_goal=None (picker-clear) replaces the
        CELEBRATES_GOAL edge with none — the edge-clear gap fix — and admits nothing."""
        events_service.core.get_event = AsyncMock(return_value=Result.ok(Mock()))
        events_service.relationships.admit_far_ends = AsyncMock()
        events_service.relationships.replace_relationships = AsyncMock(return_value=Result.ok({}))

        result = await events_service.update_event(
            "event_abc", EventUpdateIntent(milestone_celebration_for_goal=None)
        )

        assert result.is_ok
        events_service.relationships.admit_far_ends.assert_not_called()
        events_service.relationships.replace_relationships.assert_awaited_once_with(
            "event_abc", {"celebrated_goals": []}, far_ends={"celebrated_goals": GOAL_FAR_END}
        )

    @pytest.mark.asyncio
    async def test_setting_goal_edge_replaces_existing(self, events_service: EventsService) -> None:
        """A new milestone_celebration_for_goal replaces the old edge in one write."""
        events_service.core.get_event = AsyncMock(return_value=Result.ok(Mock()))
        events_service.relationships.replace_relationships = AsyncMock(return_value=Result.ok({}))
        admission = AdmittedFarEnds(
            source_uid="event_abc",
            far_uids=frozenset({"goal_new"}),
            owner_uids=frozenset(),
            far_end=GOAL_FAR_END,
        )
        events_service.relationships.admit_far_ends = AsyncMock(return_value=Result.ok(admission))

        result = await events_service.update_event(
            "event_abc", EventUpdateIntent(milestone_celebration_for_goal="goal_new")
        )

        assert result.is_ok
        events_service.relationships.admit_far_ends.assert_awaited_once_with(
            "event_abc", ["goal_new"], GOAL_FAR_END
        )
        # The edge is written on update_event's own admission — the write is handed
        # the proof, not the far-end declaration that would admit a second time.
        events_service.relationships.replace_relationships.assert_awaited_once_with(
            "event_abc",
            {"celebrated_goals": ["goal_new"]},
            far_ends={"celebrated_goals": admission},
        )

    @pytest.mark.asyncio
    async def test_both_edges_are_replaced_in_one_write(
        self, events_service: EventsService
    ) -> None:
        """A goal and a habit in one update are one replace — both land, or neither."""
        events_service.core.get_event = AsyncMock(return_value=Result.ok(Mock()))
        events_service.relationships.replace_relationships = AsyncMock(return_value=Result.ok({}))

        result = await events_service.update_event(
            "event_abc",
            EventUpdateIntent(milestone_celebration_for_goal=None, reinforces_habit_uid=None),
        )

        assert result.is_ok
        events_service.relationships.replace_relationships.assert_awaited_once_with(
            "event_abc",
            {"celebrated_goals": [], "habits": []},
            far_ends={"celebrated_goals": GOAL_FAR_END, "habits": HABIT_FAR_END},
        )

    @pytest.mark.asyncio
    async def test_a_refused_replace_fails_the_update(self, events_service: EventsService) -> None:
        events_service.core.get_event = AsyncMock(return_value=Result.ok(Mock()))
        events_service.relationships.replace_relationships = AsyncMock(
            return_value=Result.fail(Errors.not_found("Goal", "goal_gone"))
        )

        result = await events_service.update_event(
            "event_abc", EventUpdateIntent(milestone_celebration_for_goal=None)
        )

        assert result.is_error

    @pytest.mark.asyncio
    async def test_a_refused_far_end_is_refused_before_any_write(
        self, events_service: EventsService
    ) -> None:
        """A far end the relationship service does not admit fails the update with
        nothing written: no property, no edge replaced."""
        events_service.core.update_event = AsyncMock(return_value=Result.ok(Mock()))
        events_service.core.get_event = AsyncMock(return_value=Result.ok(Mock()))
        events_service.relationships.replace_relationships = AsyncMock()
        events_service.relationships.admit_far_ends = AsyncMock(
            return_value=Result.fail(Errors.not_found("Habit", "habit_other"))
        )

        result = await events_service.update_event(
            "event_abc", EventUpdateIntent(title="New", reinforces_habit_uid="habit_other")
        )

        assert result.is_error
        events_service.relationships.admit_far_ends.assert_awaited_once_with(
            "event_abc", ["habit_other"], HABIT_FAR_END
        )
        events_service.core.update_event.assert_not_called()
        events_service.relationships.replace_relationships.assert_not_called()

    @pytest.mark.asyncio
    async def test_unset_edges_leave_them_untouched(self, events_service: EventsService) -> None:
        """An update that omits both edge fields (UNSET) must not touch either edge —
        no replace — even while writing node properties."""
        events_service.core.update_event = AsyncMock(return_value=Result.ok(Mock()))
        events_service.relationships.replace_relationships = AsyncMock()

        result = await events_service.update_event("event_abc", EventUpdateIntent(title="New"))

        assert result.is_ok
        events_service.relationships.replace_relationships.assert_not_called()
