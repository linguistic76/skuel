"""Completion stamping at the six Activity update chokepoints (ADR-087 arc).

Three layers, matching how the stamp actually reaches the graph:

1. **The verdict helpers** (``is_completion_transition`` / ``is_reopen_transition``) —
   transition gating both ways, against the prior the write hands back. The builder that
   turns those rules into a ``StatusWriteGuard``, and the status-target legality check
   that turns ``EntityType.valid_statuses()`` from documentation into enforcement, are
   pinned in ``tests/unit/test_status_transition_guard.py``.
2. **The six chokepoints** — wiring tests assert the CALLER: each real
   ``update_<domain>`` core method is driven with a typed intent against a
   mocked backend. Five of them (Task, Goal, Habit, Event, Choice) state their
   rules as write-time CONDITIONS since ADR-087, so the assertion is on the
   ``StatusWriteGuard`` the service built — and, via the recorder, on what that
   guard would actually merge for a given prior. Principle resolves its legality-only
   check in Python — ``validate_status_target``, the one rule that seam has — and is
   asserted on ``backend.update``.
   Posting ``status=completed`` lands a stamp; re-posting doesn't re-date;
   reopening clears; Principle's illegal ``completed`` is refused at the seam.
   Each domain also has a test that its ``_validate_update`` rules still FIRE:
   moving these chokepoints off ``CrudOperationsMixin.update`` took the hook off
   the path, so the explicit call is now the only thing keeping them alive.
   (Route → facade-intent wiring is pinned separately in
   ``tests/unit/adapters/test_*_api_routes.py``.)
3. **The bypass doors** — ``complete_tasks_bulk`` stamps per
   row (its gate is a write-time condition since ADR-087, like the Tasks
   chokepoint's); the DSL ``[x]`` create door parses the obsidian-tasks ``✅ date``
   into ``completion_date`` (falling back to today via the create-request default).
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, Mock

import pytest

from core.events.base import BaseEvent
from core.events.calendar_event_events import CalendarEventCompleted
from core.events.goal_events import GoalAchieved, GoalReopened
from core.models.choice.choice import Choice
from core.models.choice.choice_option import ChoiceOption
from core.models.choice.choice_update_intent import ChoiceUpdateIntent
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.goal_enums import MeasurementType
from core.models.event.event import Event
from core.models.event.event_update_intent import EventUpdateIntent
from core.models.goal.goal import Goal
from core.models.goal.goal_update_intent import GoalUpdateIntent
from core.models.habit.habit import Habit
from core.models.habit.habit_update_intent import HabitUpdateIntent
from core.models.principle.principle import Principle
from core.models.principle.principle_update_intent import PrincipleUpdateIntent
from core.models.task.task import Task
from core.models.task.task_request import TaskCreateRequest, TaskUpdateRequest
from core.models.task.task_update_intent import TaskUpdateIntent
from core.services.completion_stamp import (
    is_completion_transition,
    is_reopen_transition,
    status_transition_guard,
)
from core.services.events.events_core_service import EventsCoreService
from core.utils.result_simplified import ErrorCategory, Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.status_guarded_backend import (
    StatusGuardedWriteRecorder,
    guarded_backend,
    guarded_rows_backend,
    resolve_merged_patch,
)

if TYPE_CHECKING:
    from core.services.choices.choices_core_service import ChoicesCoreService
    from core.services.goals.goals_core_service import GoalsCoreService
    from core.services.habits.habits_core_service import HabitsCoreService

USER = "user_stamp"
_TWO_OPTIONS = (ChoiceOption(uid="option_a", title="A"), ChoiceOption(uid="option_b", title="B"))


class _CapturingBus:
    """Records what a chokepoint publishes; ``publish_async`` is the whole contract.

    ``of`` narrows to the subtype asked for, so a test that reads a field off the
    result is type-checked against the event it actually selected.
    """

    def __init__(self) -> None:
        self.events: list[BaseEvent] = []

    async def publish_async(self, event: BaseEvent) -> None:
        self.events.append(event)

    def of[E: BaseEvent](self, event_type: type[E]) -> list[E]:
        return [event for event in self.events if isinstance(event, event_type)]


# ============================================================================
# 1. THE VERDICT HELPERS
# ============================================================================


class TestIsCompletionTransition:
    def test_true_only_on_the_transition(self):
        assert is_completion_transition(EntityStatus.ACTIVE, {"status": "completed"})
        assert is_completion_transition("active", {"status": "completed"})
        assert not is_completion_transition(EntityStatus.COMPLETED, {"status": "completed"})
        assert not is_completion_transition(EntityStatus.ACTIVE, {"status": "paused"})
        assert not is_completion_transition(EntityStatus.ACTIVE, {"title": "x"})


class TestIsReopenTransition:
    """The mirror gate — what publishes ``TaskReopened`` (PR-6 of the arc)."""

    def test_true_only_on_the_transition_out(self):
        assert is_reopen_transition(EntityStatus.COMPLETED, {"status": "active"})
        assert is_reopen_transition("completed", {"status": "scheduled"})
        assert not is_reopen_transition(EntityStatus.COMPLETED, {"status": "completed"})
        assert not is_reopen_transition(EntityStatus.ACTIVE, {"status": "paused"})
        assert not is_reopen_transition(EntityStatus.COMPLETED, {"title": "x"})
        assert not is_reopen_transition(None, {"status": "active"})

    def test_an_unrecognized_target_is_not_a_reopen(self):
        """It is a validation failure in ``status_transition_guard``, and the two must
        agree — otherwise a garbage status would publish a reopen that the write itself
        refuses."""
        assert not is_reopen_transition(EntityStatus.COMPLETED, {"status": "not_a_status"})
        assert status_transition_guard(
            EntityType.TASK, {"status": "not_a_status"}, zone=current_zone()
        ).is_error

    def test_the_gate_agrees_with_the_stamp_clear(self):
        """Whenever this says reopen, the write clears the stamp, and vice versa.

        Swept over every legal Task status so a new enum member cannot split the two
        apart unnoticed. The clear is resolved from the GUARD the same way the Cypher
        resolves it, so this compares the two things that actually ship.
        """
        for old_status in (EntityStatus.COMPLETED, EntityStatus.ACTIVE):
            for new_status in sorted(s.value for s in EntityType.TASK.valid_statuses()):
                changes = {"status": new_status}
                guard = status_transition_guard(EntityType.TASK, changes, zone=current_zone())
                assert guard.is_ok
                merged = resolve_merged_patch(old_status.value, {}, guard.value)
                clears = merged.get("completion_date", "absent") is None
                assert clears is is_reopen_transition(old_status, changes)


# ============================================================================
# 2. THE SIX CHOKEPOINTS — wiring tests assert the caller
# ============================================================================


def _mock_backend(current, updated):
    """Backend mock: ``get`` returns the current model, ``update`` the updated one."""
    backend = Mock()
    backend.get = AsyncMock(return_value=Result.ok(current))
    backend.update = AsyncMock(return_value=Result.ok(updated))
    return backend


def _written_changes(backend) -> dict:
    (_uid, changes) = backend.update.await_args.args
    return changes


@pytest.mark.asyncio
class TestTasksChokepoint:
    """Tasks states its stamp rules as write-time CONDITIONS now (ADR-087).

    The other five chokepoints below still resolve the patch in Python from a prior
    read beforehand; Tasks hands the condition to the write, which evaluates it
    against the status it captures under the node's lock. So the assertions here are
    on the guard the service built — plus, via the recorder, on what that guard would
    actually merge. That the database honours the condition is pinned against a real
    Neo4j in ``tests/integration/test_status_guarded_update.py``.
    """

    def _service(self, current_status: EntityStatus):
        from core.services.tasks.tasks_core_service import TasksCoreService

        current = Task(uid="task_1", user_uid=USER, title="t", status=current_status)
        updated = Task(uid="task_1", user_uid=USER, title="t", status=EntityStatus.COMPLETED)
        backend, recorder = guarded_backend(current, updated)
        return TasksCoreService(backend=backend), backend, recorder

    async def test_completing_stamps_completion_date(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_task("task_1", TaskUpdateIntent(status="completed"))
        assert result.is_ok
        # The stamp is offered CONDITIONALLY — only if the prior was not already
        # completed. That condition is what stops a re-post re-dating.
        assert recorder.last_guard.patch_if_prior_not_in == (
            frozenset({"completed"}),
            {"completion_date": today_in(current_zone())},
        )
        assert recorder.merged_patch()["completion_date"] == today_in(current_zone())

    async def test_reposting_completed_does_not_restamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_task("task_1", TaskUpdateIntent(status="completed"))
        assert result.is_ok
        # Same guard as above — the prior is what declines it.
        assert "completion_date" not in recorder.merged_patch()

    async def test_reopen_clears_the_stamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_task("task_1", TaskUpdateIntent(status="active"))
        assert result.is_ok
        assert recorder.last_guard.patch_if_prior_in == (
            frozenset({"completed"}),
            {"completion_date": None},
        )
        assert recorder.merged_patch()["completion_date"] is None

    async def test_a_caller_supplied_stamp_keeps_authority(self):
        """An update that carries the field itself gets no patches at all — the
        same authority rule the Python-side helper enforces."""
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        explicit = date(2026, 1, 1)
        result = await service.update_task(
            "task_1", TaskUpdateIntent(status="completed", completion_date=explicit)
        )
        assert result.is_ok
        assert recorder.last_guard.has_patches() is False
        assert recorder.merged_patch()["completion_date"] == explicit

    async def test_illegal_status_is_refused_before_the_write(self):
        service, backend, _recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_task("task_1", TaskUpdateIntent(status="archived"))
        assert result.is_error
        backend.update_with_status_guard.assert_not_awaited()

    async def test_a_status_write_no_longer_pre_reads_at_all(self):
        """The read whose failure used to be able to re-date a stamp is GONE: the
        prior now rides back on the write. What was defended by failing fast on a
        transient read error is defended by construction (ADR-087)."""
        service, backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_task("task_1", TaskUpdateIntent(status="completed"))
        assert result.is_ok
        backend.get.assert_not_awaited()
        assert recorder.calls[-1][2].has_patches() is True

    async def test_a_bare_stamp_on_an_open_task_is_refused(self):
        """The half the guard cannot judge from the patch (ADR-087).

        ``{"completion_date": …}`` with no status resolves against whatever the node
        holds, so the claim travels as the prior the write requires and comes back
        ``applied=False`` — which this seam owes the caller as a message.
        """
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_task(
            "task_1", TaskUpdateIntent(completion_date=date(2026, 3, 4))
        )
        assert result.is_error
        assert recorder.last_guard.refuse_unless_prior_in == frozenset({"completed"})
        assert "completion_date can only be set on a completed task" in (
            result.expect_error().message
        )
        assert "'active'" in result.expect_error().message

    async def test_a_bare_stamp_on_a_completed_task_re_dates_it(self):
        """The shape the gate exists to preserve: correcting the date of a task that
        IS completed needs no status in the patch."""
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_task(
            "task_1", TaskUpdateIntent(completion_date=date(2026, 3, 4))
        )
        assert result.is_ok
        assert recorder.merged_patch()["completion_date"] == date(2026, 3, 4)

    async def test_a_failed_priority_read_still_fails_the_update(self):
        """The advisory read survives for the overdue-priority rule, and a
        transient failure there must not be read as "no rule applies"."""
        from core.utils.result_simplified import Errors

        service, backend, _recorder = self._service(EntityStatus.ACTIVE)
        backend.get = AsyncMock(
            return_value=Result.fail(Errors.database("get", "transient read failure"))
        )
        result = await service.update_task("task_1", TaskUpdateIntent(priority="high"))
        assert result.is_error
        backend.update_with_status_guard.assert_not_awaited()


@pytest.mark.asyncio
class TestGoalsChokepoint:
    """Goals states its stamp rules — and the reopen progress reset — as write-time
    CONDITIONS (ADR-087 PR-3). Both condition on the same prior ("was it completed?"),
    so they merge into one patch the write picks or declines as a unit.
    """

    def _service(
        self, current_status: EntityStatus, **current_fields: Any
    ) -> tuple[GoalsCoreService, Mock, StatusGuardedWriteRecorder[Goal]]:
        from core.services.goals.goals_core_service import GoalsCoreService

        current = Goal(
            uid="goal_1", user_uid=USER, title="g", status=current_status, **current_fields
        )
        updated = Goal(uid="goal_1", user_uid=USER, title="g", status=EntityStatus.COMPLETED)
        backend, recorder = guarded_backend(current, updated)
        return GoalsCoreService(backend=backend), backend, recorder

    async def test_completing_stamps_achieved_date(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="completed"))
        assert result.is_ok
        assert recorder.last_guard.patch_if_prior_not_in == (
            frozenset({"completed"}),
            {"achieved_date": today_in(current_zone())},
        )
        assert recorder.merged_patch()["achieved_date"] == today_in(current_zone())

    async def test_reposting_completed_does_not_restamp(self):
        # Achievement immutability dropped (ruled 2026-08-22): completed goals
        # are editable like completed tasks, and the transition gate carries the
        # no-re-dating guarantee instead of the old blanket refusal.
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="completed"))
        assert result.is_ok
        assert "achieved_date" not in recorder.merged_patch()

    async def test_reopen_clears_the_stamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="active"))
        assert result.is_ok
        assert recorder.merged_patch()["achieved_date"] is None

    async def test_a_bare_stamp_on_an_open_goal_is_refused(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_goal(
            "goal_1", GoalUpdateIntent(achieved_date=date(2026, 3, 4))
        )
        assert result.is_error
        assert recorder.last_guard.refuse_unless_prior_in == frozenset({"completed"})
        assert "achieved_date can only be set on a completed goal" in (
            result.expect_error().message
        )

    async def test_a_bare_stamp_on_an_achieved_goal_re_dates_it(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_goal(
            "goal_1", GoalUpdateIntent(achieved_date=date(2026, 3, 4))
        )
        assert result.is_ok
        assert recorder.merged_patch()["achieved_date"] == date(2026, 3, 4)

    async def test_reopen_resets_progress_percentage(self):
        # Without the reset a reopened goal stays a "100% complete" ACTIVE goal —
        # misread by progress consumers, and instantly re-achieved by the next
        # contribution increment. The reset rides the SAME prior-conditional patch
        # as the stamp clear, so an open goal is never zeroed by it.
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="active"))
        assert result.is_ok
        statuses, reset = recorder.last_guard.patch_if_prior_in
        assert statuses == frozenset({"completed"})
        # The reset is a progress write, so it carries the progress stamp and the
        # history entry the report counts from, too.
        assert reset["achieved_date"] is None
        assert reset["progress_percentage"] == 0.0
        assert isinstance(reset["last_progress_update"], datetime)
        history = cast("list[dict[str, Any]]", reset["progress_history"])
        assert history[-1]["progress_percentage"] == 0.0
        assert set(reset) == {
            "achieved_date",
            "progress_percentage",
            "last_progress_update",
            "progress_history",
        }
        assert recorder.merged_patch()["progress_percentage"] == 0.0

    @pytest.mark.parametrize(
        "measurement",
        [
            MeasurementType.TASK_BASED,
            MeasurementType.HABIT_BASED,
            MeasurementType.MILESTONE,
            MeasurementType.NUMERIC,
        ],
    )
    async def test_a_reopen_leaves_a_figure_another_writer_owns(self, measurement):
        """The reset would be a second writer beside the tally, the streaks, the
        milestones or ``current_value``: 0% beside a measure that says otherwise. The
        stamp still clears; the figure is left to ``GoalReopened``'s subscriber."""
        service, _backend, recorder = self._service(
            EntityStatus.COMPLETED, measurement_type=measurement
        )
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="active"))
        assert result.is_ok
        merged = recorder.merged_patch()
        assert merged["achieved_date"] is None
        assert "progress_percentage" not in merged
        assert "progress_history" not in merged

    @pytest.mark.parametrize(
        "measurement",
        [
            None,
            MeasurementType.PERCENTAGE,
            MeasurementType.BINARY,
            MeasurementType.KNOWLEDGE_BASED,
            MeasurementType.MIXED,
        ],
    )
    async def test_a_reopen_resets_a_figure_that_is_the_whole_measure(self, measurement):
        service, _backend, recorder = self._service(
            EntityStatus.COMPLETED, measurement_type=measurement
        )
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="active"))
        assert result.is_ok
        assert recorder.merged_patch()["progress_percentage"] == 0.0

    async def test_a_reopen_that_changes_the_type_is_judged_by_the_new_type(self):
        service, _backend, recorder = self._service(
            EntityStatus.COMPLETED, measurement_type=MeasurementType.PERCENTAGE
        )
        intent = GoalUpdateIntent(status="active", measurement_type=MeasurementType.MILESTONE)
        result = await service.update_goal("goal_1", intent)
        assert result.is_ok
        assert "progress_percentage" not in recorder.merged_patch()

    async def test_a_reopen_that_clears_the_type_is_judged_as_a_percentage(self):
        """An explicit null clears the stored type, and a goal with none is measured
        by its percentage: the reset applies (the subscriber has nothing to restore)."""
        service, _backend, recorder = self._service(
            EntityStatus.COMPLETED, measurement_type=MeasurementType.MILESTONE
        )
        intent = GoalUpdateIntent(status="active", measurement_type=None)
        result = await service.update_goal("goal_1", intent)
        assert result.is_ok
        assert recorder.merged_patch()["progress_percentage"] == 0.0

    async def test_a_reopen_answers_the_goal_its_subscriber_left(self):
        """The bus awaits ``GoalReopened``'s subscriber, which rewrites the figure, so the
        update answers the goal as stored after it, not as the status write left it."""
        from core.services.goals.goals_core_service import GoalsCoreService

        current = Goal(
            uid="goal_1",
            user_uid=USER,
            title="g",
            status=EntityStatus.COMPLETED,
            measurement_type=MeasurementType.NUMERIC,
            progress_percentage=100.0,
        )
        restored = dataclasses.replace(
            current, status=EntityStatus.ACTIVE, progress_percentage=20.0
        )
        backend, _recorder = guarded_backend(current, current)

        class _RestoringBus(_CapturingBus):
            async def publish_async(self, event: BaseEvent) -> None:
                await super().publish_async(event)
                if isinstance(event, GoalReopened):
                    backend.get.return_value = Result.ok(restored)

        service = GoalsCoreService(backend=backend, event_bus=_RestoringBus())

        result = await service.update_goal("goal_1", GoalUpdateIntent(status="active"))

        assert result.is_ok
        assert result.value.progress_percentage == 20.0

    async def test_an_open_goal_is_not_zeroed_by_the_reopen_reset(self):
        """The reset is conditional, not unconditional: a lateral move between two
        open statuses must leave progress alone. Only the write knows the prior, so
        this is a property of the condition, not of the caller."""
        service, _backend, recorder = self._service(EntityStatus.PAUSED)
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="active"))
        assert result.is_ok
        assert "progress_percentage" not in recorder.merged_patch()

    async def test_reopen_caller_progress_keeps_authority(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        intent = GoalUpdateIntent(status="active", progress_percentage=42.0)
        result = await service.update_goal("goal_1", intent)
        assert result.is_ok
        assert recorder.merged_patch()["progress_percentage"] == 42.0

    async def test_a_reopen_carrying_its_own_stamp_still_resets_progress(self):
        """The trap in the migration. An intent that supplies ``achieved_date`` keeps
        authority over the STAMP, which makes ``status_transition_guard`` return a guard
        with NO patches at all — so a reset that merely EXTENDED the existing reopen
        patch would silently vanish for exactly these intents. The authority rule is
        about the stamp field; it says nothing about progress.

        The vehicle is an explicit CLEAR, the only stamp a reopen may carry: a
        non-null one is refused outright as a stranded stamp. The claim under test is
        authority over the stamp not buying silence over progress.
        """
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        intent = GoalUpdateIntent(status="active", achieved_date=None)
        result = await service.update_goal("goal_1", intent)
        assert result.is_ok
        statuses, reset = recorder.last_guard.patch_if_prior_in
        assert statuses == frozenset({"completed"})
        assert reset["progress_percentage"] == 0.0
        assert isinstance(reset["last_progress_update"], datetime)
        assert set(reset) == {"progress_percentage", "last_progress_update", "progress_history"}
        merged = recorder.merged_patch()
        assert merged["progress_percentage"] == 0.0
        assert merged["achieved_date"] is None, "the caller's clear kept authority"

    async def test_a_reopen_carrying_a_non_null_stamp_is_refused(self):
        """The invariant reaches the Goals chokepoint too, not just Tasks.

        Without it the guard stood down on the stamp field and the reopen clear never
        fired, leaving a goal in ``active`` still holding an ``achieved_date``.
        """
        service, _backend, _recorder = self._service(EntityStatus.COMPLETED)
        intent = GoalUpdateIntent(status="active", achieved_date=date(2026, 1, 1))
        result = await service.update_goal("goal_1", intent)
        assert result.is_error
        assert "achieved_date requires status=completed" in result.expect_error().message

    async def test_activate_goal_reopens_a_completed_goal(self):
        # The live reopen door: POST /api/goals/{uid}/status → set_status →
        # activate_goal.
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.activate_goal("goal_1")
        assert result.is_ok
        merged = recorder.merged_patch()
        assert merged["status"] == EntityStatus.ACTIVE.value
        assert merged["achieved_date"] is None
        assert merged["progress_percentage"] == 0.0

    @pytest.mark.parametrize(
        ("prior", "intent", "announced"),
        [
            (EntityStatus.COMPLETED, GoalUpdateIntent(status="active"), True),
            (EntityStatus.COMPLETED, GoalUpdateIntent(status="paused"), True),
            # A reopen carrying its own figure is still a reopen.
            (
                EntityStatus.COMPLETED,
                GoalUpdateIntent(status="active", progress_percentage=42.0),
                True,
            ),
            # Out of completed to a terminal status keeps the figure: not a reopen.
            (EntityStatus.COMPLETED, GoalUpdateIntent(status="archived"), False),
            (EntityStatus.COMPLETED, GoalUpdateIntent(status="cancelled"), False),
            # Nothing left completed.
            (EntityStatus.PAUSED, GoalUpdateIntent(status="active"), False),
            (EntityStatus.COMPLETED, GoalUpdateIntent(title="renamed"), False),
        ],
    )
    async def test_goal_reopened_is_published_on_a_return_to_a_working_status(
        self, prior, intent, announced
    ):
        from core.services.goals.goals_core_service import GoalsCoreService

        current = Goal(uid="goal_1", user_uid=USER, title="g", status=prior)
        backend, _recorder = guarded_backend(current, current)
        bus = _CapturingBus()
        service = GoalsCoreService(backend=backend, event_bus=bus)

        result = await service.update_goal("goal_1", intent)

        assert result.is_ok
        reopened = bus.of(GoalReopened)
        assert len(reopened) == (1 if announced else 0)
        if announced:
            assert (reopened[0].goal_uid, reopened[0].user_uid) == ("goal_1", USER)

    async def test_archive_goal_archives_a_completed_goal(self):
        # A terminal target is not a reopen: the historical 100% progress
        # stays (only the stamp obeys the non-null-exactly-when-completed
        # invariant).
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.archive_goal("goal_1")
        assert result.is_ok
        merged = recorder.merged_patch()
        assert merged["status"] == EntityStatus.ARCHIVED.value
        assert "progress_percentage" not in merged

    async def test_cancel_transition_on_a_completed_goal_reaches_the_write(self):
        # The facade's cancel_goal delegates here after its active-tasks guard
        # (which is status-agnostic).
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="cancelled"))
        assert result.is_ok
        merged = recorder.merged_patch()
        assert merged["status"] == EntityStatus.CANCELLED.value
        assert merged["achieved_date"] is None

    async def test_complete_goal_transition_stamps_today(self):
        # complete_goal's default path carries no achieved_date — the stamp
        # comes from the transition condition at the chokepoint.
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.complete_goal("goal_1")
        assert result.is_ok
        assert recorder.merged_patch()["achieved_date"] == today_in(current_zone())

    async def test_complete_goal_on_an_already_completed_goal_does_not_redate(self):
        # set_status("completed") on an already-completed goal dispatches here;
        # with the immutability rule gone, a re-posted complete must keep the
        # original achieved_date.
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.complete_goal("goal_1")
        assert result.is_ok
        assert "achieved_date" not in recorder.merged_patch()

    async def test_pause_goal_single_write_carries_status_and_metadata(self):
        # Pause metadata rides the status write, so one Result answers for both
        # (no discarded second write).
        service, backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.pause_goal("goal_1", reason="resting")
        assert result.is_ok
        assert backend.update_with_status_guard.await_count == 1
        merged = recorder.merged_patch()
        assert merged["status"] == EntityStatus.PAUSED.value
        assert merged["metadata"]["pause_reason"] == "resting"

    def _flaky_pre_read_service(
        self,
    ) -> tuple[GoalsCoreService, Mock, StatusGuardedWriteRecorder[Goal]]:
        # Pre-read fails transiently, any later read would succeed — the
        # scenario where a swallowed pre-read error becomes a silent
        # metadata-less "success".
        from core.services.goals.goals_core_service import GoalsCoreService
        from core.utils.result_simplified import Errors

        current = Goal(uid="goal_1", user_uid=USER, title="g", status=EntityStatus.ACTIVE)
        backend, recorder = guarded_backend(current, current)
        backend.get = AsyncMock(
            side_effect=[
                Result.fail(Errors.database("get", "transient read failure")),
                Result.ok(current),
            ]
        )
        return GoalsCoreService(backend=backend), backend, recorder

    async def test_pause_goal_failed_pre_read_fails_the_pause(self):
        service, backend, _recorder = self._flaky_pre_read_service()
        result = await service.pause_goal("goal_1", reason="resting")
        assert result.is_error
        backend.update_with_status_guard.assert_not_awaited()

    async def test_archive_goal_failed_pre_read_fails_the_archive(self):
        service, backend, _recorder = self._flaky_pre_read_service()
        result = await service.archive_goal("goal_1")
        assert result.is_error
        backend.update_with_status_guard.assert_not_awaited()

    async def test_complete_goal_failed_notes_pre_read_fails_the_complete(self):
        service, backend, _recorder = self._flaky_pre_read_service()
        result = await service.complete_goal("goal_1", completion_notes="done")
        assert result.is_error
        backend.update_with_status_guard.assert_not_awaited()

    async def test_explicit_achieved_date_keeps_authority(self):
        # complete_goal's path: the intent already carries achieved_date.
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        intent = GoalUpdateIntent(status="completed", achieved_date=date(2026, 8, 1))
        result = await service.update_goal("goal_1", intent)
        assert result.is_ok
        assert recorder.last_guard.has_patches() is False
        assert recorder.merged_patch()["achieved_date"] == date(2026, 8, 1)

    async def test_a_status_write_no_longer_pre_reads_at_all(self):
        """The read whose failure used to be able to re-date a stamp is GONE for a
        status-only update: the prior rides back on the write."""
        service, backend, _recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_goal("goal_1", GoalUpdateIntent(status="completed"))
        assert result.is_ok
        backend.get.assert_not_awaited()

    async def test_the_date_rule_still_fires_and_still_refuses(self):
        """``_validate_update`` is now called explicitly. The facade routes the generic
        CRUD here, so the inherited hook that used to run it is unreachable — dropping
        the explicit call would kill this rule silently."""
        service, backend, _recorder = self._service(
            EntityStatus.ACTIVE, start_date=date(2026, 6, 1)
        )
        result = await service.update_goal("goal_1", GoalUpdateIntent(target_date=date(2026, 5, 1)))
        assert result.is_error
        assert "after start date" in result.expect_error().message
        backend.update_with_status_guard.assert_not_awaited()

    async def test_the_date_rule_reads_the_goal_it_is_gated_on(self):
        """The rule falls back to the STORED dates when the update supplies only one,
        so the read is gated on the date fields — not, as it once was, on ``status``."""
        service, backend, _recorder = self._service(
            EntityStatus.ACTIVE, start_date=date(2026, 1, 1)
        )
        result = await service.update_goal("goal_1", GoalUpdateIntent(target_date=date(2026, 9, 1)))
        assert result.is_ok
        backend.get.assert_awaited_once()

    async def test_a_failed_date_read_still_fails_the_update(self):
        """A transient failure on the advisory read must not be read as "no rule
        applies"."""
        from core.utils.result_simplified import Errors

        service, backend, _recorder = self._service(EntityStatus.ACTIVE)
        backend.get = AsyncMock(
            return_value=Result.fail(Errors.database("get", "transient read failure"))
        )
        result = await service.update_goal("goal_1", GoalUpdateIntent(target_date=date(2026, 9, 1)))
        assert result.is_error
        backend.update_with_status_guard.assert_not_awaited()

    @pytest.mark.parametrize(
        ("write_prior", "expect_achieved"),
        [(EntityStatus.ACTIVE, True), (EntityStatus.COMPLETED, False)],
    )
    async def test_goal_achieved_follows_the_write_not_a_read(
        self, write_prior: EntityStatus, expect_achieved: bool
    ) -> None:
        """The verdict is sourced from the status the WRITE captured, in both
        directions. A fake driven by ``backend.get`` could only ever agree with the
        read — which is precisely the coupling the primitive removed."""
        from core.services.goals.goals_core_service import GoalsCoreService

        bus = _CapturingBus()
        current = Goal(uid="goal_1", user_uid=USER, title="g", status=write_prior)
        updated = Goal(uid="goal_1", user_uid=USER, title="g", status=EntityStatus.COMPLETED)
        backend, _recorder = guarded_backend(current, updated)
        service = GoalsCoreService(backend=backend, event_bus=bus)

        result = await service.update_goal("goal_1", GoalUpdateIntent(status="completed"))
        assert result.is_ok
        assert bool(bus.of(GoalAchieved)) is expect_achieved


