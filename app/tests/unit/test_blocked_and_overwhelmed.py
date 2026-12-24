"""The context's two state flags, derived where the workload score is.

``is_overwhelmed`` is true when the workload score is at its cap, 1.0. ``is_blocked``
is true when ``blocked_knowledge_uids`` is not empty: a Ku in the context's
prerequisite map, not mastered, has a prerequisite the user has not mastered. The
builder's last step (``_finalize_context``) writes both for the standard build and
the rich build alike; each test runs it over a context of each class.

The last test follows the flags through the Askesis pipeline with a model that is
never called for real: the context-aware branch hands the model a context block
carrying one alert line for each flag.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from core.services.askesis.response_generator import ResponseGenerator
from core.services.user import UserContext
from core.services.user.unified_user_context import RichUserContext
from core.services.user.user_context_builder import UserContextBuilder
from tests.unit.test_askesis_enrollment_gate import _make_processor

BOTH_CLASSES = pytest.mark.parametrize(
    "context_class", [UserContext, RichUserContext], ids=["standard", "rich"]
)


def _finalized(
    context_class: type[UserContext],
    **fields: Any,  # boundary: UserContext keyword fields
) -> UserContext:
    """A context of ``context_class`` holding ``fields``, after the builder's last step."""
    context = context_class(user_uid="user_test", **fields)
    UserContextBuilder(query_executor=MagicMock())._finalize_context(context)
    return context


def _due_today(count: int) -> dict[str, Any]:  # boundary: UserContext keyword fields
    """``count`` open tasks, each due today: each is one item left of today."""
    uids = [f"task.t{n}" for n in range(count)]
    return {"active_task_uids": uids, "today_task_uids": list(uids)}


@BOTH_CLASSES
@pytest.mark.parametrize(
    ("tasks", "minutes", "score", "overwhelmed"),
    [
        (3, 60, 0.75, False),  # one item under the default day's four
        (4, 60, 1.0, True),  # exactly the cap
        (5, 60, 1.0, True),  # past it: the score stays at its cap
        (19, 300, 0.95, False),
        (20, 300, 1.0, True),
        (1, 10, 1.0, True),  # a day shorter than one item counts as one item
        (0, 10, 0.0, False),
        (0, 0, 0.0, False),
    ],
)
def test_overwhelmed_is_the_workload_score_at_its_cap(
    context_class: type[UserContext], tasks: int, minutes: int, score: float, overwhelmed: bool
) -> None:
    context = _finalized(context_class, available_minutes_daily=minutes, **_due_today(tasks))

    assert context.current_workload_score == score
    assert context.is_overwhelmed is overwhelmed
    assert context.is_blocked is False


@BOTH_CLASSES
def test_overwhelmed_counts_what_the_score_counts(context_class: type[UserContext]) -> None:
    """A task due today, an event today and two daily habits pending today fill the
    default day as four tasks due today do."""
    context = _finalized(
        context_class,
        today_event_uids=["event.e"],
        daily_habits=["habit.a", "habit.b"],
        pending_daily_habits=["habit.a", "habit.b"],
        **_due_today(1),
    )

    assert context.current_workload_score == 1.0
    assert context.is_overwhelmed is True


@BOTH_CLASSES
@pytest.mark.parametrize(
    ("prerequisites", "mastered", "blocked"),
    [
        ({}, set(), False),
        ({"ku.t.a": set()}, set(), False),  # a Ku with no prerequisite
        ({"ku.t.a": {"ku.t.b"}}, set(), True),  # the smallest blocked state
        ({"ku.t.a": {"ku.t.b"}}, {"ku.t.b"}, False),
        ({"ku.t.a": {"ku.t.b", "ku.t.c"}}, {"ku.t.b"}, True),  # one of two still unmet
        ({"ku.t.a": {"ku.t.b"}, "ku.t.c": {"ku.t.d"}}, {"ku.t.b"}, True),
        ({"ku.t.a": {"ku.t.b"}, "ku.t.c": {"ku.t.d"}}, {"ku.t.b", "ku.t.d"}, False),
        ({"ku.t.a": {"ku.t.b"}}, {"ku.t.a"}, False),  # mastered without its prerequisite
        ({"ku.t.a": {"ku.t.b"}, "ku.t.c": {"ku.t.d"}}, {"ku.t.a"}, True),  # the other is not
        ({"ku.t.a": {"ku.t.b"}, "ku.t.c": {"ku.t.d"}}, {"ku.t.a", "ku.t.c"}, False),
        ({"ku.t.a": {"ku.t.a"}}, set(), True),  # its own prerequisite
        ({"ku.t.a": {"ku.t.a"}}, {"ku.t.a"}, False),
    ],
)
def test_blocked_is_an_unmastered_ku_with_an_unmastered_prerequisite(
    context_class: type[UserContext],
    prerequisites: dict[str, set[str]],
    mastered: set[str],
    blocked: bool,
) -> None:
    context = _finalized(
        context_class, ku_prerequisites=prerequisites, mastered_knowledge_uids=mastered
    )

    assert context.is_blocked is blocked
    assert context.is_blocked is bool(context.blocked_knowledge_uids)
    assert not context.blocked_knowledge_uids & mastered
    assert context.is_overwhelmed is False


