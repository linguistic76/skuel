"""What the Analytics report tests share: the report directory read, the writer's
control, and the markdown a result card shows.

A test that says "no file was written" reads the directory the composed analytics
service holds, and then hands a report to the service's writer itself: the file lands
in that same directory, so the place the test looked is where a file would be.
"""

from __future__ import annotations

import re
from datetime import date
from html import unescape
from typing import TYPE_CHECKING, Any

from core.models.enums import AnalyticsDomain

if TYPE_CHECKING:
    from pathlib import Path

#: The report's two lines that name the minute it was made.
_GENERATED = re.compile(r"^\*\*Generated\*\*: \d{4}-\d{2}-\d{2} \d{2}:\d{2}$", re.MULTILINE)
_PERIOD = re.compile(r"^\*\*Period\*\*: (\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})$", re.MULTILINE)
_CARD_MARKDOWN = re.compile(
    r'<div class="whitespace-pre-wrap leading-relaxed text-foreground">(.*?)</div>', re.DOTALL
)


def files(analytics: Any, reports: Path) -> list[Path]:  # boundary: the composed AnalyticsService
    """Everything under ``reports``, folders included, which is where the app saves."""
    assert analytics.report_dir == reports
    return sorted(reports.rglob("*"))


async def the_writer_fills_this_directory(
    analytics: Any,  # boundary: the composed AnalyticsService
    user_uid: str,
    reports: Path,
) -> None:
    """Hand a report to the service's writer and read its file under ``reports``."""
    before = files(analytics, reports)
    result = await analytics.generate_report(
        user_uid, AnalyticsDomain.GOALS, date(2027, 1, 4), date(2027, 1, 10)
    )
    assert result.is_ok, result
    report = result.value
    assert files(analytics, reports) == before

    analytics._save_report(report)

    saved = reports / AnalyticsDomain.GOALS.value / f"20270104_{report.uid}.md"
    assert saved.read_text() == report.markdown_content
    after = [path for path in files(analytics, reports) if path.is_file()]
    assert saved in after
    assert len(after) == len([path for path in before if path.is_file()]) + 1


def card_markdown(card: str) -> str:
    """The report's markdown as the result card holds it, behind its toggle."""
    shown = _CARD_MARKDOWN.search(card)
    assert shown is not None, card[:300]
    return unescape(shown.group(1))


def period_of(markdown: str) -> tuple[date, date]:
    """The first and last day the report's own ``Period`` line names."""
    period = _PERIOD.search(markdown)
    assert period is not None, markdown[:300]
    return date.fromisoformat(period.group(1)), date.fromisoformat(period.group(2))


def without_its_minute(markdown: str) -> str:
    """The report with the minute it was made taken out: two answers to one request
    made either side of a minute are the same report."""
    assert len(_GENERATED.findall(markdown)) == 1, markdown[:300]
    return _GENERATED.sub("**Generated**:", markdown)