@pytest.mark.asyncio
class TestHabitsChokepoint:
    def _service(
        self, current_status: EntityStatus, **current_fields: Any
    ) -> tuple[HabitsCoreService, Mock, StatusGuardedWriteRecorder[Habit]]:
        from core.services.habits.habits_core_service import HabitsCoreService

        current = Habit(
            uid="habit_1", user_uid=USER, title="h", status=current_status, **current_fields
        )
        updated = Habit(uid="habit_1", user_uid=USER, title="h", status=EntityStatus.COMPLETED)
        backend, recorder = guarded_backend(current, updated)
        return HabitsCoreService(backend=backend), backend, recorder

    async def test_completing_stamps_completed_at(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_habit("habit_1", HabitUpdateIntent(status="completed"))
        assert result.is_ok
        statuses, patch = recorder.last_guard.patch_if_prior_not_in
        assert statuses == frozenset({"completed"})
        assert isinstance(patch["completed_at"], datetime)
        assert isinstance(recorder.merged_patch()["completed_at"], datetime)

    async def test_reposting_completed_does_not_restamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_habit("habit_1", HabitUpdateIntent(status="completed"))
        assert result.is_ok
        assert "completed_at" not in recorder.merged_patch()

    async def test_reopen_clears_the_stamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_habit("habit_1", HabitUpdateIntent(status="active"))
        assert result.is_ok
        assert recorder.merged_patch()["completed_at"] is None

    async def test_no_door_can_hand_this_seam_a_bare_stamp(self):
        """Habit is the one stamping domain with no bare-stamp door: its update intent
        carries no ``completed_at``, so the only writer of that property is the guard's
        own completion patch. The seam still converts ``applied=False`` — that is the
        primitive's contract, and an unread refusal would return the UNCHANGED entity as
        a success — but nothing can currently reach it.

        If ``completed_at`` is added to ``HabitUpdateIntent``, this test fails: that is
        the moment to add the refusal test the other four domains have.
        """
        from core.models.habit.habit_update_intent import HabitUpdateIntent as _Intent

        assert "completed_at" not in {f.name for f in dataclasses.fields(_Intent)}

    async def test_the_streak_rule_still_fires_and_still_refuses(self):
        """Habits was already Shape A — its explicit ``_validate_habit_update`` call
        survives the write swap, and so does the transient ``force_archive`` bypass."""
        service, backend, _recorder = self._service(EntityStatus.ACTIVE, current_streak=9)
        result = await service.update_habit("habit_1", HabitUpdateIntent(status="archived"))
        assert result.is_error
        assert "9-day streak" in result.expect_error().message
        backend.update_with_status_guard.assert_not_awaited()

    async def test_force_archive_still_bypasses_the_streak_rule(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE, current_streak=9)
        result = await service.update_habit(
            "habit_1", HabitUpdateIntent(status="archived"), force_archive=True
        )
        assert result.is_ok
        assert recorder.last_updates["status"] == EntityStatus.ARCHIVED.value
        assert "force_archive" not in recorder.last_updates, (
            "the transient directive must never reach the write"
        )


@pytest.mark.asyncio
class TestEventsChokepoint:
    def _service(
        self, current_status: EntityStatus, event_date: date | None = None
    ) -> tuple[EventsCoreService, Mock, StatusGuardedWriteRecorder[Event]]:
        from core.services.events.events_core_service import EventsCoreService

        # Today's event by default; the past-event tests pass an earlier date.
        current = Event(
            uid="event_1",
            user_uid=USER,
            title="e",
            status=current_status,
            event_date=event_date or today_in(current_zone()),
        )
        updated = Event(
            uid="event_1",
            user_uid=USER,
            title="e",
            status=EntityStatus.COMPLETED,
            event_date=event_date or today_in(current_zone()),
        )
        backend, recorder = guarded_backend(current, updated)
        return EventsCoreService(backend=backend), backend, recorder

    async def test_completing_stamps_completed_at(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_event("event_1", EventUpdateIntent(status="completed"))
        assert result.is_ok
        statuses, patch = recorder.last_guard.patch_if_prior_not_in
        assert statuses == frozenset({"completed"})
        assert isinstance(patch["completed_at"], datetime)
        assert isinstance(recorder.merged_patch()["completed_at"], datetime)

    async def test_reposting_completed_does_not_restamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_event("event_1", EventUpdateIntent(status="completed"))
        assert result.is_ok
        assert "completed_at" not in recorder.merged_patch()

    async def test_reopen_clears_the_stamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED)
        result = await service.update_event("event_1", EventUpdateIntent(status="active"))
        assert result.is_ok
        assert recorder.merged_patch()["completed_at"] is None

    async def test_a_bare_stamp_on_an_open_event_is_refused(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_event(
            "event_1", EventUpdateIntent(completed_at=datetime(2026, 3, 4, 9, 0))
        )
        assert result.is_error
        assert recorder.last_guard.refuse_unless_prior_in == frozenset({"completed"})
        assert "completed_at can only be set on a completed event" in (
            result.expect_error().message
        )

    async def test_past_event_immutability_still_fires_and_still_refuses(self):
        """Events' rule reads ``current.event_date`` and applies to EVERY field of
        EVERY update, which is why this chokepoint's advisory read is unconditional.
        Drop the explicit ``_validate_update`` call and the rule dies silently."""
        service, backend, _recorder = self._service(
            EntityStatus.ACTIVE, event_date=today_in(current_zone()) - timedelta(days=3)
        )
        result = await service.update_event("event_1", EventUpdateIntent(title="rewritten"))
        assert result.is_error
        assert "Cannot modify past events" in result.expect_error().message
        backend.update_with_status_guard.assert_not_awaited()

    async def test_the_retrospective_exception_still_reaches_the_write(self):
        """The rule's escape hatch for a field: a past event may still take new tags."""
        service, _backend, recorder = self._service(
            EntityStatus.ACTIVE, event_date=today_in(current_zone()) - timedelta(days=3)
        )
        result = await service.update_event("event_1", EventUpdateIntent(tags=["afterthought"]))
        assert result.is_ok
        assert recorder.last_updates["tags"] == ["afterthought"]

    async def test_a_past_event_can_still_be_completed(self):
        """A status change is exempt from past-event immutability: completing
        yesterday's event is the ordinary case, and the write stamps ``completed_at``."""
        service, backend, recorder = self._service(
            EntityStatus.ACTIVE, event_date=today_in(current_zone()) - timedelta(days=1)
        )
        result = await service.update_event("event_1", EventUpdateIntent(status="completed"))
        assert result.is_ok, result
        backend.update_with_status_guard.assert_awaited_once()
        assert isinstance(recorder.merged_patch()["completed_at"], datetime)

    async def test_a_status_change_does_not_carry_other_fields_past_the_rule(self):
        """The exemption is per field: a title riding along with the status is refused."""
        service, backend, _recorder = self._service(
            EntityStatus.ACTIVE, event_date=today_in(current_zone()) - timedelta(days=1)
        )
        result = await service.update_event(
            "event_1", EventUpdateIntent(status="completed", title="rewritten")
        )
        assert result.is_error
        assert "Attempted to change: title" in result.expect_error().message
        backend.update_with_status_guard.assert_not_awaited()

    async def test_a_non_status_update_still_reads_for_the_rule(self):
        """Unlike Tasks and Goals, Events cannot narrow its read: a title-only update
        is exactly what past-event immutability exists to refuse."""
        service, backend, _recorder = self._service(EntityStatus.ACTIVE)
        result = await service.update_event("event_1", EventUpdateIntent(title="renamed"))
        assert result.is_ok
        backend.get.assert_awaited_once()

    @pytest.mark.parametrize(
        ("write_prior", "expect_completed_event"),
        [(EntityStatus.ACTIVE, True), (EntityStatus.COMPLETED, False)],
    )
    async def test_the_completion_event_follows_the_write_not_the_read(
        self, write_prior: EntityStatus, expect_completed_event: bool
    ) -> None:
        """The advisory read says ACTIVE either way; the WRITE's prior is what decides.
        Sourcing the verdict from the read would announce a completion another writer
        already made."""
        from core.services.events.events_core_service import EventsCoreService

        bus = _CapturingBus()
        read_shape = Event(
            uid="event_1",
            user_uid=USER,
            title="e",
            status=EntityStatus.ACTIVE,
            event_date=today_in(current_zone()),
        )
        write_prior_shape = Event(
            uid="event_1",
            user_uid=USER,
            title="e",
            status=write_prior,
            event_date=today_in(current_zone()),
        )
        updated = Event(
            uid="event_1",
            user_uid=USER,
            title="e",
            status=EntityStatus.COMPLETED,
            event_date=today_in(current_zone()),
        )
        backend, _recorder = guarded_backend(write_prior_shape, updated)
        backend.get = AsyncMock(return_value=Result.ok(read_shape))
        service = EventsCoreService(backend=backend, event_bus=bus)

        result = await service.update_event("event_1", EventUpdateIntent(status="completed"))
        assert result.is_ok
        assert bool(bus.of(CalendarEventCompleted)) is expect_completed_event


@pytest.mark.asyncio
class TestChoicesChokepoint:
    """``update_choice`` plans its write from the choice held under its lock: decision
    immutability is asked of that choice, the completion stamp is the guard's."""

    def _service(
        self, current_status: EntityStatus, *, decided: bool = False
    ) -> tuple[ChoicesCoreService, Mock, StatusGuardedWriteRecorder[Choice]]:
        from core.services.choices.choices_core_service import ChoicesCoreService

        current = Choice(
            uid="choice_1",
            user_uid=USER,
            title="c",
            status=current_status,
            decided_at=datetime(2026, 3, 1, 9, 0) if decided else None,
        )
        updated = Choice(uid="choice_1", user_uid=USER, title="c", status=EntityStatus.COMPLETED)
        backend, recorder = guarded_backend(current, updated)
        return ChoicesCoreService(backend=backend), backend, recorder

    async def test_completing_stamps_completed_at(self):
        service, _backend, recorder = self._service(EntityStatus.DRAFT)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="completed"))
        assert result.is_ok
        statuses, patch = recorder.last_guard.patch_if_prior_not_in
        assert statuses == frozenset({"completed"})
        assert isinstance(patch["completed_at"], datetime)
        assert isinstance(recorder.merged_patch()["completed_at"], datetime)

    async def test_illegal_status_is_refused_before_the_write(self):
        # PAUSED is canonical but outside Choice's lifecycle.
        service, backend, _recorder = self._service(EntityStatus.DRAFT)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="paused"))
        assert result.is_error
        backend.rewrite_under_lock.assert_not_awaited()
        backend.update_with_status_guard.assert_not_awaited()

    async def test_an_empty_update_is_refused_before_the_write(self):
        service, backend, _recorder = self._service(EntityStatus.DRAFT)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent())
        assert result.is_error
        assert result.expect_error().category is ErrorCategory.VALIDATION
        backend.rewrite_under_lock.assert_not_awaited()

    async def test_a_bare_stamp_on_an_undecided_choice_is_refused(self):
        """Choice is the door that makes this rule's SHAPE load-bearing:
        ``ChoiceUpdateRequest`` exposes ``completed_at`` and no status at all, so a rule
        demanding the status in the same patch would be unsatisfiable here rather than
        strict. Demanding the PRIOR is satisfiable — complete the choice, then date it —
        which is what the message says."""
        service, _backend, recorder = self._service(EntityStatus.DRAFT)
        result = await service.update_choice(
            "choice_1", ChoiceUpdateIntent(completed_at=datetime(2026, 3, 4, 9, 0))
        )
        assert result.is_error
        assert recorder.last_guard.refuse_unless_prior_in == frozenset({"completed"})
        assert "Complete it first" in result.expect_error().message

    async def test_the_bare_stamp_remedy_is_open_to_a_decided_choice(self):
        """ "Complete it first" is a step a decided choice can take: once completed, its
        completion date can be set alone."""
        service, _backend, recorder = self._service(EntityStatus.COMPLETED, decided=True)
        result = await service.update_choice(
            "choice_1", ChoiceUpdateIntent(completed_at=datetime(2026, 3, 4, 9, 0))
        )
        assert result.is_ok, result
        assert recorder.last_updates["completed_at"] == datetime(2026, 3, 4, 9, 0)

    @pytest.mark.parametrize("prior", [EntityStatus.ACTIVE, EntityStatus.ARCHIVED])
    async def test_a_decided_choice_is_completed_and_stamped(self, prior: EntityStatus):
        service, _backend, recorder = self._service(prior, decided=True)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="completed"))
        assert result.is_ok, result
        assert recorder.last_updates["status"] == "completed"
        assert isinstance(recorder.merged_patch()["completed_at"], datetime)

    async def test_a_decided_choice_is_archived(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE, decided=True)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="archived"))
        assert result.is_ok, result
        assert recorder.last_updates["status"] == "archived"

    async def test_reopening_a_completed_decided_choice_clears_the_stamp(self):
        service, _backend, recorder = self._service(EntityStatus.COMPLETED, decided=True)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="active"))
        assert result.is_ok, result
        assert recorder.merged_patch()["completed_at"] is None

    @pytest.mark.parametrize(
        "prior", [EntityStatus.ACTIVE, EntityStatus.COMPLETED, EntityStatus.ARCHIVED]
    )
    async def test_a_decided_choice_never_goes_back_to_draft(self, prior: EntityStatus):
        """Whatever its status, a choice with a decision recorded keeps it: an archived
        decided choice reads as decided too, which a rule on the status alone missed."""
        service, backend, recorder = self._service(prior, decided=True)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="draft"))
        assert result.is_error
        assert "cannot go back to draft" in result.expect_error().message
        assert "Decisions are historical records" in result.expect_error().message
        assert recorder.calls == [], "a refusal writes nothing"
        backend.get.assert_not_awaited()

    @pytest.mark.parametrize("prior", [EntityStatus.COMPLETED, EntityStatus.ACTIVE])
    async def test_a_choice_closed_with_no_decision_reopens_as_a_draft(self, prior: EntityStatus):
        """No decision is recorded, so draft is where it was: its options open again."""
        service, _backend, recorder = self._service(prior)
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="draft"))
        assert result.is_ok, result
        assert recorder.last_updates["status"] == "draft"

    @pytest.mark.parametrize(
        ("prior", "decided"),
        [
            (EntityStatus.ACTIVE, True),
            (EntityStatus.COMPLETED, True),
            (EntityStatus.ARCHIVED, True),
            (EntityStatus.ACTIVE, False),
        ],
        ids=["active-decided", "completed-decided", "archived-decided", "active"],
    )
    async def test_the_type_of_a_decided_choice_is_frozen(self, prior: EntityStatus, decided: bool):
        """Frozen with the options (``Choice.options_open``), and with the status beside it."""
        service, _backend, recorder = self._service(prior, decided=decided)
        result = await service.update_choice(
            "choice_1", ChoiceUpdateIntent(choice_type="reversible", status="completed")
        )
        assert result.is_error
        assert "Cannot change the type of a decided choice" in result.expect_error().message
        assert recorder.calls == []

    async def test_the_type_of_a_draft_still_changes(self):
        service, _backend, recorder = self._service(EntityStatus.DRAFT)
        result = await service.update_choice(
            "choice_1", ChoiceUpdateIntent(choice_type="reversible")
        )
        assert result.is_ok, result
        assert recorder.last_updates["choice_type"] == "reversible"

    async def test_immutability_outranks_the_stamp_gate_when_both_refuse(self):
        """A type edit carrying a bare stamp, on a decided choice that is not completed:
        the plan refuses it before the write, so the broader refusal is the one voiced
        and the stamp gate is never reached."""
        service, _backend, recorder = self._service(EntityStatus.ACTIVE, decided=True)
        result = await service.update_choice(
            "choice_1",
            ChoiceUpdateIntent(choice_type="reversible", completed_at=datetime(2026, 3, 4, 9, 0)),
        )
        assert result.is_error
        assert "Decisions are historical records" in result.expect_error().message
        assert recorder.calls == []

    async def test_a_non_critical_edit_of_a_decided_choice_still_writes(self):
        service, _backend, recorder = self._service(EntityStatus.ACTIVE, decided=True)
        result = await service.update_choice(
            "choice_1", ChoiceUpdateIntent(description="hindsight")
        )
        assert result.is_ok
        assert recorder.last_guard.refuse_if_prior_in == frozenset(), (
            "an edit that touches no decision field must not be gated on the prior"
        )
        assert recorder.last_updates["description"] == "hindsight"

    async def test_the_rule_reads_the_locked_choice_not_an_earlier_read(self):
        """The race the lock closes: ``make_decision`` writes past this method, so a read
        taken before the write can show a draft the write finds decided. The rule is
        asked of the locked choice, and no earlier read is taken."""
        service, backend, recorder = self._service(EntityStatus.ACTIVE, decided=True)
        backend.get = AsyncMock(
            return_value=Result.ok(
                Choice(uid="choice_1", user_uid=USER, title="c", status=EntityStatus.DRAFT)
            )
        )
        result = await service.update_choice("choice_1", ChoiceUpdateIntent(status="draft"))
        assert result.is_error
        assert "cannot go back to draft" in result.expect_error().message
        assert recorder.calls == []
        backend.get.assert_not_awaited()


