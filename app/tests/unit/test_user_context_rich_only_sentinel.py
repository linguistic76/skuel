"""
Sentinel Tests for UserContext Rich-Only Fields
================================================

Guards the rich-only fields that are populated exclusively by ``build_rich()``
and silently absent at standard ``build()`` depth:

    - tasks_by_goal
    - habits_by_goal
    - at_risk_habits
    - blocked_task_uids
    - principle_guided_choice_counts
    - principle_choice_satisfaction_avg
    - recent_principle_aligned_choices
    - principle_integration_score  (scalar; no graceful accessor)

Contract enforced here:

1. At standard depth (``UserContext``), every rich-only field defaults to
   ``None`` — not an empty container — so silent no-op reads cannot masquerade
   as legitimate zero state.
2. Accessor methods for rich-only data (``get_tasks_for_goal``,
   ``get_habits_for_goal``, ``get_blocked_tasks``,
   ``get_habits_needing_reinforcement``) raise
   ``RichContextRequiredError`` when called on a standard-depth context.
3. The ``RichUserContext.RICH_ONLY_FIELDS`` ClassVar matches the fields
   we actually store as ``| None``. Drift between the registry and the
   dataclass is a silent-failure hazard.
4. Richness is determined by subtype membership (``RichUserContext``) — no
   ``is_rich_context`` flag field exists, and neither a constructor argument
   nor a later attribute assignment changes whether a context is rich.
5. A ``RichUserContext`` always provides non-``None`` defaults for every field
   in ``RICH_ONLY_FIELDS``, and accessors return the expected data.
"""

from __future__ import annotations

from dataclasses import fields

import pytest

from core.errors import RichContextRequiredError
from core.services.user.unified_user_context import RichUserContext, UserContext, is_rich

# =============================================================================
# Registry integrity
# =============================================================================


def test_rich_only_fields_registry_matches_expected_set() -> None:
    """The RichUserContext.RICH_ONLY_FIELDS ClassVar is the contract — pin it explicitly."""
    expected = frozenset(
        {
            "tasks_by_goal",
            "habits_by_goal",
            "at_risk_habits",
            "blocked_task_uids",
            "principle_guided_choice_counts",
            "principle_choice_satisfaction_avg",
            "recent_principle_aligned_choices",
            "principle_integration_score",
        }
    )
    assert expected == RichUserContext.RICH_ONLY_FIELDS


# =============================================================================
# Standard depth: None defaults
# =============================================================================


@pytest.fixture
def standard_context() -> UserContext:
    """Minimal standard-depth context — what build() produces."""
    return UserContext(user_uid="user_test", username="testuser")


def test_standard_depth_is_not_rich(standard_context: UserContext) -> None:
    assert is_rich(standard_context) is False
    assert not isinstance(standard_context, RichUserContext)


@pytest.mark.parametrize(
    "field_name",
    [
        "tasks_by_goal",
        "habits_by_goal",
        "at_risk_habits",
        "blocked_task_uids",
        "principle_guided_choice_counts",
        "principle_choice_satisfaction_avg",
        "recent_principle_aligned_choices",
        "principle_integration_score",
    ],
)
def test_rich_only_field_defaults_to_none_at_standard_depth(
    standard_context: UserContext, field_name: str
) -> None:
    """Every rich-only field must be None — not an empty container or a scalar zero."""
    assert getattr(standard_context, field_name) is None


# =============================================================================
# Standard depth: accessors raise
# =============================================================================


def test_get_tasks_for_goal_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_tasks_for_goal("goal:anything")
    assert exc_info.value.operation == "get_tasks_for_goal"


def test_get_habits_for_goal_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_habits_for_goal("goal:anything")
    assert exc_info.value.operation == "get_habits_for_goal"


def test_get_blocked_tasks_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_blocked_tasks()
    assert exc_info.value.operation == "get_blocked_tasks"


def test_get_habits_needing_reinforcement_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_habits_needing_reinforcement()
    assert exc_info.value.operation == "get_habits_needing_reinforcement"


def test_get_principle_guided_choice_counts_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_principle_guided_choice_counts()
    assert exc_info.value.operation == "get_principle_guided_choice_counts"


