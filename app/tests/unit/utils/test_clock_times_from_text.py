"""A time of day written as text reads as that time, with no day and no offset beside it.

Two readers take one: the mapper's (``convert_neo4j_time``), which answers its default for
text that names no time, and the event list's sort key (``get_event_sort_datetime``), which
reads the start as midnight then.
"""

from __future__ import annotations

from datetime import date, datetime, time
from types import SimpleNamespace

import pytest

from core.utils.neo4j_temporal import convert_neo4j_time
from core.utils.sort_functions import get_event_sort_datetime

DAY = date(2027, 1, 2)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("09:30:15", time(9, 30, 15)),
        ("09:30", time(9, 30)),
        ("00:00", time(0, 0)),
        ("24:00", None),
        ("09:60", None),
        ("09:30:15+07:00", None),
        ("2027-01-02T09:30", None),
        ("", None),
        ("nine", None),
    ],
)
def test_a_stored_time_reads_as_written_or_as_the_default(text: str, expected: time | None) -> None:
    assert convert_neo4j_time(text) == expected
    assert convert_neo4j_time(text, default=time(7, 0)) == (expected or time(7, 0))


@pytest.mark.parametrize(
    ("start", "expected"),
    [("09:30:15", time(9, 30, 15)), ("nine", time(0, 0)), (time(9, 30), time(9, 30))],
)
def test_an_event_sorts_at_the_start_its_text_names(start: object, expected: time) -> None:
    event = SimpleNamespace(event_date=DAY, start_time=start)

    assert get_event_sort_datetime(event) == datetime.combine(DAY, expected)
