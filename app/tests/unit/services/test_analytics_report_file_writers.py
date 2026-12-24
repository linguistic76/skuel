"""The analytics service writes no file: not a read, not a milestone, not its construction.

``AnalyticsService.generate_report`` and its three period wrappers compute a report and
return it. They are what the Analytics page's view door and download door call, and they
write nothing. The three milestone handlers (goal achieved, learning path completed,
habit streak milestone) are subscribed and staged: a milestone published on the bus
generates no report and saves no file. ``AnalyticsService._save_report`` is the
service's one file writer, staged with no caller; it makes the folder it writes to, so
constructing the service makes no directory.

Each test gives the service its own empty directory. A test that expects no file then
hands a report to the writer itself and reads the file in that same directory: the
directory read is the one the service writes to.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

import pytest

from adapters.infrastructure.event_bus import InMemoryEventBus
from core.events import publish_event
from core.events.goal_events import GoalAchieved
from core.events.habit_events import HabitStreakMilestone
from core.events.learning_events import LearningPathCompleted
from core.models.enums import AnalyticsDomain
from core.services.analytics_service import AnalyticsService
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from pathlib import Path

    from core.models.analytics import AnalyticsSummary

pytestmark = pytest.mark.asyncio

USER = "user_report_files"
START = date(2027, 1, 4)
END = date(2027, 1, 10)


class _NothingOwned:
    """A domain facade whose user owns nothing: each metric answers its zeros. It
    stands for any of the six facades, so it answers under each one's read."""

    async def _everything(self, user_uid: str) -> Result[list[Any]]:  # boundary: any Activity model
        return Result.ok([])

    get_user_tasks = _everything
    get_user_habits = _everything
    get_user_goals = _everything
    get_user_events = _everything
    get_user_choices = _everything
    get_user_principles = _everything


class _Unreadable:
    """A domain facade whose read fails, under each of the six facades' names."""

    async def _everything(self, user_uid: str) -> Result[list[Any]]:  # boundary: any Activity model
        return Result.fail(Errors.database("find_all_by", "unreadable"))

    get_user_tasks = _everything
    get_user_habits = _everything
    get_user_goals = _everything
    get_user_events = _everything
    get_user_choices = _everything
    get_user_principles = _everything


def _service(reports: Path, *, read: object | None = None) -> AnalyticsService:
    read = read or _NothingOwned()
    service = AnalyticsService(
        tasks_service=read,
        habits_service=read,
        goals_service=read,
        events_service=read,
        choices_service=read,
        principle_service=read,
        report_dir=reports,
    )
    assert service.report_dir == reports
    assert _files(reports) == []
    return service


def _files(reports: Path) -> list[Path]:
    """Everything under the report directory, folders included."""
    return sorted(reports.rglob("*"))


def _saved(reports: Path) -> list[str]:
    """Each saved report, as ``folder/file``."""
    return sorted(f"{path.parent.name}/{path.name}" for path in reports.rglob("*.md"))


def _the_writer_fills_this_directory(
    service: AnalyticsService, report: AnalyticsSummary, reports: Path
) -> None:
    """Hand ``report`` to the writer and read its file under ``reports``."""
    service._save_report(report)
    name = f"{report.analytics_domain.value}/{report.period_start:%Y%m%d}_{report.uid}.md"
    assert _saved(reports) == [name]
    assert (reports / name).read_text() == report.markdown_content


# --------------------------------------------------------------------------------------
# A read writes nothing
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("domain", list(AnalyticsDomain))
async def test_generating_a_report_writes_no_file(domain: AnalyticsDomain, tmp_path: Path) -> None:
    service = _service(tmp_path)

    result = await service.generate_report(USER, domain, START, END)

    assert result.is_ok, result
    report = result.value
    assert report.analytics_domain is domain
    assert report.markdown_content.startswith(f"# {report.title}")
    assert _files(tmp_path) == []
    _the_writer_fills_this_directory(service, report, tmp_path)