@BOTH_CLASSES
def test_a_blocked_task_does_not_make_the_learner_blocked(
    context_class: type[UserContext],
) -> None:
    """The flag reads knowledge; a task waiting on another task is another fact."""
    fields: dict[str, Any] = {"task_blockers": {"task.t0": ["task.t1"]}}  # boundary: kwargs
    if context_class is RichUserContext:
        fields["blocked_task_uids"] = {"task.t0"}
    context = _finalized(context_class, **fields)

    assert context.is_blocked is False


@BOTH_CLASSES
def test_the_two_flags_are_independent(context_class: type[UserContext]) -> None:
    context = _finalized(context_class, ku_prerequisites={"ku.t.a": {"ku.t.b"}}, **_due_today(4))

    assert (context.is_overwhelmed, context.is_blocked) == (True, True)


@BOTH_CLASSES
def test_the_build_overwrites_a_flag_set_by_hand(context_class: type[UserContext]) -> None:
    idle = _finalized(context_class, is_overwhelmed=True, is_blocked=True)
    assert (idle.is_overwhelmed, idle.is_blocked) == (False, False)

    busy = _finalized(
        context_class,
        is_overwhelmed=False,
        is_blocked=False,
        ku_prerequisites={"ku.t.a": {"ku.t.b"}},
        **_due_today(4),
    )
    assert (busy.is_overwhelmed, busy.is_blocked) == (True, True)


def _alert_lines(block: str) -> list[str]:
    lines = block.splitlines()
    if "--- Alerts ---" not in lines:
        return []
    return [line for line in lines[lines.index("--- Alerts ---") + 1 :] if line]


@pytest.mark.parametrize(
    ("tasks", "prerequisites", "alerts"),
    [
        (3, {}, []),
        (4, {}, ["Workload at daily capacity"]),
        (0, {"ku.t.a": {"ku.t.b"}}, ["Blocked by prerequisites"]),
        (4, {"ku.t.a": {"ku.t.b"}}, ["Blocked by prerequisites", "Workload at daily capacity"]),
        (0, {"ku.t.m": {"ku.t.b"}}, []),
        (4, {"ku.t.m": {"ku.t.b"}}, ["Workload at daily capacity"]),
        (0, {"ku.t.m": {"ku.t.b"}, "ku.t.a": {"ku.t.b"}}, ["Blocked by prerequisites"]),
    ],
    ids=[
        "neither",
        "overwhelmed",
        "blocked",
        "both",
        "mastered_without_its_prerequisite",
        "mastered_without_its_prerequisite_and_overwhelmed",
        "mastered_one_and_blocked_on_another",
    ],
)
async def test_the_alerts_reach_the_model_on_the_context_aware_branch(
    tasks: int, prerequisites: dict[str, set[str]], alerts: list[str]
) -> None:
    """The pipeline's context, as the builder finalized it, is what the model is handed.

    The learner has mastered ``ku.t.m`` and nothing else.
    """
    context = _finalized(
        RichUserContext,
        ku_prerequisites=prerequisites,
        mastered_knowledge_uids={"ku.t.m"},
        current_ps_uids={"ps.t.step"},  # past the enrollment gate
        **_due_today(tasks),
    )
    processor, llm = _make_processor(context)
    processor.response_generator = ResponseGenerator()

    result = await processor.answer_user_question("user_test", "What should I do next?")

    assert result.is_ok, result
    assert result.value["answer"] == "A real answer."
    llm.generate_context_aware_answer.assert_awaited_once()
    block = llm.generate_context_aware_answer.await_args.kwargs["user_context"]
    assert f"Current Workload: {context.current_workload_score:.0%}" in block
    assert _alert_lines(block) == alerts
