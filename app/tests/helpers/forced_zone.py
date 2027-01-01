"""Run a block with the process's local zone forced.

A process runs in its host's zone: UTC on a CI runner, whatever the laptop is on
locally. A test that the host's zone plays no part in a result passes on UTC with a
naive clock read in the code, so it moves the process off UTC first: ``TZ`` set and
``time.tzset()`` called, both restored when the block exits, whatever it raised.

    with forced_zone("Asia/Bangkok"):
        task = Task(uid="task.x", title="x", user_uid="user_x")
    assert task.created_at.utcoffset() == timedelta(0)  # a naive now has no offset

See: /docs/decisions/ADR-089-instants-utc-days-in-a-zone.md
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

import pytest


@contextmanager
def forced_zone(zone: str) -> Iterator[None]:
    """Set the process's local zone to ``zone`` (an IANA name) for the block."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", zone)
        time.tzset()
        try:
            yield
        finally:
            patch.undo()
            time.tzset()