def test_get_principle_choice_satisfaction_avg_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_principle_choice_satisfaction_avg()
    assert exc_info.value.operation == "get_principle_choice_satisfaction_avg"


def test_get_recent_principle_aligned_choices_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_recent_principle_aligned_choices()
    assert exc_info.value.operation == "get_recent_principle_aligned_choices"


def test_get_principle_integration_score_raises_at_standard_depth(
    standard_context: UserContext,
) -> None:
    """Scalar rich-only accessor: strict-only, no graceful _or_zero variant."""
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_principle_integration_score()
    assert exc_info.value.operation == "get_principle_integration_score"


def test_as_rich_raises_on_standard_context(
    standard_context: UserContext,
) -> None:
    """Internal chokepoint: _as_rich() raises on standard-depth reads."""
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context._as_rich("op")
    assert exc_info.value.operation == "op"


def test_as_rich_returns_self_on_rich_context() -> None:
    """_as_rich() is a guard + cast — runtime identity, not a copy."""
    context = RichUserContext(user_uid="user_test", username="testuser")
    assert context._as_rich("op") is context


# =============================================================================
# Standard depth: graceful accessors return empty containers
# =============================================================================


def test_tasks_by_goal_or_empty_returns_empty_dict_at_standard_depth(
    standard_context: UserContext,
) -> None:
    assert standard_context.tasks_by_goal_or_empty() == {}


def test_habits_by_goal_or_empty_returns_empty_dict_at_standard_depth(
    standard_context: UserContext,
) -> None:
    assert standard_context.habits_by_goal_or_empty() == {}


def test_at_risk_habits_or_empty_returns_empty_list_at_standard_depth(
    standard_context: UserContext,
) -> None:
    assert standard_context.at_risk_habits_or_empty() == []


def test_blocked_task_uids_or_empty_returns_empty_set_at_standard_depth(
    standard_context: UserContext,
) -> None:
    assert standard_context.blocked_task_uids_or_empty() == set()


def test_principle_guided_choice_counts_or_empty_at_standard_depth(
    standard_context: UserContext,
) -> None:
    assert standard_context.principle_guided_choice_counts_or_empty() == {}


def test_principle_choice_satisfaction_avg_or_empty_at_standard_depth(
    standard_context: UserContext,
) -> None:
    assert standard_context.principle_choice_satisfaction_avg_or_empty() == {}


def test_recent_principle_aligned_choices_or_empty_at_standard_depth(
    standard_context: UserContext,
) -> None:
    assert standard_context.recent_principle_aligned_choices_or_empty() == []


# =============================================================================
# Rich depth: accessors succeed
# =============================================================================


@pytest.fixture
def rich_context() -> RichUserContext:
    """Rich-depth context with rich-only fields populated."""
    return RichUserContext(
        user_uid="user_test",
        username="testuser",
        tasks_by_goal={
            "goal:a": ["task:1", "task:2"],
            "goal:b": ["task:3"],
        },
        habits_by_goal={
            "goal:a": ["habit:x"],
            "goal:c": ["habit:y", "habit:z"],
        },
        at_risk_habits=["habit:x", "habit:y"],
        blocked_task_uids={"task:blocked_1", "task:blocked_2"},
        principle_guided_choice_counts={"principle:minimalism": 3},
        principle_choice_satisfaction_avg={"principle:minimalism": 0.8},
        recent_principle_aligned_choices=["choice:1", "choice:2"],
        principle_integration_score=0.75,
    )


def test_rich_context_is_rich(rich_context: RichUserContext) -> None:
    assert is_rich(rich_context) is True
    assert isinstance(rich_context, RichUserContext)


def test_get_tasks_for_goal_at_rich_depth(rich_context: RichUserContext) -> None:
    assert rich_context.get_tasks_for_goal("goal:a") == ["task:1", "task:2"]
    assert rich_context.get_tasks_for_goal("goal:missing") == []


def test_get_habits_for_goal_at_rich_depth(rich_context: RichUserContext) -> None:
    assert rich_context.get_habits_for_goal("goal:c") == ["habit:y", "habit:z"]
    assert rich_context.get_habits_for_goal("goal:missing") == []


def test_get_blocked_tasks_at_rich_depth(rich_context: RichUserContext) -> None:
    assert rich_context.get_blocked_tasks() == {"task:blocked_1", "task:blocked_2"}