@pytest.mark.asyncio
class TestPrinciplesChokepoint:
    def _service(self, current_status: EntityStatus):
        from core.services.principles.principles_core_service import PrinciplesCoreService

        current = Principle(uid="principle_1", user_uid=USER, title="p", status=current_status)
        updated = Principle(
            uid="principle_1", user_uid=USER, title="p", status=EntityStatus.ARCHIVED
        )
        backend = _mock_backend(current, updated)
        return PrinciplesCoreService(backend=backend), backend

    async def test_illegal_completed_write_is_refused(self):
        # The bug this fixes: POST /api/principles/{uid}/status happily wrote
        # an illegal `completed` — nothing enforced the transition map.
        service, backend = self._service(EntityStatus.ACTIVE)
        result = await service.update_principle(
            "principle_1", PrincipleUpdateIntent(status="completed")
        )
        assert result.is_error
        backend.update.assert_not_awaited()

    async def test_legal_status_writes_with_no_stamp(self):
        service, backend = self._service(EntityStatus.ACTIVE)
        result = await service.update_principle(
            "principle_1", PrincipleUpdateIntent(status="archived")
        )
        assert result.is_ok
        changes = _written_changes(backend)
        assert changes["status"] == "archived"
        assert "completed_at" not in changes


# ============================================================================
# 3. BYPASS DOORS FIXED IN THIS PASS
# ============================================================================


