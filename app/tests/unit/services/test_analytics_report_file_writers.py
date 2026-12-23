"""Reading a report writes no file; the milestone handlers write one.

``AnalyticsService.generate_report`` and its three period wrappers compute a report and
return it. They are what the Analytics page's view door calls, and they write nothing.
``AnalyticsService._save_report`` is the service's one file writer, and its callers are
the three milestone handlers (goal achieved, learning path completed, habit streak
milestone).

Each test gives the service its own empty directory. A test that expects no file then
hands the report to the writer itself and reads the file in that same directory: the
directory read is the one the service writes to.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

import pytest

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
# The milestone handlers write one file each
# --------------------------------------------------------------------------------------


def _goal_achieved() -> GoalAchieved:
    return GoalAchieved(goal_uid="goal_report_files", user_uid=USER)


def _path_completed() -> LearningPathCompleted:
    return LearningPathCompleted(path_uid="lp.report-files", user_uid=USER, kus_mastered=3)


def _streak(days: int) -> HabitStreakMilestone:
    return HabitStreakMilestone(
        habit_uid="habit_report_files", user_uid=USER, streak_length=days, milestone_name="streak"
    )


async def _handle(service: AnalyticsService, event: object) -> None:
    if isinstance(event, GoalAchieved):
        await service.handle_goal_achieved(event)
    elif isinstance(event, LearningPathCompleted):
        await service.handle_learning_path_completed(event)
    else:
        await service.handle_habit_streak_milestone(event)


@pytest.mark.parametrize(
    ("event", "folder"),
    [
        (_goal_achieved(), AnalyticsDomain.GOALS),
        (_path_completed(), AnalyticsDomain.TASKS),
        (_streak(7), AnalyticsDomain.HABITS),
        (_streak(30), AnalyticsDomain.HABITS),
        (_streak(100), AnalyticsDomain.HABITS),
        (_streak(365), AnalyticsDomain.HABITS),
    ],
)
async def test_a_milestone_saves_one_report_in_its_domains_folder(
    event: object, folder: AnalyticsDomain, tmp_path: Path
) -> None:
    service = _service(tmp_path)

    await _handle(service, event)

    saved = list(tmp_path.rglob("*.md"))
    assert len(saved) == 1, _files(tmp_path)
    assert saved[0].parent == tmp_path / folder.value
    assert saved[0].read_text().startswith(f"# {folder.get_label()} Report - ")


async def test_a_streak_that_is_no_major_milestone_saves_nothing(tmp_path: Path) -> None:
    service = _service(tmp_path)

    await service.handle_habit_streak_milestone(_streak(15))

    assert _files(tmp_path) == []


@pytest.mark.parametrize("event", [_goal_achieved(), _path_completed(), _streak(7)])
async def test_a_milestone_whose_report_fails_saves_nothing(event: object, tmp_path: Path) -> None:
    service = _service(tmp_path, read=_Unreadable())

    await _handle(service, event)

    assert _files(tmp_path) == []