def test_get_habits_needing_reinforcement_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.get_habits_needing_reinforcement() == ["habit:x", "habit:y"]


def test_get_principle_guided_choice_counts_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.get_principle_guided_choice_counts() == {"principle:minimalism": 3}


def test_get_principle_choice_satisfaction_avg_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.get_principle_choice_satisfaction_avg() == {"principle:minimalism": 0.8}
    assert rich_context.principle_choice_satisfaction_avg_or_empty() == {
        "principle:minimalism": 0.8
    }


def test_get_recent_principle_aligned_choices_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.get_recent_principle_aligned_choices() == ["choice:1", "choice:2"]


def test_get_principle_integration_score_at_rich_depth(rich_context: RichUserContext) -> None:
    assert rich_context.get_principle_integration_score() == 0.75


def test_tasks_by_goal_or_empty_returns_populated_dict_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.tasks_by_goal_or_empty() == {
        "goal:a": ["task:1", "task:2"],
        "goal:b": ["task:3"],
    }


def test_habits_by_goal_or_empty_returns_populated_dict_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.habits_by_goal_or_empty() == {
        "goal:a": ["habit:x"],
        "goal:c": ["habit:y", "habit:z"],
    }


def test_at_risk_habits_or_empty_returns_populated_list_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.at_risk_habits_or_empty() == ["habit:x", "habit:y"]


def test_blocked_task_uids_or_empty_returns_populated_set_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.blocked_task_uids_or_empty() == {"task:blocked_1", "task:blocked_2"}


def test_principle_guided_choice_counts_or_empty_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.principle_guided_choice_counts_or_empty() == {"principle:minimalism": 3}


def test_recent_principle_aligned_choices_or_empty_at_rich_depth(
    rich_context: RichUserContext,
) -> None:
    assert rich_context.recent_principle_aligned_choices_or_empty() == ["choice:1", "choice:2"]


# =============================================================================
# Error message quality
# =============================================================================


def test_rich_context_error_names_operation(standard_context: UserContext) -> None:
    """The error should identify which operation was attempted."""
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_blocked_tasks()
    assert "get_blocked_tasks" in str(exc_info.value)
    assert "build_rich" in str(exc_info.value)


# =============================================================================
# Subtype-driven richness invariants
# =============================================================================


def test_is_rich_context_is_not_a_dataclass_field() -> None:
    """Neither UserContext nor RichUserContext declares an is_rich_context field."""
    assert "is_rich_context" not in {f.name for f in fields(UserContext)}
    assert "is_rich_context" not in {f.name for f in fields(RichUserContext)}


def test_constructor_rejects_is_rich_context_kwarg() -> None:
    """Passing is_rich_context to either constructor raises TypeError."""
    with pytest.raises(TypeError):
        UserContext(user_uid="user_test", is_rich_context=True)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        RichUserContext(user_uid="user_test", is_rich_context=False)  # type: ignore[call-arg]


def test_later_assignment_does_not_make_standard_context_rich(
    standard_context: UserContext,
) -> None:
    """Assigning is_rich_context=True on a standard context does not spoof richness."""
    standard_context.is_rich_context = True  # type: ignore[attr-defined]

    assert is_rich(standard_context) is False
    with pytest.raises(RichContextRequiredError) as exc_info:
        standard_context.get_tasks_for_goal("goal:a")
    assert exc_info.value.operation == "get_tasks_for_goal"


def test_later_assignment_does_not_demote_rich_context(
    rich_context: RichUserContext,
) -> None:
    """Assigning is_rich_context=False on a RichUserContext does not revoke richness."""
    rich_context.is_rich_context = False  # type: ignore[attr-defined]

    assert is_rich(rich_context) is True
    assert rich_context.get_tasks_for_goal("goal:a") == ["task:1", "task:2"]


@pytest.mark.parametrize("field_name", sorted(RichUserContext.RICH_ONLY_FIELDS))
def test_rich_context_provides_default_rich_only_fields(field_name: str) -> None:
    """A default RichUserContext populates every RICH_ONLY_FIELDS slot with a non-None value."""
    context = RichUserContext(user_uid="user_test")
    assert getattr(context, field_name) is not None
