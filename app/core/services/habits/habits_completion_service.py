"""
Habits Completion Tracking Service
===================================

Handles habit completion tracking with quality scores, notes, and analytics.

Responsibilities:
- Record habit completions with quality tracking
- Calculate completion statistics (today, week, month)
- Track streaks based on completions
- Badge progress tracking
- Export completion history
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any

from core.constants import QueryLimit
from core.events import publish_event
from core.models.habit.completion import HabitCompletion
from core.models.habit.habit import Habit
from core.models.type_hints import FilterParams, UserUID
from core.ports.base_protocols import BackendOperations
from core.ports.domain_protocols import HabitsOperations
from core.ports.infrastructure_protocols import EventBusOperations
from core.services.whole_set_read import find_all_by
from core.utils.completion_exporter import export_completions_csv, export_completions_json
from core.utils.logging import get_logger
from core.utils.neo4j_props import neo4j_str
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import (
    as_utc,
    day_of,
    local_day_bounds,
    now_utc,
    parse_stamp,
    today_in,
)
from core.utils.uid_grammar import hashed_uid
from core.utils.zone_context import current_zone


def habit_completion_uid(user_uid: str, habit_uid: str, at: datetime) -> str:
    """The uid of ``user_uid``'s completion of ``habit_uid`` at ``at``, to the second.

    Derived from when the habit was completed, never from when that was recorded:
    a second record of the same completion names the node the first one wrote, and
    two days backfilled in the same second are two completions. An ``at`` without
    an offset is read as every stored stamp is (``as_utc``), so the uid is the
    instant's whatever the process's own clock.
    """
    return hashed_uid("hc", user_uid, habit_uid, str(int(as_utc(at).timestamp())))


class HabitsCompletionService:
    """
    Completion tracking service for habits.

    Handles all completion-related operations including:
    - Recording completions with quality/notes
    - Analytics (completed today, this week, etc.)
    - Streak calculation
    - Badge progress

    Architecture Note:
        This service intentionally does NOT extend BaseService.
        HabitCompletion is a "secondary entity" - it tracks user engagement
        with a primary entity (Habit). Secondary entities:
        - Are queried via their parent entity, not directly
        - Don't need CRUD route factories
        - Handle ownership via User relationship, not verify_ownership()
        - Have simpler lifecycle (create, query - rarely update)

        See: /docs/patterns/SECONDARY_ENTITY_PATTERN.md
    """

    def __init__(
        self,
        habits_backend: HabitsOperations,
        completions_backend: BackendOperations[HabitCompletion],
        event_bus: EventBusOperations | None = None,
    ) -> None:
        """
        Initialize habits completion service.

        Args:
            habits_backend: Backend for habit CRUD operations,
            completions_backend: Backend for completion CRUD operations,
            event_bus: Event bus for publishing domain events (optional)
        """
        if not habits_backend:
            raise ValueError("habits_backend is required")
        if not completions_backend:
            raise ValueError("completions_backend is required")

        self.habits_backend = habits_backend
        self.completions_backend = completions_backend
        self.event_bus = event_bus
        self.logger = get_logger("skuel.services.habits.completion")

    # ========================================================================
    # COMPLETION TRACKING
    # ========================================================================

    async def record_completion(
        self,
        habit_uid: str,
        user_uid: UserUID,
        completed_at: datetime | None = None,
        quality: int | None = None,
        duration_actual: int | None = None,
        notes: str | None = None,
    ) -> Result[HabitCompletion]:
        """
        Record a habit completion.

        Args:
            habit_uid: UID of habit completed,
            user_uid: User who completed the habit,
            completed_at: When habit was completed (default: now),
            quality: Quality rating 1-5 (optional),
            duration_actual: Actual duration in minutes (optional),
            notes: Completion notes (optional)

        Returns:
            Result[HabitCompletion] with the created completion record

        Write order: the post-completion stats are computed BEFORE anything is
        persisted — the backfill history read is fallible, and a failure after
        the node write would strand a completion the day-idempotent calendar
        retry could never repair. A compute failure therefore persists nothing.
        (The residual window — node stored, then the single stats update write
        fails — predates this ordering and is the same one every completion
        writer has always had.)
        """
        self.logger.info(f"Recording completion for habit {habit_uid}")

        # Validate habit exists
        habit_result = await self.habits_backend.get(habit_uid)
        if habit_result.is_error or habit_result.value is None:
            return Result.fail(Errors.not_found(resource="Habit", identifier=habit_uid))
        habit = habit_result.value

        now = now_utc()
        completed_at = completed_at or now

        # Compute stats first (fallible reads happen before any write).
        streak_result = await self._streak_and_last_completed(habit, habit_uid, completed_at)
        if streak_result.is_error:
            return Result.fail(streak_result)
        new_streak, last_completed, best_candidate = streak_result.value

        # Create completion record
        completion_uid = habit_completion_uid(user_uid, habit_uid, completed_at)
        completion = HabitCompletion(
            uid=completion_uid,
            habit_uid=habit_uid,
            user_uid=user_uid,
            completed_at=completed_at,
            quality=quality,
            duration_actual=duration_actual,
            notes=notes,
            created_at=now,
            updated_at=now,
        )
        create_result = await self.completions_backend.create(completion)
        if create_result.is_error:
            return Result.fail(create_result)

        # raw-write: system streak/stat propagation from a habit completion. Bypasses the
        # validated/event-firing service contract (HabitUpdateIntent → update_habit) on
        # purpose — _check_streak_milestones below owns the streak/milestone provenance
        # events. A plain dict literal is the honest type here.
        updates: dict[str, Any] = {
            "current_streak": new_streak,
            "best_streak": max(best_candidate, habit.best_streak),
            "total_completions": habit.total_completions + 1,
            "last_completed": last_completed,
        }
        if habit.is_identity_based():
            updates["identity_votes_cast"] = habit.identity_votes_cast + 1
        update_result = await self.habits_backend.update(habit_uid, updates)
        if update_result.is_error:
            return Result.fail(update_result)

        # Milestones after both writes — events describe persisted facts.
        await self._check_streak_milestones(habit, new_streak, habit.user_uid)

        self.logger.info(f"✅ Recorded completion {completion_uid} (streak={new_streak})")
        return Result.ok(completion)

    async def record_completions_bulk(
        self,
        habit_uids: list[str],
        user_uid: UserUID,
        completed_at: datetime | None = None,
    ) -> Result[list[HabitCompletion]]:
        """
        Record completions for multiple habits in a batch operation.

        More efficient than calling record_completion N times:
        - Single HabitCompletionBulk event vs N HabitCompleted events

        Args:
            habit_uids: List of habit UIDs to complete
            user_uid: User completing the habits
            completed_at: When habits were completed (default: now)

        Returns:
            Result[list[HabitCompletion]] with all created completion records
        """
        if not habit_uids:
            return Result.ok([])

        self.logger.info(f"Recording bulk completions for {len(habit_uids)} habits")

        completions: list[HabitCompletion] = []
        new_streak_records: list[str] = []
        milestones_reached: list[tuple[str, int]] = []
        now = completed_at or now_utc()

        for habit_uid in habit_uids:
            # Record each completion (without individual events)
            result = await self._record_completion_no_event(habit_uid, user_uid, now)
            if result.is_ok:
                completion, is_new_record, milestones = result.value
                completions.append(completion)
                if is_new_record:
                    new_streak_records.append(habit_uid)
                milestones_reached.extend(milestones)

        # Publish single bulk event for all completions
        if completions:
            from core.events.habit_events import HabitCompletionBulk

            event = HabitCompletionBulk(
                habit_uids=tuple(c.habit_uid for c in completions),
                user_uid=user_uid,
                new_streak_records=tuple(new_streak_records),
                milestones_reached=tuple(milestones_reached),
            )
            await publish_event(self.event_bus, event, self.logger)
            self.logger.info(
                f"✅ Bulk completed {len(completions)} habits "
                f"({len(new_streak_records)} new records, {len(milestones_reached)} milestones)"
            )

        return Result.ok(completions)

    async def _record_completion_no_event(
        self,
        habit_uid: str,
        user_uid: UserUID,
        completed_at: datetime,
    ) -> Result[tuple[HabitCompletion, bool, list[tuple[str, int]]]]:
        """
        Record a completion without publishing individual events.

        Used by record_completions_bulk for batch processing. Same write order
        as ``record_completion``: stats compute BEFORE any write, so a fallible
        backfill history read can never strand a stored completion node with
        stale statistics.

        Returns:
            Result containing (completion, is_new_streak_record,
            milestones_crossed) — one (habit_uid, tier) per threshold the
            streak crossed; a jump-capable recompute can cross several at once.
        """
        # Validate habit exists
        habit_result = await self.habits_backend.get(habit_uid)
        if habit_result.is_error or habit_result.value is None:
            return Result.fail(Errors.not_found(resource="Habit", identifier=habit_uid))

        habit = habit_result.value

        # Compute stats first (backfill-safe: an out-of-order completion never
        # regresses last_completed or breaks the streak — see the helper).
        streak_result = await self._streak_and_last_completed(habit, habit_uid, completed_at)
        if streak_result.is_error:
            return Result.fail(streak_result)
        new_streak, last_completed, best_candidate = streak_result.value
        is_new_record = best_candidate > habit.best_streak

        # Create completion record
        completion_uid = habit_completion_uid(user_uid, habit_uid, completed_at)
        now = now_utc()

        completion = HabitCompletion(
            uid=completion_uid,
            habit_uid=habit_uid,
            user_uid=user_uid,
            completed_at=completed_at,
            created_at=now,
            updated_at=now,
        )
        create_result = await self.completions_backend.create(completion)
        if create_result.is_error:
            return Result.fail(create_result)

        # Every threshold the streak crossed — a backfill recompute can jump
        # several tiers at once, and exact-equality would skip the interior
        # ones (mirrors _check_streak_milestones). Tuples carry the crossed
        # TIER, matching the badge handler's exact MILESTONE_BADGES lookup.
        milestones = [
            (habit_uid, tier)
            for tier in (7, 30, 100, 365)  # one_week / one_month / one_hundred / one_year
            if habit.current_streak < tier <= new_streak
        ]

        # raw-write: system streak/stat propagation from a habit completion. Bypasses the
        # validated/event-firing service contract (HabitUpdateIntent → update_habit) on
        # purpose — this completion path owns streak/milestone provenance events. A plain
        # dict literal is the honest type here.
        updates: dict[str, Any] = {
            "current_streak": new_streak,
            "best_streak": max(best_candidate, habit.best_streak),
            "total_completions": habit.total_completions + 1,
            "last_completed": last_completed,
            "updated_at": now,
        }
        if habit.is_identity_based():
            updates["identity_votes_cast"] = habit.identity_votes_cast + 1

        await self.habits_backend.update(habit_uid, updates)

        return Result.ok((completion, is_new_record, milestones))

    async def _streak_and_last_completed(
        self, habit: Habit, habit_uid: str, completed_at: datetime
    ) -> Result[tuple[int, datetime, int]]:
        """New (current_streak, last_completed, best_candidate) after a completion.

        In-order completions use the incremental delta formula
        (``_calculate_new_streak``) and advance ``last_completed``. A BACKFILLED
        completion — one dated before the habit's ``last_completed``, e.g. the
        calendar's per-day Mark Complete on an earlier pending day — must not
        regress ``last_completed``, and the delta formula cannot apply (it would
        read the negative gap as a broken streak); streaks are instead
        recomputed from stored completion history, so a backfill can BRIDGE two
        runs into one, never break one.

        ``best_candidate`` is the longest run this write is known to produce:
        the new current streak for in-order writes; for a backfill, ALSO the
        full run containing the backfilled day — a backfill can bridge two
        HISTORICAL runs that never reach the current tail, and ``best_streak``
        must still see that run. Milestone events stay keyed to the current
        streak only (historical badge archaeology is deliberately out of scope;
        the badge handler dedupes re-earned tiers anyway).
        """
        zone = current_zone()
        if habit.last_completed is not None and day_of(completed_at, zone) < day_of(
            habit.last_completed, zone
        ):
            tail = day_of(habit.last_completed, zone)
            backfill_day = day_of(completed_at, zone)
            # Widen the history window until the backfilled run's START is
            # inside it — a run touching the window floor may extend further
            # back, and best_candidate must measure the WHOLE bridged run
            # (Codex #915: a >365-day historical run would otherwise truncate).
            # The iteration cap bounds pathological corpora; exhausting it
            # under-reports conservatively (runs read shorter, never longer).
            floor = backfill_day - timedelta(days=365)
            days: set[date] = set()
            backfilled_run = 0
            for _ in range(20):
                days_result = await self._completed_days_window(habit_uid, floor, tail)
                if days_result.is_error:
                    return Result.fail(days_result)
                # Union in the day being completed: record_completion computes
                # stats BEFORE persisting the node (a no-op when the caller
                # runs post-write and the day is already stored).
                days = days_result.value | {backfill_day}
                run_top = backfill_day
                while run_top + timedelta(days=1) in days:
                    run_top += timedelta(days=1)
                backfilled_run = self._run_length_ending_at(days, run_top)
                run_start = run_top - timedelta(days=backfilled_run - 1)
                if run_start > floor:
                    break  # the run starts inside the window — fully measured
                floor -= timedelta(days=365)
            # Current run: consecutive days ending at the tail. max() guards the
            # fetch window (a >window live streak must not truncate) and any
            # pre-node-era completions missing from stored history.
            current = max(self._run_length_ending_at(days, tail), habit.current_streak)
            return Result.ok((current, habit.last_completed, max(backfilled_run, current)))
        new_streak = self._calculate_new_streak(habit, completed_at)
        return Result.ok((new_streak, completed_at, new_streak))

    async def _completed_days_window(
        self, habit_uid: str, floor: date, high: date
    ) -> Result[set[date]]:
        """Distinct completion days in [floor, high] from stored completions.

        Bounded fetch sized to the window (undercounting beyond the limit is
        conservative — runs read shorter, never longer). Tolerates the
        native/string ``completed_at`` temporal split.
        """
        completions = await self.get_completions_for_habit(
            habit_uid,
            start_date=floor,
            end_date=high,
            # One row per day matters; x2 absorbs pre-idempotency same-day
            # duplicates without starving the window.
            limit=max(1000, (high - floor).days * 2),
        )
        if completions.is_error:
            return Result.fail(completions)
        return Result.ok(self._completion_days(completions.value))

    @staticmethod
    def _completion_days(completions: list[HabitCompletion]) -> set[date]:
        """Distinct calendar days carrying a completion, in the current zone (native/string tolerant)."""
        zone = current_zone()
        days: set[date] = set()
        for c in completions:
            stamp = parse_stamp(c.completed_at)
            if isinstance(stamp, datetime):
                days.add(day_of(stamp, zone))
            elif isinstance(stamp, date):
                days.add(stamp)
        return days

    @staticmethod
    def _run_length_ending_at(days: set[date], anchor: date) -> int:
        """Length of the consecutive-day run in ``days`` ending at ``anchor``."""
        streak = 0
        day = anchor
        while day in days:
            streak += 1
            day -= timedelta(days=1)
        return streak

    def _calculate_new_streak(self, habit: Habit, completion_date: datetime) -> int:
        """Calculate new streak based on last completion (in-order completions only).

        Backfilled (out-of-order) completions never reach this formula — they are
        routed to ``_streak_ending_at`` by ``_streak_and_last_completed``.
        """
        if not habit.last_completed:
            return 1  # First completion

        zone = current_zone()
        days_since = (day_of(completion_date, zone) - day_of(habit.last_completed, zone)).days

        if days_since == 0:
            # Same day completion
            return habit.current_streak
        elif days_since == 1:
            # Consecutive day
            return habit.current_streak + 1
        else:
            # Streak broken
            return 1

    async def _check_streak_milestones(
        self, habit: Habit, new_streak: int, user_uid: UserUID
    ) -> None:
        """
        Check if new streak reaches a milestone and publish event.

        Milestones: 7 (one week), 30 (one month), 100 (one hundred), 365 (one year)
        """
        # Define milestones with their names
        milestones = {
            7: "one_week",
            30: "one_month",
            100: "one_hundred",
            365: "one_year",
        }

        old_streak = habit.current_streak

        # Publish every threshold the streak crossed. In-order completions step
        # +1 at a time (at most one exact crossing), but a bridging backfill can
        # jump several days at once — exact-equality matching would silently
        # skip the milestones inside the jump.
        for milestone_value, milestone_name in milestones.items():
            if old_streak < milestone_value <= new_streak:
                # Milestone reached! Publish event
                from core.events.habit_events import HabitStreakMilestone

                # streak_length carries the CROSSED TIER, not the raw streak:
                # the badge handler awards via an exact MILESTONE_BADGES lookup
                # on this field, and a bridging jump (e.g. 3 → 10) must still
                # land on the 7-day badge. Identical to the raw streak for
                # in-order +1 crossings.
                event = HabitStreakMilestone(
                    habit_uid=habit.uid,
                    user_uid=user_uid,
                    streak_length=milestone_value,
                    milestone_name=milestone_name,
                )
                await publish_event(self.event_bus, event, self.logger)

    # ========================================================================
    # COMPLETION QUERIES
    # ========================================================================

    async def get_completions_for_habit(
        self,
        habit_uid: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
    ) -> Result[list[HabitCompletion]]:
        """A habit's completions within the date range, most recent first.

        ``limit`` caps the result and says nothing about having done so. The read
        orders in the database, chronologically across both ``completed_at``
        storage shapes, so the cap drops the OLDEST rows: the end every caller
        here cares about. Callers that need completeness rather than recency bound
        the range (the cap then only truncates rows that were going to count) or
        read :meth:`get_all_completions_for_habit`.

        Backend: UniversalNeo4jBackend.find_by_date_range
        """
        self.logger.debug(f"Getting completions for habit {habit_uid}")
        return await self.completions_backend.find_by_date_range(
            start_date=start_date,
            end_date=end_date,
            date_field="completed_at",
            additional_filters={"habit_uid": habit_uid},
            limit=limit,
        )

    async def get_completions_for_habits(
        self, habit_uids: Sequence[str], start_date: date, end_date: date
    ) -> Result[list[HabitCompletion]]:
        """Every completion of any of the habits within the date range, read at once.

        The many-habit form of :meth:`get_completions_for_habit`: a completion
        belongs to the habit it names (``habit_uid``), and is inside the range
        when its instant falls on one of the days ``start_date`` … ``end_date``
        in the current zone (``local_day_bounds``). The caller groups by
        ``habit_uid``. No habit named issues no read.

        The answer is the whole set, whatever its size: a habit left out of it
        would read as having no completion in the range. A range holding fewer
        completions than a page (``QueryLimit.BULK``) is one backend read; past
        that the read walks the pages in the order of the completions' uids, a
        total order, so consecutive pages neither overlap nor skip. A range with no
        bounds in UTC (one ending on the calendar's last day, or starting on its
        first in a zone ahead of UTC) fails the read.

        Backend: UniversalNeo4jBackend.find_by
        """
        if not habit_uids:
            return Result.ok([])
        try:
            start_bound, end_bound = local_day_bounds(start_date, current_zone(), last_day=end_date)
        except OverflowError as e:
            return Result.fail(
                Errors.system(
                    f"The days {start_date} to {end_date} have no bounds in UTC",
                    exception=e,
                )
            )
        completions: list[HabitCompletion] = []
        while True:
            page = await self.completions_backend.find_by(
                limit=QueryLimit.BULK,
                offset=len(completions),
                sort_by="uid",
                habit_uid__in=list(habit_uids),
                completed_at__gte=start_bound.isoformat(),
                completed_at__lt=end_bound.isoformat(),
            )
            if page.is_error:
                return Result.fail(page)
            completions.extend(page.value)
            if len(page.value) < QueryLimit.BULK:
                return Result.ok(completions)

    async def _all_completions(
        self,
        scope: FilterParams,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Result[list[HabitCompletion]]:
        """Every completion in ``scope`` within the date range, most recent first.

        A single read caps at its limit and says nothing about it, so a scope past
        that cap would silently get a partial answer: a wrong number that does not
        look like a failure. This walks the pages instead. The read's order is
        total (``completed_at`` normalised across its storage shapes, then
        ``uid``), so consecutive pages neither overlap nor skip, and the pages
        concatenate into one chronological sequence.

        Backend: UniversalNeo4jBackend.find_by_date_range
        """
        out: list[HabitCompletion] = []
        offset = 0
        while True:
            page = await self.completions_backend.find_by_date_range(
                start_date=start_date,
                end_date=end_date,
                date_field="completed_at",
                additional_filters=scope,
                limit=QueryLimit.BULK,
                offset=offset,
            )
            if page.is_error:
                return Result.fail(page)
            out.extend(page.value)
            if len(page.value) < QueryLimit.BULK:
                break
            offset += QueryLimit.BULK
        return Result.ok(out)

    async def get_all_completions_for_habit(self, habit_uid: str) -> Result[list[HabitCompletion]]:
        """One habit's COMPLETE completion history, most recent first.

        Uncapped and unwindowed. Callers that need a window over the whole
        history apply it in Python, where the mapper has already turned both
        ``completed_at`` storage shapes into ``datetime``. Costs a single query
        for any habit under ``QueryLimit.BULK`` completions (nearly three years of
        daily practice) and stays correct past it.
        """
        return await self._all_completions({"habit_uid": habit_uid})

    async def get_today_completions(self, user_uid: UserUID) -> Result[list[dict[str, Any]]]:
        """
        Get all habit completions for today for a user.

        Args:
            user_uid: User identifier

        Returns list of dicts with habit details + completion info.
        """
        today = today_in(current_zone())
        completions_result = await self._all_completions(
            {"user_uid": user_uid}, start_date=today, end_date=today
        )
        if completions_result.is_error:
            return Result.fail(completions_result)

        # Group by habit (one habit can be completed several times a day). The
        # read is newest first, so each group is too.
        by_habit: dict[str, list[HabitCompletion]] = {}
        for completion in completions_result.value:
            by_habit.setdefault(completion.habit_uid, []).append(completion)

        result: list[dict[str, Any]] = []
        for habit_uid, group in by_habit.items():
            habit_result = await self.habits_backend.get(habit_uid)
            if habit_result.is_error:
                return Result.fail(habit_result)

            result.append(
                {
                    "habit": habit_result.value,
                    "completions_today": len(group),
                    "latest_completion": group[0],
                    "total_quality_today": sum(c.quality or 0 for c in group),
                    "completed": True,
                }
            )

        return Result.ok(result)

    async def calculate_completed_today_count(self, user_uid: UserUID) -> Result[int]:
        """Calculate how many habits user completed today.

        Args:
            user_uid: User identifier
        """
        today_result = await self.get_today_completions(user_uid)
        if today_result.is_error:
            return Result.fail(today_result)

        return Result.ok(len(today_result.value))

    # ========================================================================
    # ANALYTICS
    # ========================================================================

    async def get_completion_stats(self, habit_uid: str, days: int = 30) -> Result[dict[str, Any]]:
        """Get completion statistics for a habit over a period."""
        end_date = today_in(current_zone())
        start_date = end_date - timedelta(days=days)

        completions_result = await self.get_completions_for_habit(
            habit_uid, start_date=start_date, end_date=end_date
        )

        if completions_result.is_error:
            return Result.fail(completions_result)

        completions = completions_result.value

        # Calculate statistics
        stats = {
            "habit_uid": habit_uid,
            "period_days": days,
            "total_completions": len(completions),
            "completion_rate": len(completions) / days if days > 0 else 0,
            "average_quality": sum(c.quality or 0 for c in completions) / len(completions)
            if completions and any(c.quality for c in completions)
            else None,
            "high_quality_count": sum(1 for c in completions if c.is_high_quality()),
            "excellent_quality_count": sum(1 for c in completions if c.is_excellent_quality()),
            "completion_dates": [
                day_of(c.completed_at, current_zone()).isoformat() for c in completions
            ],
            "notes_count": sum(1 for c in completions if c.has_meaningful_notes()),
        }

        return Result.ok(stats)

    async def get_badge_progress(self, user_uid: UserUID) -> Result[dict[str, Any]]:
        """
        Calculate badge progress, merging persisted badges with computed progress.

        Streak, completion, quality, and identity badges are persisted to Neo4j
        as Achievement nodes by HabitEventHandlerService. This method computes
        live progress values and enriches them with persisted earned_at dates.

        Args:
            user_uid: User identifier

        Badges include:
        - Streak badges (7, 30, 100, 365 days)
        - Completion badges (10, 50, 100, 500 habits)
        - Quality badges (100 high-quality completions)
        - Identity badges (50 identity votes cast)
        """
        habits_result = await find_all_by(
            self.habits_backend, self.logger, "Habit badge progress", user_uid=user_uid
        )
        if habits_result.is_error:
            return Result.fail(habits_result)

        # Calculate badge progress
        max_streak = 0
        total_completions = 0
        total_identity_votes = 0
        high_quality_completions = 0

        for habit in habits_result.value:
            max_streak = max(max_streak, habit.current_streak)
            total_completions += habit.total_completions

            if habit.is_identity_based():
                total_identity_votes += habit.identity_votes_cast

        # Counted in Cypher, not by fetching rows: the quality badge threshold is
        # 100 and any row limit here silently caps the count below it. This is the
        # `(user)-[:OWNS]->(:HabitCompletion)` aggregate that the owner field added
        # in this PR makes correct for the first time.
        stats_result = await self.habits_backend.get_user_badge_stats(user_uid)
        if stats_result.is_error:
            return Result.fail(stats_result)
        raw_hq = stats_result.value.get("high_quality_completions", 0)
        high_quality_completions = int(raw_hq) if isinstance(raw_hq, int | float) else 0

        # Fetch persisted badges to get earned_at dates
        earned_badge_ids: set[str] = set()
        badges_result = await self.habits_backend.get_user_badges(user_uid)
        if badges_result.is_ok:
            for badge_record in badges_result.value:
                earned_badge_ids.add(neo4j_str(badge_record, "badge_id", ""))

        def _badge_entry(badge_id: str, current: int | float, target: int) -> dict[str, Any]:
            """Build badge progress dict, marking as unlocked if persisted OR threshold met."""
            unlocked = current >= target or badge_id in earned_badge_ids
            return {"unlocked": unlocked, "progress": min(current / target, 1.0)}

        badge_progress: dict[str, Any] = {
            "streaks": {
                "current_max_streak": max_streak,
                "week_warrior": _badge_entry("habit_week_warrior", max_streak, 7),
                "month_master": _badge_entry("habit_month_master", max_streak, 30),
                "century_champion": _badge_entry("habit_century_champion", max_streak, 100),
                "year_legend": _badge_entry("habit_year_legend", max_streak, 365),
            },
            "completions": {
                "total_completions": total_completions,
                "getting_started": _badge_entry("getting_started", total_completions, 10),
                "habit_builder": _badge_entry("habit_builder", total_completions, 50),
                "century_club": _badge_entry("century_club", total_completions, 100),
                "habit_master": _badge_entry("habit_master", total_completions, 500),
            },
            "quality": {
                "high_quality_count": high_quality_completions,
                "quality_focused": _badge_entry("quality_focused", high_quality_completions, 100),
            },
            "identity": {
                "total_identity_votes": total_identity_votes,
                "identity_seeker": _badge_entry("identity_established", total_identity_votes, 50),
            },
            # Persisted badge IDs for UI consumption
            "earned_badge_ids": list(earned_badge_ids),
        }

        return Result.ok(badge_progress)

    # ========================================================================
    # EXPORT
    # ========================================================================

    async def export_completion_history(
        self,
        user_uid: UserUID,
        start_date: date | None = None,
        end_date: date | None = None,
        format: str = "csv",
    ) -> Result[str]:
        """
        Export completion history for a user.

        Args:
            user_uid: User to export for
            start_date: Start date filter (optional)
            end_date: End date filter (optional)
            format: Export format ("csv" or "json")

        Returns:
            Result[str] with exported data as string
        """
        if format not in ("csv", "json"):
            return Result.fail(
                Errors.validation(
                    message=f"Unsupported export format: {format}", field="format", value=format
                )
            )

        paged = await self._all_completions(
            {"user_uid": user_uid}, start_date=start_date, end_date=end_date
        )
        if paged.is_error:
            return Result.fail(paged)

        # The read is newest first; an export reads oldest first.
        completions = paged.value[::-1]

        if format == "csv":
            return self._export_csv(completions)
        return self._export_json(completions)

    def _export_csv(self, completions: list[HabitCompletion]) -> Result[str]:
        """Export completions as CSV. Delegates to presentation layer."""
        return Result.ok(export_completions_csv(completions))

    def _export_json(self, completions: list[HabitCompletion]) -> Result[str]:
        """Export completions as JSON. Delegates to presentation layer."""
        return Result.ok(export_completions_json(completions))