@pytest.mark.asyncio
class TestCompleteTasksBulk:
    async def test_bulk_complete_stamps_only_the_transitioning_rows(self):
        # A bulk list may contain already-completed tasks (retry, mixed
        # selection) — their original completion_date must survive (Codex P2 on
        # #1123: unconditional stamping is the re-dating bug in miniature). Since
        # ADR-087 the row's OWN write decides that, from the status it captured
        # under that node's lock, so the assertion is on the patch each row merged.
        from core.services.tasks.tasks_core_service import TasksCoreService

        active = Task(uid="task_active", user_uid=USER, title="t", status=EntityStatus.ACTIVE)
        done = Task(
            uid="task_done",
            user_uid=USER,
            title="t",
            status=EntityStatus.COMPLETED,
            completion_date=date(2026, 8, 1),
        )
        backend, store = guarded_rows_backend({"task_active": active, "task_done": done})
        service = TasksCoreService(backend=backend)

        result = await service.complete_tasks_bulk(["task_active", "task_done"], USER)

        assert result.is_ok
        assert result.value == 2
        assert store.merged["task_active"]["status"] == EntityStatus.COMPLETED.value
        assert store.merged["task_active"]["completion_date"] == today_in(current_zone())
        assert "completion_date" not in store.merged["task_done"], (
            "bulk-completing an already-completed task re-dated its completion"
        )
        # One guard for the whole batch, offering the stamp CONDITIONALLY — the
        # per-row priors are what accept or decline it.
        assert all(guard is store.calls[0][2] for _uid, _updates, guard in store.calls)

    async def test_bulk_complete_skips_rows_that_cannot_be_written(self):
        # A row the write cannot find is skipped (not counted) rather than counted
        # as a completion nothing made. Before ADR-087 this was a failed pre-READ;
        # the read is gone, so the write's own not-found is the same protection.
        from core.services.tasks.tasks_core_service import TasksCoreService

        # Annotated: an all-``None`` map carries no row for the generic to infer from,
        # and a generic FUNCTION is not subscriptable at runtime (PEP 695) — so the
        # binding has to come through the argument's own type.
        rows: dict[str, Task | None] = {"task_1": None}
        backend, store = guarded_rows_backend(rows)
        service = TasksCoreService(backend=backend)

        result = await service.complete_tasks_bulk(["task_1"], USER)

        assert result.is_ok
        assert result.value == 0
        assert store.merged == {}


