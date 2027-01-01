"""ChoicesLearningService reads the choice it tracks before assessing anything."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from core.models.pathways.lp_position import LpPosition
from core.services.choices.choices_learning_service import ChoicesLearningService
from core.utils.result_simplified import ErrorCategory, Result
from core.utils.timestamp_helpers import now_utc


def _empty_position() -> LpPosition:
    return LpPosition(
        user_uid="user.learner",
        active_paths=[],
        current_steps={},
        completed_step_uids=set(),
        next_recommended=[],
        generated_at=now_utc(),
        readiness_scores={},
    )


@pytest.mark.asyncio
async def test_track_choice_learning_outcomes_answers_a_missing_choice_as_not_found() -> None:
    """The backend answers ``None`` for a uid that names no choice; the method
    answers not-found and assesses nothing."""
    backend = Mock()
    backend.get = AsyncMock(return_value=Result.ok(None))
    service = ChoicesLearningService(backend=backend)

    result = await service.track_choice_learning_outcomes("choice.missing", _empty_position())

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.NOT_FOUND
    backend.get.assert_awaited_once_with("choice.missing")
