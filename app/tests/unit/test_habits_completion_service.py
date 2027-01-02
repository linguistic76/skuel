"""
Tests for Habits Completion Tracking Service
=============================================

Comprehensive tests for the HabitsCompletionService including:
- Recording completions
- Calculating statistics
- Badge progress tracking
- Export functionality

Version: 1.0.0
Date: 2025-10-14
"""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
import time_machine

from core.constants import QueryLimit
from core.models.enums import Priority, RecurrencePattern
from core.models.enums.entity_enums import EntityStatus as HabitStatus
from core.models.enums.entity_enums import EntityType
from core.models.habit.completion import HabitCompletion
from core.models.habit.habit import Habit as Habit
from core.services.habits.habits_completion_service import (
    HabitsCompletionService,
    habit_completion_uid,
)
from core.utils.result_simplified import ErrorCategory, Errors, Result
from core.utils.zone_context import zone_scope
from tests.helpers.forced_zone import forced_zone


@pytest.fixture
def mock_habits_backend() -> AsyncMock:
    """Create mock habits backend."""
    backend = AsyncMock()
    # ✅ Provide default return values to avoid unawaited coroutine warnings
    backend.get = AsyncMock(return_value=Result.ok(None))
    backend.update = AsyncMock(return_value=Result.ok({}))
    backend.find_by = AsyncMock(return_value=Result.ok([]))
    return backend


@pytest.fixture
def mock_completions_backend() -> AsyncMock:
    """Create mock completions backend."""
    backend = AsyncMock()
    # ✅ Provide default return values to avoid unawaited coroutine warnings
    backend.create = AsyncMock(return_value=Result.ok({}))
    backend.find_by_date_range = AsyncMock(return_value=Result.ok([]))
    return backend


@pytest.fixture
def completion_service(mock_habits_backend, mock_completions_backend) -> HabitsCompletionService:
    """Create completion service with mocked backends."""
    return HabitsCompletionService(
        habits_backend=mock_habits_backend, completions_backend=mock_completions_backend
    )