class TestRawStatusWritersOutsideTheChokepoints:
    """Two writers that set a status without going through their domain's chokepoint.

    Both are deliberate raw writes — each publishes its own domain event with provenance
    the generic update contract cannot express — and neither is a completion transition,
    so neither needs a stamp. What they DO need is the other direction: an event that is
    already COMPLETED carries ``completed_at``, and writing a non-completed status over it
    would strand the stamp on an open entity, breaking the invariant that it is non-null
    exactly when the entity is completed. A choice is refused that case outright: a
    COMPLETED choice is decided, and a decided choice is not decided again.

    ``status_transition_guard`` reads the target out of the patch they already build and
    hands back exactly that reopen clear, so both keep the invariant with the shared rule
    rather than a local copy — and against the status the node holds under its lock, not
    one read beforehand (ADR-087 PR-4).
    """

    async def test_make_decision_refuses_a_completed_choice_and_writes_nothing(self):
        """A COMPLETED choice is decided (``Choice.is_decided``), so deciding it again is
        refused from the choice as locked, and its ``completed_at`` stays."""
        from core.services.choices.choices_core_service import ChoicesCoreService

        done = Choice(
            uid="choice_1",
            user_uid=USER,
            title="c",
            status=EntityStatus.COMPLETED,
            completed_at=datetime(2026, 4, 2, 9, 0),
            options=_TWO_OPTIONS,
        )
        backend, recorder = guarded_backend(done, done)
        service = ChoicesCoreService(backend=backend)

        result = await service.make_decision("choice_1", "option_a")

        assert result.is_error
        assert "already decided" in result.expect_error().message
        assert recorder.calls == []

    async def test_make_decision_on_an_open_choice_writes_no_stamp_field(self):
        """The mirror: the clear is CONDITIONAL on the prior, so an ordinary DRAFT →
        ACTIVE decision must not write a null over a field that was never set."""
        from core.services.choices.choices_core_service import ChoicesCoreService

        draft = Choice(
            uid="choice_1",
            user_uid=USER,
            title="c",
            status=EntityStatus.DRAFT,
            options=_TWO_OPTIONS,
        )
        active = Choice(uid="choice_1", user_uid=USER, title="c", status=EntityStatus.ACTIVE)
        backend, recorder = guarded_backend(draft, active)
        service = ChoicesCoreService(backend=backend)

        result = await service.make_decision("choice_1", "option_a", confidence=0.8)

        assert result.is_ok
        assert "completed_at" not in recorder.merged_patch()
        assert recorder.last_updates["selected_option_uid"] == "option_a"

    async def test_miss_habit_event_clears_a_completed_events_stamp(self):
        from core.services.events.events_habit_integration_service import (
            EventsHabitIntegrationService,
        )

        done = Event(
            uid="event_1",
            user_uid=USER,
            title="e",
            status=EntityStatus.COMPLETED,
            completed_at=datetime(2026, 4, 2, 9, 0),
        )
        cancelled = Event(uid="event_1", user_uid=USER, title="e", status=EntityStatus.CANCELLED)
        backend, recorder = guarded_backend(done, cancelled)
        service = EventsHabitIntegrationService(backend=backend, core=EventsCoreService(backend))

        result = await service.miss_habit_event("event_1", Mock(user_uid=USER), reason="ill")

        assert result.is_ok
        merged = recorder.merged_patch()
        assert merged["status"] == EntityStatus.CANCELLED.value
        assert merged["completed_at"] is None, (
            "missing a completed event left its completed_at behind"
        )

    async def test_miss_habit_event_on_a_scheduled_event_writes_no_stamp_field(self):
        from core.services.events.events_habit_integration_service import (
            EventsHabitIntegrationService,
        )

        scheduled = Event(uid="event_1", user_uid=USER, title="e", status=EntityStatus.SCHEDULED)
        cancelled = Event(uid="event_1", user_uid=USER, title="e", status=EntityStatus.CANCELLED)
        backend, recorder = guarded_backend(scheduled, cancelled)
        service = EventsHabitIntegrationService(backend=backend, core=EventsCoreService(backend))

        result = await service.miss_habit_event("event_1", Mock(user_uid=USER))

        assert result.is_ok
        assert "completed_at" not in recorder.merged_patch()
        assert recorder.last_updates["notes"] == "Missed"

    async def test_miss_habit_event_answers_an_event_gone_after_the_write_as_not_found(self):
        """The guarded write lands and the re-read finds no event: the event is deleted
        between the two statements. The answer is not-found."""
        from core.services.events.events_habit_integration_service import (
            EventsHabitIntegrationService,
        )

        scheduled = Event(uid="event_1", user_uid=USER, title="e", status=EntityStatus.SCHEDULED)
        cancelled = Event(uid="event_1", user_uid=USER, title="e", status=EntityStatus.CANCELLED)
        backend, recorder = guarded_backend(scheduled, cancelled)
        backend.get = AsyncMock(return_value=Result.ok(None))
        service = EventsHabitIntegrationService(backend=backend, core=EventsCoreService(backend))

        result = await service.miss_habit_event("event_1", Mock(user_uid=USER))

        assert result.is_error
        assert result.expect_error().category == ErrorCategory.NOT_FOUND
        assert recorder.last_updates["notes"] == "Missed"


