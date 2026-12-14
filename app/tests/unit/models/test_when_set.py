"""``WhenSet`` — the one carrier every ``*UpdateRequest.to_intent()`` uses (ADR-066)."""

from typing import Any

import pytest
from pydantic import BaseModel

from core.models.choice.choice_request import ChoiceUpdateRequest
from core.models.event.event_request import EventUpdateRequest
from core.models.goal.goal_request import GoalUpdateRequest
from core.models.habit.habit_request import HabitUpdateRequest
from core.models.principle.principle_request import PrincipleUpdateRequest
from core.models.sentinels import UNSET
from core.models.task.task_request import TaskUpdateRequest
from core.models.update_contracts import WhenSet


class _Request(BaseModel):
    title: str | None = None
    notes: str | None = None


class TestWhenSet:
    def test_a_set_field_is_carried(self):
        when_set = WhenSet(_Request(title="Read"))
        assert when_set("title", "Read") == "Read"

    def test_an_unset_field_is_unset(self):
        when_set = WhenSet(_Request(title="Read"))
        assert when_set("notes", None) is UNSET

    def test_an_explicit_none_is_carried_as_a_clear(self):
        when_set = WhenSet(_Request(notes=None))
        assert when_set("notes", None) is None

    def test_a_name_that_is_no_field_raises(self):
        when_set = WhenSet(_Request(title="Read"))
        with pytest.raises(KeyError, match="'titel'"):
            when_set("titel", "Read")


@pytest.mark.parametrize(
    ("request_class", "body"),
    [
        (TaskUpdateRequest, {"title": "Read"}),
        (GoalUpdateRequest, {"title": "Read"}),
        (HabitUpdateRequest, {"title": "Read"}),
        (EventUpdateRequest, {"title": "Read"}),
        (ChoiceUpdateRequest, {"title": "Read"}),
        (PrincipleUpdateRequest, {"title": "Read"}),
    ],
)
def test_each_to_intent_names_only_its_own_fields(request_class: Any, body: dict[str, Any]):
    """Every name a ``to_intent()`` passes is a field of its request (else ``WhenSet``
    raises), and only the field the caller set reaches the patch."""
    assert request_class(**body).to_intent().to_changes() == {"title": "Read"}
