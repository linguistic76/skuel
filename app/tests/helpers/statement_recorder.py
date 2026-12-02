"""Count the statements one read sends, and none another task sends.

A statement counts when the read's own task, or a task the read started, sends it
through ``AsyncSession.run`` or a transaction's ``run``. Another task's statement is
not the read's: once an earlier module has booted the app, the app's graph-health
poller sends statements on the same event loop every five minutes, and
``tests/integration/test_batched_relationship_reads.py::TestTheRecorder`` holds that a
pass of it inside a window is not counted.

Usage, in an integration test module::

    @pytest.fixture
    def statements(monkeypatch) -> StatementRecorder:
        return record_statements(monkeypatch)


    result, count = await statements.measure(lambda: service.read(...))
"""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

import pytest
from neo4j import AsyncManagedTransaction, AsyncSession, AsyncTransaction

# The statements of the read being measured, None outside ``StatementRecorder.measure``.
# asyncio copies the current context into a task when the task is created, so a task the
# read starts (a gathered sub-read) appends here and a task created anywhere else — before
# the window opened, by another caller — sees None.
_WINDOW: ContextVar[list[str] | None] = ContextVar("statement_window", default=None)

# Every async class a statement is sent through: the auto-commit session, the explicit
# transaction, and the managed one (``execute_read``, ``execute_write``, ``execute_query``).
_SENDING_CLASSES = (AsyncSession, AsyncTransaction, AsyncManagedTransaction)


class StatementRecorder:
    """Counts the statements one read sends, and none another task sends."""

    async def statements_of[T](self, read: Callable[[], Awaitable[T]]) -> tuple[T, list[str]]:
        """Run ``read``; return its result and the text of each statement it sent."""
        sent: list[str] = []
        token = _WINDOW.set(sent)
        try:
            result = await read()
        finally:
            _WINDOW.reset(token)
        assert sent, "the read sent no statement the recorder saw"
        return result, sent

    async def measure[T](self, read: Callable[[], Awaitable[T]]) -> tuple[T, int]:
        """Run ``read``; return its result and the number of statements it sent."""
        result, sent = await self.statements_of(read)
        return result, len(sent)


def _noting(
    send: Callable[..., Awaitable[Any]],  # boundary: neo4j's run, forwarded verbatim
    note: Callable[[str], None],
) -> Callable[..., Awaitable[Any]]:  # boundary: neo4j's run
    # boundary: neo4j's run — the query, parameters and options, forwarded verbatim
    async def run(self: object, query: Any, *args: Any, **kwargs: Any) -> Any:
        note(str(getattr(query, "text", query)))
        return await send(self, query, *args, **kwargs)

    return run


def before_each_statement(monkeypatch: pytest.MonkeyPatch, note: Callable[[str], None]) -> None:
    """Call ``note`` with each statement's text, in the sending task, before it is sent."""
    for cls in _SENDING_CLASSES:
        monkeypatch.setattr(cls, "run", _noting(cls.run, note))


def _note_in_the_window(query: str) -> None:
    window = _WINDOW.get()
    if window is not None:
        window.append(query)


def record_statements(monkeypatch: pytest.MonkeyPatch) -> StatementRecorder:
    """The recorder; ``measure`` and ``statements_of`` are the only windows it counts in."""
    before_each_statement(monkeypatch, _note_in_the_window)
    return StatementRecorder()