class TestDslDoneDateParse:
    def test_checked_line_with_done_date_parses_it(self):
        from core.services.dsl.obsidian_tasks_adapter import obsidian_task_line_to_parsed

        parsed = obsidian_task_line_to_parsed("- [x] Review notes ✅ 2026-08-15")
        assert parsed is not None
        assert parsed.is_checked
        assert parsed.completion_date == date(2026, 8, 15)
        assert "✅" not in parsed.description

    def test_checked_line_without_done_date_has_none(self):
        from core.services.dsl.obsidian_tasks_adapter import obsidian_task_line_to_parsed

        parsed = obsidian_task_line_to_parsed("- [x] Review notes")
        assert parsed is not None
        assert parsed.completion_date is None

    def test_unchecked_line_carries_no_completion_claim(self):
        from core.services.dsl.obsidian_tasks_adapter import obsidian_task_line_to_parsed

        parsed = obsidian_task_line_to_parsed("- [ ] Review notes ✅ 2026-08-15")
        assert parsed is not None
        assert parsed.completion_date is None

    def test_converter_carries_the_done_date_onto_the_request(self):
        from core.services.dsl.activity_domain_converters import activity_to_task_request
        from core.services.dsl.activity_dsl_parser import ParsedActivityLine

        activity = ParsedActivityLine(
            description="Review notes",
            contexts=[EntityType.TASK],
            is_checked=True,
            completion_date=date(2026, 8, 15),
        )
        result = activity_to_task_request(activity)
        assert result.is_ok
        request = result.value
        assert isinstance(request, TaskCreateRequest)
        assert request.status == EntityStatus.COMPLETED
        assert request.completion_date == date(2026, 8, 15)

    def test_checked_line_with_no_date_falls_back_to_today(self):
        from core.services.dsl.activity_domain_converters import activity_to_task_request
        from core.services.dsl.activity_dsl_parser import ParsedActivityLine

        activity = ParsedActivityLine(
            description="Review notes", contexts=[EntityType.TASK], is_checked=True
        )
        result = activity_to_task_request(activity)
        assert result.is_ok
        request = result.value
        assert isinstance(request, TaskCreateRequest)
        assert request.completion_date == today_in(current_zone())

    def test_unchecked_line_yields_no_completion_date(self):
        from core.services.dsl.activity_domain_converters import activity_to_task_request
        from core.services.dsl.activity_dsl_parser import ParsedActivityLine

        activity = ParsedActivityLine(description="Review notes", contexts=[EntityType.TASK])
        result = activity_to_task_request(activity)
        assert result.is_ok
        request = result.value
        assert isinstance(request, TaskCreateRequest)
        assert request.status == EntityStatus.DRAFT
        assert request.completion_date is None