@pytest.mark.parametrize("domain", list(AnalyticsDomain))
async def test_each_period_wrapper_writes_no_file(domain: AnalyticsDomain, tmp_path: Path) -> None:
    service = _service(tmp_path)

    reports = [
        await service.generate_weekly_report(USER, domain, START),
        await service.generate_weekly_report(USER, domain),
        await service.generate_monthly_report(USER, domain, 2027, 1),
        await service.generate_yearly_report(USER, domain, 2027),
    ]

    assert all(result.is_ok for result in reports), reports
    assert [(r.value.period_start, r.value.period_end) for r in (reports[0], *reports[2:])] == [
        (START, END),
        (date(2027, 1, 1), date(2027, 1, 31)),
        (date(2027, 1, 1), date(2027, 12, 31)),
    ]
    assert _files(tmp_path) == []
    _the_writer_fills_this_directory(service, reports[0].value, tmp_path)


async def test_a_report_that_fails_writes_no_file(tmp_path: Path) -> None:
    service = _service(tmp_path, read=_Unreadable())

    result = await service.generate_report(USER, AnalyticsDomain.TASKS, START, END)

    assert result.is_error
    assert _files(tmp_path) == []


# --------------------------------------------------------------------------------------
# A milestone generates no report and writes nothing
# --------------------------------------------------------------------------------------


def _goal_achieved() -> GoalAchieved:
    return GoalAchieved(goal_uid="goal_report_files", user_uid=USER)


def _path_completed() -> LearningPathCompleted:
    return LearningPathCompleted(path_uid="lp.report-files", user_uid=USER, kus_mastered=3)


def _streak(days: int) -> HabitStreakMilestone:
    return HabitStreakMilestone(
        habit_uid="habit_report_files", user_uid=USER, streak_length=days, milestone_name="streak"
    )


def _subscribed(service: AnalyticsService) -> InMemoryEventBus:
    """A bus the three handlers are subscribed on, as the bootstrap subscribes them."""
    bus = InMemoryEventBus()
    bus.subscribe(GoalAchieved, service.handle_goal_achieved)
    bus.subscribe(LearningPathCompleted, service.handle_learning_path_completed)
    bus.subscribe(HabitStreakMilestone, service.handle_habit_streak_milestone)
    return bus


def _reports_generated(service: AnalyticsService, patch: pytest.MonkeyPatch) -> list[object]:
    """The domain of each report the service is asked for from here on."""
    asked: list[object] = []
    generate = service.generate_report

    async def recorded(
        user_uid: str, analytics_domain: AnalyticsDomain, period_start: date, period_end: date
    ) -> Result[AnalyticsSummary]:
        asked.append(analytics_domain)
        return await generate(user_uid, analytics_domain, period_start, period_end)

    patch.setattr(service, "generate_report", recorded)
    return asked


@pytest.mark.parametrize(
    "event",
    [
        _goal_achieved(),
        _path_completed(),
        _streak(7),
        _streak(15),
        _streak(30),
        _streak(100),
        _streak(365),
    ],
)
async def test_a_milestone_generates_no_report_and_saves_no_file(
    event: GoalAchieved | LearningPathCompleted | HabitStreakMilestone,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service(tmp_path)
    bus = _subscribed(service)
    asked = _reports_generated(service, monkeypatch)
    assert bus.get_handler_count(type(event)) == 1

    assert await publish_event(bus, event)
    await bus.wait_for_pending_tasks(timeout_seconds=5)

    assert asked == []
    assert _files(tmp_path) == []
    # The recorder sees a report asked for, and the directory read is the writer's.
    result = await service.generate_report(USER, AnalyticsDomain.GOALS, START, END)
    assert asked == [AnalyticsDomain.GOALS]
    _the_writer_fills_this_directory(service, result.value, tmp_path)


# --------------------------------------------------------------------------------------
# Constructing the service makes no directory; the writer makes its own
# --------------------------------------------------------------------------------------


async def test_constructing_the_service_makes_no_directory_and_the_writer_makes_its_own(
    tmp_path: Path,
) -> None:
    reports = tmp_path / "not" / "made"
    read = _NothingOwned()

    service = AnalyticsService(tasks_service=read, report_dir=reports)

    assert service.report_dir == reports
    assert _files(tmp_path) == []
    result = await service.generate_report(USER, AnalyticsDomain.TASKS, START, END)
    assert _files(tmp_path) == []
    _the_writer_fills_this_directory(service, result.value, reports)


async def test_the_default_directory_is_named_and_not_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[Path] = []

    def record(self: Path, *args: object, **kwargs: object) -> None:
        made.append(self)

    monkeypatch.setattr("pathlib.Path.mkdir", record)

    service = AnalyticsService()

    assert service.report_dir.parts[-2:] == ("data", "reports")
    assert made == []