@pytest.fixture
def sample_habit() -> Habit:
    """Create sample habit."""
    return Habit(
        uid="habit.test.1",
        user_uid="user_mike",  # REQUIRED - habit ownership
        title="Morning Exercise",
        entity_type=EntityType.HABIT,
        description="30 minutes of exercise",
        recurrence_pattern=RecurrencePattern.DAILY,
        target_days_per_week=7,
        duration_minutes=30,
        current_streak=5,
        best_streak=10,
        total_completions=15,
        success_rate=0.75,
        status=HabitStatus.ACTIVE,
        priority=Priority.HIGH,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _habit(uid: str) -> Habit:
    """Minimal owned Habit — the shape ``find_by`` actually returns."""
    return Habit(
        uid=uid,
        user_uid="user_mike",
        title=f"Habit {uid}",
        entity_type=EntityType.HABIT,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


@pytest.fixture
def stored_habit(sample_habit):
    """The sample habit as a backend read builds it from the node: ``success_rate`` is a
    projection the node does not store, so the read answers it as None."""
    return replace(sample_habit, success_rate=None)


@pytest.fixture
def sample_completion() -> HabitCompletion:
    """Create sample completion."""
    return HabitCompletion(
        uid="hc.user.mike.habit.test.1.1729000000",
        habit_uid="habit.test.1",
        user_uid="user_mike",
        completed_at=datetime.now(UTC),
        quality=5,
        duration_actual=35,
        notes="Felt great!",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


class TestServiceInitialization:
    """Test service initialization."""

    def test_requires_habits_backend(self, mock_completions_backend):
        """Test that habits_backend is required."""
        with pytest.raises(ValueError, match="habits_backend is required"):
            HabitsCompletionService(
                habits_backend=None, completions_backend=mock_completions_backend
            )

    def test_requires_completions_backend(self, mock_habits_backend):
        """Test that completions_backend is required."""
        with pytest.raises(ValueError, match="completions_backend is required"):
            HabitsCompletionService(habits_backend=mock_habits_backend, completions_backend=None)

    def test_successful_initialization(self, completion_service):
        """Test successful service initialization."""
        assert completion_service is not None
        assert completion_service.habits_backend is not None
        assert completion_service.completions_backend is not None


class TestCompletionUid:
    """A completion's uid is stored, and a second record of the same completion finds it."""

    AT = datetime(2026, 9, 28, 3, 0, 15, 250_000, tzinfo=UTC)
    #: The uid the completion made at ``AT`` is stored under.
    UID = "hc_5cf5f3edd3d05bfc"

    @pytest.mark.parametrize("host", ["UTC", "Asia/Bangkok", "America/Vancouver"])
    @pytest.mark.parametrize(
        "at",
        [AT.replace(tzinfo=None), AT, AT.astimezone(timezone(timedelta(hours=7)))],
        ids=["no offset", "aware UTC", "+07:00"],
    )
    def test_one_instant_has_one_uid_however_it_is_written(self, at: datetime, host: str) -> None:
        with forced_zone(host):
            assert habit_completion_uid("user_a", "habit.walk", at) == self.UID


class TestRecordCompletion:
    """Test completion recording."""

    @pytest.mark.asyncio
    async def test_record_basic_completion(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """Test recording a basic completion."""
        # Setup mocks - backend.get() returns Habit model, not dict
        mock_habits_backend.get.return_value = Result.ok(sample_habit)
        mock_completions_backend.create.return_value = Result.ok({})
        mock_habits_backend.update.return_value = Result.ok(sample_habit)

        # Record completion
        result = await completion_service.record_completion(
            habit_uid="habit.test.1", user_uid="user_mike"
        )

        # Verify
        assert result.is_ok
        assert isinstance(result.value, HabitCompletion)
        assert result.value.habit_uid == "habit.test.1"

        # Verify habits backend was called (implementation may call get multiple times)
        mock_habits_backend.get.assert_called_with("habit.test.1")
        mock_completions_backend.create.assert_called_once()

    @pytest.mark.asyncio
    async def test_backfills_recorded_together_are_two_completions(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """A completion's uid comes from when the habit was completed, not when it was recorded.

        Two backfilled days recorded in the same second are two completions. One uid
        for both is a second node HabitCompletion's uid uniqueness constraint refuses.
        """
        mock_habits_backend.get.return_value = Result.ok(sample_habit)
        mock_completions_backend.create.side_effect = lambda entity: Result.ok(entity)
        mock_habits_backend.update.return_value = Result.ok(sample_habit)

        with time_machine.travel(datetime(2026, 10, 24, 12), tick=False):
            for days_ago in (2, 1):
                recorded = await completion_service.record_completion(
                    habit_uid=sample_habit.uid,
                    user_uid="user_mike",
                    completed_at=datetime(2026, 10, 24, 9) - timedelta(days=days_ago),
                )
                assert recorded.is_ok, recorded

        persisted = {call.args[0].uid for call in mock_completions_backend.create.await_args_list}
        assert len(persisted) == 2, persisted

    @pytest.mark.asyncio
    async def test_record_completion_with_quality(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """Test recording completion with quality rating."""
        # Setup mocks - backend.get() returns Habit model, not dict
        mock_habits_backend.get.return_value = Result.ok(sample_habit)
        mock_completions_backend.create.return_value = Result.ok({})
        mock_habits_backend.update.return_value = Result.ok(sample_habit)

        # Record completion
        result = await completion_service.record_completion(
            habit_uid="habit.test.1",
            user_uid="user_mike",
            quality=5,
            duration_actual=35,
            notes="Excellent session!",
        )

        # Verify
        assert result.is_ok
        completion = result.value
        assert completion.quality == 5
        assert completion.duration_actual == 35
        assert completion.notes == "Excellent session!"

    @pytest.mark.asyncio
    async def test_record_completion_habit_not_found(self, completion_service, mock_habits_backend):
        """Test recording completion for non-existent habit."""
        # Setup mock to return not found
        mock_habits_backend.get.return_value = Result.fail(
            {"code": "NOT_FOUND", "message": "Habit not found"}
        )

        # Record completion
        result = await completion_service.record_completion(
            habit_uid="habit.nonexistent", user_uid="user_mike"
        )

        # Verify
        assert result.is_error

    @pytest.mark.asyncio
    async def test_streak_calculation_consecutive_day(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """Test streak increments on consecutive day."""
        # Set last completion to yesterday
        yesterday = datetime.now(UTC) - timedelta(days=1)
        habit_with_yesterday = Habit(**{**sample_habit.__dict__, "last_completed": yesterday})

        # Setup mocks — record_completion fetches the habit ONCE (domain model)
        # and computes stats before persisting anything.
        mock_habits_backend.get.return_value = Result.ok(habit_with_yesterday)
        mock_completions_backend.create.return_value = Result.ok({})
        mock_habits_backend.update.return_value = Result.ok({})

        # Record completion today
        await completion_service.record_completion(habit_uid="habit.test.1", user_uid="user_mike")

        # Verify streak was incremented
        update_call = mock_habits_backend.update.call_args
        updates = update_call[0][1]
        assert updates["current_streak"] == 6  # Was 5, now 6

    @pytest.mark.asyncio
    async def test_streak_broken_after_gap(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """Test streak resets after gap."""
        # Set last completion to 3 days ago
        three_days_ago = datetime.now(UTC) - timedelta(days=3)
        habit_with_gap = Habit(**{**sample_habit.__dict__, "last_completed": three_days_ago})

        # Setup mocks — record_completion fetches the habit ONCE (domain model)
        # and computes stats before persisting anything.
        mock_habits_backend.get.return_value = Result.ok(habit_with_gap)
        mock_completions_backend.create.return_value = Result.ok({})
        mock_habits_backend.update.return_value = Result.ok({})

        # Record completion today
        await completion_service.record_completion(habit_uid="habit.test.1", user_uid="user_mike")

        # Verify streak was reset
        update_call = mock_habits_backend.update.call_args
        updates = update_call[0][1]
        assert updates["current_streak"] == 1  # Reset to 1

    @pytest.mark.asyncio
    async def test_backfill_compute_failure_persists_nothing(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """Stats are computed BEFORE any write: if the backfill history read
        fails, no completion node is created — otherwise the day-idempotent
        calendar retry could never repair the stranded partial write."""
        habit = Habit(**{**sample_habit.__dict__, "last_completed": datetime.now(UTC)})
        mock_habits_backend.get.return_value = Result.ok(habit)
        # The backfill history read (completions find_by) fails.
        mock_completions_backend.find_by_date_range.return_value = Result.fail(
            {"code": "DATABASE", "message": "boom"}
        )

        result = await completion_service.record_completion(
            habit_uid="habit.test.1",
            user_uid="user_mike",
            completed_at=datetime.now(UTC) - timedelta(days=2),
        )

        assert result.is_error
        mock_completions_backend.create.assert_not_called()
        mock_habits_backend.update.assert_not_called()

    @pytest.mark.asyncio
    async def test_bulk_backfill_compute_failure_persists_nothing(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """The bulk helper has the same write order as record_completion:
        stats compute before any write."""
        habit = Habit(**{**sample_habit.__dict__, "last_completed": datetime.now(UTC)})
        mock_habits_backend.get.return_value = Result.ok(habit)
        mock_completions_backend.find_by_date_range.return_value = Result.fail(
            {"code": "DATABASE", "message": "boom"}
        )

        result = await completion_service._record_completion_no_event(
            "habit.test.1", "user_mike", datetime.now(UTC) - timedelta(days=2)
        )

        assert result.is_error
        mock_completions_backend.create.assert_not_called()
        mock_habits_backend.update.assert_not_called()

    @pytest.mark.asyncio
    async def test_bulk_helper_reports_every_crossed_milestone(
        self, completion_service, mock_habits_backend, mock_completions_backend, sample_habit
    ):
        """A jump across a threshold reports the interior milestones too —
        exact-equality would skip the 7-day tier on a 5 → 8 jump... here the
        in-order +1 case and a crossing are both pinned via streak 6 → 7."""
        yesterday = datetime.now(UTC) - timedelta(days=1)
        habit = Habit(
            **{
                **sample_habit.__dict__,
                "last_completed": yesterday,
                "current_streak": 6,
                "best_streak": 6,
            }
        )
        mock_habits_backend.get.return_value = Result.ok(habit)
        mock_completions_backend.create.return_value = Result.ok({})
        mock_habits_backend.update.return_value = Result.ok({})

        result = await completion_service._record_completion_no_event(
            "habit.test.1", "user_mike", datetime.now(UTC)
        )

        assert result.is_ok
        _completion, is_new_record, milestones = result.value
        assert is_new_record is True
        assert milestones == [("habit.test.1", 7)]  # the crossed TIER, not the raw streak


class TestCompletionQueries:
    """Test completion query methods."""

    @pytest.mark.asyncio
    async def test_get_completions_for_habit(
        self, completion_service, mock_completions_backend, sample_completion
    ):
        """Test getting completions for a habit."""
        # Setup mock
        mock_completions_backend.find_by_date_range.return_value = Result.ok([sample_completion])

        # Query completions
        result = await completion_service.get_completions_for_habit(
            habit_uid="habit.test.1",
            start_date=date.today() - timedelta(days=30),
            end_date=date.today(),
        )

        # Verify
        assert result.is_ok
        assert len(result.value) == 1
        assert isinstance(result.value[0], HabitCompletion)

    @pytest.mark.parametrize("zone_name", ["America/Vancouver", "UTC", "Asia/Tokyo"])
    @pytest.mark.asyncio
    async def test_completions_for_several_habits_are_one_read_of_the_zones_days(
        self, completion_service, mock_completions_backend, sample_completion, zone_name
    ):
        """One backend read names every habit, bounded by the first instant of the
        first day and the first instant after the last day in the current zone, in
        aware UTC; a page that is not full is the whole answer."""
        zone = ZoneInfo(zone_name)
        first, last = date(2027, 1, 6), date(2027, 1, 8)
        mock_completions_backend.find_by.return_value = Result.ok([sample_completion])

        with zone_scope(zone):
            result = await completion_service.get_completions_for_habits(
                ("habit.a", "habit.b"), start_date=first, end_date=last
            )

        def stored(day: date) -> str:
            return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC).isoformat()

        assert result.is_ok
        assert result.value == [sample_completion]
        mock_completions_backend.find_by.assert_awaited_once_with(
            limit=QueryLimit.BULK,
            offset=0,
            sort_by="uid",
            habit_uid__in=["habit.a", "habit.b"],
            completed_at__gte=stored(first),
            completed_at__lt=stored(last + timedelta(days=1)),
        )
        mock_completions_backend.find_by_date_range.assert_not_awaited()

    @pytest.mark.parametrize("day", [date(2027, 1, 6), date.min, date.max])
    @pytest.mark.asyncio
    async def test_completions_for_no_habit_issue_no_read(
        self, completion_service, mock_completions_backend, day
    ):
        """No habit named is no completion and no backend read, on any day."""
        result = await completion_service.get_completions_for_habits(
            [], start_date=day, end_date=day
        )

        assert result.is_ok
        assert result.value == []
        mock_completions_backend.find_by.assert_not_awaited()
        mock_completions_backend.find_by_date_range.assert_not_awaited()

    @pytest.mark.parametrize("last_page", [1, 0])
    @pytest.mark.asyncio
    async def test_completions_for_several_habits_are_read_whole_past_a_page(
        self, completion_service, mock_completions_backend, sample_completion, last_page
    ):
        """A full page is followed by the next one, in the order of the uids, until a
        page is not full; every completion of every page is answered."""
        day = date(2027, 1, 6)
        pages = [
            Result.ok([sample_completion] * QueryLimit.BULK),
            Result.ok([sample_completion] * QueryLimit.BULK),
            Result.ok([sample_completion] * last_page),
        ]
        mock_completions_backend.find_by.side_effect = pages

        result = await completion_service.get_completions_for_habits(
            ["habit.a"], start_date=day, end_date=day
        )

        assert result.is_ok
        assert len(result.value) == 2 * QueryLimit.BULK + last_page
        asked = [
            (call.kwargs["offset"], call.kwargs["limit"], call.kwargs["sort_by"])
            for call in mock_completions_backend.find_by.await_args_list
        ]
        assert asked == [
            (0, QueryLimit.BULK, "uid"),
            (QueryLimit.BULK, QueryLimit.BULK, "uid"),
            (2 * QueryLimit.BULK, QueryLimit.BULK, "uid"),
        ]

    @pytest.mark.parametrize("failing_page", [0, 1])
    @pytest.mark.asyncio
    async def test_completions_for_several_habits_fail_when_a_read_fails(
        self, completion_service, mock_completions_backend, sample_completion, failing_page
    ):
        """A failed page fails the read: the pages before it are not an answer."""
        failure: Result[list[HabitCompletion]] = Result.fail(Errors.database("find_by", "boom"))
        full_page = Result.ok([sample_completion] * QueryLimit.BULK)
        mock_completions_backend.find_by.side_effect = [full_page] * failing_page + [failure]

        result = await completion_service.get_completions_for_habits(
            ["habit.a"], start_date=date(2027, 1, 6), end_date=date(2027, 1, 6)
        )

        assert result.is_error
        assert result.error.category is ErrorCategory.DATABASE
        assert "boom" in result.error.message

    @pytest.mark.parametrize(
        ("zone_name", "day"),
        [
            ("America/Vancouver", date.max),
            ("UTC", date.max),
            ("Asia/Tokyo", date.max),
            ("Asia/Tokyo", date.min),
        ],
    )
    @pytest.mark.asyncio
    async def test_completions_for_days_with_no_bounds_in_utc_fail(
        self, completion_service, mock_completions_backend, zone_name, day
    ):
        """A day whose bounds fall off the calendar in UTC fails the read, as a result
        and not as an exception, and reaches no backend."""
        with zone_scope(ZoneInfo(zone_name)):
            result = await completion_service.get_completions_for_habits(
                ["habit.a"], start_date=day, end_date=day
            )

        assert result.is_error
        assert result.error.category is ErrorCategory.SYSTEM
        mock_completions_backend.find_by.assert_not_awaited()

    @pytest.mark.parametrize(
        ("zone_name", "day"),
        [
            ("America/Vancouver", date.min),
            ("UTC", date.min),
            ("Asia/Tokyo", date.max - timedelta(days=1)),
        ],
    )
    @pytest.mark.asyncio
    async def test_completions_for_the_edge_days_utc_bounds_are_read(
        self, completion_service, mock_completions_backend, zone_name, day
    ):
        mock_completions_backend.find_by.return_value = Result.ok([])

        with zone_scope(ZoneInfo(zone_name)):
            result = await completion_service.get_completions_for_habits(
                ["habit.a"], start_date=day, end_date=day
            )

        assert result.is_ok
        mock_completions_backend.find_by.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_today_completions(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        sample_completion,
        stored_habit,
    ):
        """Test getting today's completions."""
        # Setup mocks — completions are user-scoped in ONE query, then each
        # distinct habit_uid is resolved for the response.
        mock_habits_backend.get.return_value = Result.ok(stored_habit)
        mock_completions_backend.find_by_date_range.return_value = Result.ok([sample_completion])

        # Query today's completions
        result = await completion_service.get_today_completions(user_uid="user_mike")

        # Verify
        assert result.is_ok
        assert len(result.value) > 0
        assert result.value[0]["habit"] is not None
        assert result.value[0]["completed"] is True

    @pytest.mark.asyncio
    async def test_calculate_completed_today_count(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        sample_completion,
        stored_habit,
    ):
        """Test calculating today's completion count."""
        # Setup mocks — completions are user-scoped in ONE query, then each
        # distinct habit_uid is resolved for the response.
        mock_habits_backend.get.return_value = Result.ok(stored_habit)
        mock_completions_backend.find_by_date_range.return_value = Result.ok([sample_completion])

        # Calculate count
        result = await completion_service.calculate_completed_today_count(user_uid="user_mike")

        # Verify
        assert result.is_ok
        assert result.value == 1


class TestCompletionScoping:
    """:HabitCompletion is user-owned — user-scoped reads filter on user_uid."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method",
        ["get_today_completions", "export_completion_history"],
    )
    async def test_user_scoped_reads_filter_by_user_uid(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        stored_habit,
        method,
    ):
        """Every user-scoped read must scope the completions query by user_uid.

        `HabitCompletion` carries `user_uid`, so the property is written AND
        `_create_node` writes the `(User)-[:OWNS]->` edge with it. Before that
        field existed these reads had to walk the user's habits; that workaround
        is gone, and reverting to it would reintroduce an N+1 for no reason.
        """
        mock_habits_backend.find_by.return_value = Result.ok([stored_habit])
        mock_habits_backend.get.return_value = Result.ok(stored_habit)
        mock_completions_backend.find_by_date_range.return_value = Result.ok([])

        result = await getattr(completion_service, method)(user_uid="user_mike")
        assert result.is_ok

        assert mock_completions_backend.find_by_date_range.await_count > 0, (
            f"{method} never queried the completions backend"
        )
        for call in mock_completions_backend.find_by_date_range.await_args_list:
            assert call.kwargs["additional_filters"] == {"user_uid": "user_mike"}, (
                f"{method} must scope :HabitCompletion by user_uid"
            )

    @pytest.mark.asyncio
    async def test_export_pages_past_the_first_bulk_limit(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        stored_habit,
        sample_completion,
    ):
        """An export must walk every page, not stop at the first.

        The old per-habit loop gave each habit its own BULK limit, so a user with
        two 600-completion habits exported all 1,200. Collapsing to one
        user-scoped query collapsed those N limits into one, which would silently
        truncate a history export at 1,000 with no indication it was partial.
        """
        full_page = [sample_completion] * QueryLimit.BULK
        remainder = [sample_completion] * 7
        mock_habits_backend.find_by.return_value = Result.ok([stored_habit])
        mock_completions_backend.find_by_date_range.side_effect = [
            Result.ok(full_page),
            Result.ok(remainder),
        ]

        result = await completion_service.export_completion_history(
            user_uid="user_mike", format="json"
        )

        assert result.is_ok
        assert mock_completions_backend.find_by_date_range.await_count == 2, (
            "export stopped after one page"
        )
        offsets = [
            c.kwargs.get("offset")
            for c in mock_completions_backend.find_by_date_range.await_args_list
        ]
        assert offsets == [0, QueryLimit.BULK], f"unexpected paging offsets: {offsets}"

    @pytest.mark.asyncio
    async def test_today_completions_pages_past_the_first_limit(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        stored_habit,
        sample_completion,
    ):
        """Today's read must page too — it had the same global-cap regression.

        The per-habit loop gave each habit its own limit; one user-scoped query
        collapsed those into a single cap, so a user who bulk-completes more
        habits than the page size would have completed habits silently omitted
        and `/api/habits/completed-today-count` would underreport.
        """
        mock_habits_backend.get.return_value = Result.ok(stored_habit)
        mock_completions_backend.find_by_date_range.side_effect = [
            Result.ok([sample_completion] * QueryLimit.BULK),
            Result.ok([sample_completion] * 3),
        ]

        result = await completion_service.get_today_completions(user_uid="user_mike")

        assert result.is_ok
        assert mock_completions_backend.find_by_date_range.await_count == 2, (
            "today's completions stopped after one page"
        )

    @pytest.mark.asyncio
    async def test_badge_quality_is_counted_in_cypher_not_fetched(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        stored_habit,
    ):
        """The quality badge count must not come from a limited row fetch.

        The threshold is 100 high-quality completions. Any `find_by(..., limit=N)`
        caps the count at N before quality is evaluated, so the badge becomes
        unreachable for a user who has earned it. The count is an owner-scoped
        Cypher aggregate — the one the :OWNS edge in this PR makes correct.
        """
        mock_habits_backend.find_by.return_value = Result.ok([stored_habit])
        mock_habits_backend.get_user_badge_stats.return_value = Result.ok(
            {"high_quality_completions": 250}
        )
        mock_completions_backend.find_by_date_range.return_value = Result.ok([])

        result = await completion_service.get_badge_progress(user_uid="user_mike")

        assert result.is_ok
        assert result.value["quality"]["high_quality_count"] == 250, (
            "quality count came from a row fetch, not the unbounded aggregate"
        )
        mock_habits_backend.get_user_badge_stats.assert_awaited_once_with("user_mike")

    @pytest.mark.asyncio
    async def test_recorded_completion_carries_its_owner(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        sample_habit,
    ):
        """The owner must reach the node, or no :OWNS edge is written.

        `_create_node` writes `(User)-[:OWNS]->(entity)` only for entities
        carrying a `user_uid`. A completion persisted without one is reachable
        by no owner-scoped read and by no GDPR cascade.
        """
        mock_habits_backend.get.return_value = Result.ok(sample_habit)
        mock_completions_backend.find_by_date_range.return_value = Result.ok([])
        mock_completions_backend.create.side_effect = lambda entity: Result.ok(entity)
        mock_habits_backend.update.return_value = Result.ok(sample_habit)

        result = await completion_service.record_completion(
            habit_uid=sample_habit.uid, user_uid="user_mike"
        )

        assert result.is_ok
        assert result.value.user_uid == "user_mike"
        persisted = mock_completions_backend.create.await_args.args[0]
        assert persisted.user_uid == "user_mike", "completion persisted with no owner"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method",
        ["get_today_completions", "get_badge_progress", "export_completion_history"],
    )
    async def test_backend_error_propagates_instead_of_partial_result(
        self,
        completion_service,
        mock_completions_backend,
        mock_habits_backend,
        stored_habit,
        method,
    ):
        """A failed completions read must fail the call, not return a partial answer.

        Restored deliberately: these reads used to loop over the user's habits
        and `continue` past a failed one, which produced an export missing a
        habit's history or a badge count silently short — indistinguishable from
        the real answer. The loops are gone, but the contract they violated is
        the one worth pinning.
        """
        mock_habits_backend.find_by.return_value = Result.ok([stored_habit])
        mock_habits_backend.get.return_value = Result.ok(stored_habit)
        mock_completions_backend.find_by_date_range.return_value = Result.fail(
            Errors.database("find_by", "transient Neo4j failure")
        )

        result = await getattr(completion_service, method)(user_uid="user_mike")

        assert result.is_error, f"{method} swallowed a backend error and returned a partial result"


class TestAnalytics:
    """Test analytics methods."""

    @pytest.mark.asyncio
    async def test_get_completion_stats(self, completion_service, mock_completions_backend):
        """Test getting completion statistics."""
        # Create multiple completions
        completions = []
        for i in range(10):
            comp = HabitCompletion(
                uid=f"hc.user.mike.habit.test.1.{i}",
                habit_uid="habit.test.1",
                user_uid="user_mike",
                completed_at=datetime.now(UTC) - timedelta(days=i),
                quality=4 + (i % 2),  # Alternating 4 and 5
                duration_actual=30,
                notes=f"Completion {i}",
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            completions.append(comp)

        mock_completions_backend.find_by_date_range.return_value = Result.ok(completions)

        # Get stats
        result = await completion_service.get_completion_stats(habit_uid="habit.test.1", days=30)

        # Verify
        assert result.is_ok
        stats = result.value
        assert stats["total_completions"] == 10
        assert stats["completion_rate"] > 0
        assert stats["average_quality"] == 4.5
        assert stats["high_quality_count"] == 10  # All 4 or 5

    @pytest.mark.asyncio
    async def test_get_badge_progress(
        self, completion_service, mock_habits_backend, mock_completions_backend
    ):
        """Test getting badge progress."""
        # Create habits with streaks
        habit1 = Habit(
            uid="habit.1",
            user_uid="user_mike",  # REQUIRED - habit ownership
            title="Habit 1",
            current_streak=10,
            best_streak=15,
            total_completions=50,
            identity_votes_cast=25,
            is_identity_habit=True,
            reinforces_identity="I am consistent",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )

        mock_habits_backend.find_by.return_value = Result.ok([habit1])

        # Create high-quality completions
        completions = [
            HabitCompletion(
                uid=f"hc.{i}",
                habit_uid="habit.1",
                user_uid="user_mike",
                completed_at=datetime.now(UTC) - timedelta(days=i),
                quality=5,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            for i in range(15)
        ]

        mock_completions_backend.find_by_date_range.return_value = Result.ok(completions)
        # High-quality count is a Cypher aggregate now, not a row fetch — a row
        # limit cannot count past itself and the badge threshold is 100.
        mock_habits_backend.get_user_badge_stats.return_value = Result.ok(
            {"high_quality_completions": len(completions)}
        )

        # Get badge progress
        result = await completion_service.get_badge_progress(user_uid="user_mike")

        # Verify
        assert result.is_ok
        progress = result.value

        # Check streak badges
        assert progress["streaks"]["current_max_streak"] == 10
        assert progress["streaks"]["week_warrior"]["unlocked"] is True

        # Check completion badges
        assert progress["completions"]["total_completions"] == 50

        # Check identity badges
        assert progress["identity"]["total_identity_votes"] == 25


class TestExport:
    """Test export functionality."""

    @pytest.mark.asyncio
    async def test_export_csv(
        self, completion_service, mock_habits_backend, mock_completions_backend
    ):
        """Test CSV export."""
        # Create completions
        completions = []
        for i in range(3):
            comp = HabitCompletion(
                uid=f"hc.{i}",
                habit_uid=f"habit.{i}",
                user_uid="user_mike",
                completed_at=datetime(2025, 10, i + 1, 10, 0, 0),
                quality=4,
                duration_actual=30,
                notes=f"Note {i}",
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            completions.append(comp)

        mock_habits_backend.find_by.return_value = Result.ok(
            [_habit(f"habit.{i}") for i in range(3)]
        )
        mock_completions_backend.find_by_date_range.return_value = Result.ok(completions)

        # Export as CSV
        result = await completion_service.export_completion_history(
            user_uid="user_mike", format="csv"
        )

        # Verify
        assert result.is_ok
        csv_data = result.value
        assert "Completion ID" in csv_data
        assert "hc.0" in csv_data
        assert "habit.0" in csv_data

    @pytest.mark.asyncio
    async def test_export_json(
        self, completion_service, mock_habits_backend, mock_completions_backend
    ):
        """Test JSON export."""
        # Create completions
        completions = []
        for i in range(3):
            comp = HabitCompletion(
                uid=f"hc.{i}",
                habit_uid=f"habit.{i}",
                user_uid="user_mike",
                completed_at=datetime(2025, 10, i + 1, 10, 0, 0),
                quality=4,
                duration_actual=30,
                notes=f"Note {i}",
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            completions.append(comp)

        mock_habits_backend.find_by.return_value = Result.ok(
            [_habit(f"habit.{i}") for i in range(3)]
        )
        mock_completions_backend.find_by_date_range.return_value = Result.ok(completions)

        # Export as JSON
        result = await completion_service.export_completion_history(
            user_uid="user_mike", format="json"
        )

        # Verify
        assert result.is_ok
        json_data = result.value
        assert '"uid": "hc.0"' in json_data
        assert '"habit_uid": "habit.0"' in json_data

    @pytest.mark.asyncio
    async def test_export_invalid_format(self, completion_service, mock_completions_backend):
        """Test export with invalid format."""
        mock_completions_backend.find_by_date_range.return_value = Result.ok([])

        # Export with invalid format
        result = await completion_service.export_completion_history(
            user_uid="user_mike", format="xml"
        )

        # Verify
        assert result.is_error


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