class TestTaskCreateRequestCompletionDefault:
    def test_completed_create_defaults_to_today(self):
        request = TaskCreateRequest(title="t", status=EntityStatus.COMPLETED)
        assert request.completion_date == today_in(current_zone())

    def test_completion_date_on_a_non_completed_create_is_refused(self):
        # A DRAFT task carrying a completion stamp would break the field's
        # invariant (non-null exactly when completed) — Codex P2 on #1123.
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="completion_date requires"):
            TaskCreateRequest(title="t", completion_date=date(2026, 8, 15))

    def test_future_completion_date_is_refused(self):
        # A future completion is semantically impossible and would pin itself
        # atop completion-date-ordered reads — Codex P2 on #1123.
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="cannot be in the future"):
            TaskCreateRequest(
                title="t",
                status=EntityStatus.COMPLETED,
                completion_date=today_in(current_zone()) + timedelta(days=1),
            )

    def test_supplied_date_is_kept(self):
        request = TaskCreateRequest(
            title="t", status=EntityStatus.COMPLETED, completion_date=date(2026, 8, 15)
        )
        assert request.completion_date == date(2026, 8, 15)

    def test_draft_create_stays_dateless(self):
        request = TaskCreateRequest(title="t")
        assert request.completion_date is None

    def test_from_request_carries_the_stamp_onto_the_task(self):
        request = TaskCreateRequest(
            title="t", status=EntityStatus.COMPLETED, completion_date=date(2026, 8, 15)
        )
        task = Task.from_request(request, user_uid=USER)
        assert task.completion_date == date(2026, 8, 15)


