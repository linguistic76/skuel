"""What a period's report may count and list — one predicate set, two consumers.

The rich context hands both the report generator's mapper and the admin
snapshot the CURRENT inventory (open tasks, active goals, alive habits,
pending choices, every principle) plus what was touched since the period's
start — with no upper bound, because the mapper's own stamps are the bound.
A report of a closed period must therefore decide, per row, whether the
entity belongs to that period at all: created no later than its end, a task
completed inside it or open at its end, an event dated inside it. Those
verdicts live here so the generator and the snapshot cannot drift apart.

Each row's entity is its model (the rich context's executor read it), so a stamp
is a ``datetime`` or a bare ``date``; every comparison runs on aware UTC instants
(``instant_of``), a bare date read as its first instant in the report user's
zone. An entity created with no stored ``created_at`` reads as created when it
was read (the model's default).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from core.models.enums import EntityStatus
from core.utils.timestamp_helpers import as_utc, day_of, instant_of
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from core.models.entity import Entity
    from core.models.event.event import Event
    from core.models.task.task import Task


def moment_of(stamp: object) -> datetime | None:
    """A stored stamp as an aware UTC instant — a bare date is its first instant.

    A bare date — a ``date``, or a date-only string such as a task's
    ``completion_date`` — is a day on the report user's calendar, so its first
    instant is that day's start in the current zone (the report user's), the
    zone the period's own bounds are drawn in (``resolve_report_period``).
    """
    return instant_of(stamp, current_zone())


@dataclass(frozen=True)
class PeriodEligibility:
    """The period's bounds, and what they admit.

    ``window_start`` / ``window_end`` bound the counts (the data cutoff is the
    end); ``period_end`` is the period's own end, which is later than the
    cutoff exactly when the report is partial. All aware UTC, ``None`` = open.
    """

    window_start: datetime | None
    window_end: datetime | None
    period_end: datetime | None

    @classmethod
    def for_window(
        cls, window_start: datetime, window_end: datetime, period_end: datetime | None = None
    ) -> PeriodEligibility:
        """Bounds from the report's window; ``period_end`` defaults to the window's end."""
        ceiling = as_utc(window_end)
        return cls(
            window_start=as_utc(window_start),
            window_end=ceiling,
            period_end=as_utc(period_end) if period_end is not None else ceiling,
        )

    def in_period(self, stamp: object) -> bool:
        """Whether a stamp falls inside [window_start, window_end]; no stamp, no."""
        moment = moment_of(stamp)
        if moment is None:
            return False
        return (self.window_start is None or moment >= self.window_start) and (
            self.window_end is None or moment <= self.window_end
        )

    def existed_by_end(self, entity: Entity) -> bool:
        """Created no later than the period's end — the inventory a closed
        period's report may list at all."""
        created = moment_of(entity.created_at)
        return not (
            created is not None and self.period_end is not None and created > self.period_end
        )

    def open_at_end(self, task: Task) -> bool:
        """Open at the period's end, as far as the task's stamps can tell: existed
        by then and either non-terminal now, or terminal with its terminal stamp
        (``completion_date``, else ``updated_at``) after the end. A task closed
        before the period and merely edited after it reads as open — the named
        approximation a report's metadata records."""
        if not self.existed_by_end(task):
            return False
        if not task.status.is_terminal():
            return True
        closed_at = moment_of(task.completion_date) or moment_of(task.updated_at)
        return closed_at is not None and self.period_end is not None and closed_at > self.period_end

    def completed_in_period(self, task: Task) -> bool:
        """A task completed inside the period: status completed and its
        ``completion_date`` in the window (a completion re-edited later is not)."""
        return task.status == EntityStatus.COMPLETED and self.in_period(task.completion_date)

    def task_in_play(self, task: Task) -> bool:
        """The period's task denominator: completed in it, or open at its end."""
        return self.completed_in_period(task) or self.open_at_end(task)

    def event_in_window(self, event: Event) -> bool:
        """An event dated inside the window — the rich query selects every event
        from the start on, so a scheduled future event must not read as attended.
        An undated event is kept."""
        event_day = event.event_date
        if event_day is None:
            return True
        zone = current_zone()
        if self.window_start is not None and event_day < day_of(self.window_start, zone):
            return False
        return not (self.window_end is not None and event_day > day_of(self.window_end, zone))


__all__ = ["PeriodEligibility", "moment_of"]