class TestTaskUpdateRequestCompletionDate:
    """The update door refuses a future stamp exactly as the create door does.

    One rule at two doors, because the edit form renders ``completion_date`` as
    "Completed on" — a plain date input beside ``status`` — so a stamp the create
    door refuses is otherwise reachable by typing it. The habits precedent does not
    reach here: a future habit *occurrence* is a real scheduled thing; a task
    claiming it was *completed* next year is not.

    See: ``docs/roadmap/done/task-update-future-completion-date.md``
    """

    def test_future_completion_date_is_refused(self):
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="cannot be in the future"):
            TaskUpdateRequest(
                status=EntityStatus.COMPLETED,
                completion_date=today_in(current_zone()) + timedelta(days=1),
            )

    def test_a_bare_future_stamp_is_refused_with_no_status_in_the_patch(self):
        """The field is refused on its own merits, not as a rider on a status change."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="cannot be in the future"):
            TaskUpdateRequest(completion_date=today_in(current_zone()) + timedelta(days=365))

    def test_the_two_doors_refuse_the_same_date(self):
        """One rule, two doors — they share ``_refuse_future_completion_date`` so the
        create door cannot tighten or loosen without the update door following."""
        from pydantic import ValidationError

        future = today_in(current_zone()) + timedelta(days=1)
        with pytest.raises(ValidationError, match="cannot be in the future"):
            TaskCreateRequest(title="t", status=EntityStatus.COMPLETED, completion_date=future)
        with pytest.raises(ValidationError, match="cannot be in the future"):
            TaskUpdateRequest(status=EntityStatus.COMPLETED, completion_date=future)

    def test_a_back_dated_stamp_is_kept(self):
        """Back-dating is the point of the field — only the future is refused."""
        request = TaskUpdateRequest(
            status=EntityStatus.COMPLETED, completion_date=date(2026, 8, 15)
        )
        assert request.to_intent().completion_date == date(2026, 8, 15)

    def test_today_is_not_the_future(self):
        request = TaskUpdateRequest(
            status=EntityStatus.COMPLETED, completion_date=today_in(current_zone())
        )
        assert request.to_intent().completion_date == today_in(current_zone())

    def test_an_explicit_clear_passes(self):
        """``None`` is the reopen-clear, not a completion claim."""
        request = TaskUpdateRequest(status=EntityStatus.ACTIVE, completion_date=None)
        assert request.to_intent().completion_date is None

    def test_an_absent_stamp_stays_unset(self):
        """A patch that never mentions the field must not acquire an opinion on it."""
        from core.models.sentinels import UNSET

        assert TaskUpdateRequest(title="renamed").to_intent().completion_date is UNSET

    def test_reopening_clears_a_stamp_the_form_carried_along(self):
        """The edit form's reopen: status is what the user changed, so status wins.

        ``completion_date`` renders as "Completed on" and is prefilled from the
        stored task, so choosing a non-completed status submits the stale date
        beside the new one without the user touching it. Refusing that patch would
        break the form's status control for every completed task; the stamp is null
        by definition once the task is not completed, so it is cleared.
        """
        intent = TaskUpdateRequest(
            status=EntityStatus.ACTIVE, completion_date=date(2026, 3, 4)
        ).to_intent()
        assert intent.completion_date is None, "carried as an explicit clear, not UNSET"
        assert "completion_date" in intent.to_changes(), "the clear must reach the write"

    def test_the_clear_runs_before_the_future_check(self):
        """A reopen must not be blocked by the stamp it is about to discard.

        A task stamped in the future is refused at both doors now, but one already
        stored is prefilled into the form like any other, and reopening is exactly
        how a user would fix it.
        """
        intent = TaskUpdateRequest(
            status=EntityStatus.ACTIVE,
            completion_date=today_in(current_zone()) + timedelta(days=400),
        ).to_intent()
        assert intent.completion_date is None

    def test_a_patch_naming_no_status_keeps_its_stamp(self):
        """Nothing here can judge it — it resolves against the task's prior state."""
        intent = TaskUpdateRequest(completion_date=date(2026, 3, 4)).to_intent()
        assert intent.completion_date == date(2026, 3, 4)

    def test_re_posting_completed_keeps_the_supplied_date(self):
        """Editing any field of a completed task round-trips status + stamp; the
        stamp must survive, or every such edit would silently erase it."""
        intent = TaskUpdateRequest(
            status=EntityStatus.COMPLETED, completion_date=date(2026, 3, 4)
        ).to_intent()
        assert intent.completion_date == date(2026, 3, 4)


# ============================================================================
# 4. THE EXPLICIT COMPLETE PATH (PR-3)
# ============================================================================
