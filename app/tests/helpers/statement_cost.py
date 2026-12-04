"""What the statements one read sends cost the graph, planned afresh.

``statements_sent_by`` runs a read and keeps each statement it sent with its parameters: the
read's own task and the tasks it starts, never another task's (the window
``statement_recorder`` keeps, for the same reason: the app's graph-health poller sends
statements on the same event loop). ``profile`` plans one statement afresh from the statistics
the server holds (``CYPHER replan=force``), runs it under ``PROFILE`` in a read transaction it
rolls back (a statement that writes is refused there, never sent twice), and returns its db
hits and the operators its plan starts from;
``profiles_from_fresh_statistics`` first re-samples every index (``db.prepareForReplanning()``).

Usage, in an integration test module::

    _, sent = await statements_sent_by(lambda: client.get("/some/page"))
    costs = await profiles_from_fresh_statistics(driver, sent)
    assert sum(cost.db_hits for cost in costs) < bound, [
        cost.leaves for cost in costs
    ]
"""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import pytest
from neo4j import (
    READ_ACCESS,
    WRITE_ACCESS,
    AsyncDriver,
    AsyncManagedTransaction,
    AsyncSession,
    AsyncTransaction,
)
from neo4j.exceptions import ClientError

#: A statement's text and the parameters it was sent with.
type SentStatement = tuple[str, dict[str, Any]]  # boundary: whatever parameters a read sends

# The statements of the read being captured, None outside ``statements_sent_by``. asyncio copies
# the current context into a task when the task is created, so a task the read starts appends
# here and a task created anywhere else sees None.
_WINDOW: ContextVar[list[SentStatement] | None] = ContextVar("statement_cost_window", default=None)

# Every async class a statement is sent through: the auto-commit session, the explicit
# transaction, and the managed one (``execute_read``, ``execute_write``, ``execute_query``).
_SENDING_CLASSES = (AsyncSession, AsyncTransaction, AsyncManagedTransaction)

# The options neo4j's run takes beside a statement's parameters.
_RUN_OPTIONS = ("timeout", "metadata", "parameters")


def _keeping(
    send: Callable[..., Awaitable[Any]],  # boundary: neo4j's run, forwarded verbatim
) -> Callable[..., Awaitable[Any]]:  # boundary: neo4j's run
    # boundary: the query, parameters and options neo4j's run takes, forwarded verbatim
    async def run(self: object, query: Any, *args: Any, **kwargs: Any) -> Any:
        window = _WINDOW.get()
        if window is not None:
            # boundary: the statement's parameters, whatever the read sends
            params: dict[str, Any] = dict(args[0]) if args and isinstance(args[0], dict) else {}
            params |= kwargs.get("parameters") or {}
            params |= {k: v for k, v in kwargs.items() if k not in _RUN_OPTIONS}
            window.append((str(getattr(query, "text", query)), params))
        return await send(self, query, *args, **kwargs)

    return run


async def statements_sent_by[T](
    read: Callable[[], Awaitable[T]],
) -> tuple[T, list[SentStatement]]:
    """Run ``read``; return its result and each statement it sent, with its parameters."""
    sent: list[SentStatement] = []
    with pytest.MonkeyPatch.context() as patch:
        for cls in _SENDING_CLASSES:
            patch.setattr(cls, "run", _keeping(cls.run))
        token = _WINDOW.set(sent)
        try:
            result = await read()
        finally:
            _WINDOW.reset(token)
    assert sent, "the read sent no statement"
    return result, sent


@dataclass(frozen=True)
class Profile:
    """One statement's profiled run: its db hits, summed over its plan, the operators its plan
    starts from (``NodeIndexSeek``, ``NodeByLabelScan``, ...) with their details, and the rows
    it returned. A statement that writes, sent in a read transaction, is not run again:
    ``wrote``, no db hits and no leaves."""

    db_hits: int
    leaves: tuple[str, ...]
    wrote: bool = False
    rows: int = 0


@dataclass(frozen=True)
class Measured:
    """A read's statements and what each cost before a volume, after it, and after as much
    again."""

    sent: list[SentStatement]
    before: list[Profile]
    after: list[Profile]
    after_more: list[Profile]

    def grew(self) -> int:
        """The most any one statement grew: per statement the smaller of what it read more at
        each step, so it grows only if it reads more after both; then the largest over the
        door's statements, so a statement that reads more is not hidden by another that the
        fresh plan made cheaper."""
        return max(
            min(a.db_hits - b.db_hits, m.db_hits - a.db_hits)
            for b, a, m in zip(self.before, self.after, self.after_more, strict=True)
        )

    def table(self) -> list[tuple[str, int, int, int, tuple[str, ...]]]:
        return [
            (" ".join(text.split())[:90], b.db_hits, a.db_hits, m.db_hits, a.leaves)
            for (text, _), b, a, m in zip(
                self.sent, self.before, self.after, self.after_more, strict=True
            )
        ]


# The server's refusal of a write in a read transaction.
_WRITE_REFUSED = "Neo.ClientError.Statement.AccessMode"


def _operators(plan: Any) -> list[Any]:  # boundary: the driver's profiled plan tree
    return [plan, *(op for child in plan.get("children", []) for op in _operators(child))]


async def profile(
    driver: AsyncDriver,
    statement: str,
    parameters: dict[str, Any],  # boundary: whatever parameters the read sent
    *,
    write: bool = False,
) -> Profile:
    """Plan ``statement`` afresh from the statistics the server holds, run it under
    ``PROFILE`` with ``parameters`` in a read transaction that is rolled back, and return what it
    cost. The server refuses a write there, so a statement that writes is never sent twice.

    ``write`` profiles a statement that writes, in a write transaction that is rolled back: the
    caller points its parameters at nodes it may write over and at uids no node holds, since
    the statement runs in full before the rollback."""
    mode = WRITE_ACCESS if write else READ_ACCESS
    async with driver.session(default_access_mode=mode) as session:
        transaction = await session.begin_transaction()
        try:
            result = await transaction.run("CYPHER replan=force PROFILE " + statement, parameters)
            returned = await result.data()
            plan = (await result.consume()).profile
            assert plan is not None, f"the server returned no profile for {statement[:80]!r}"
        except ClientError as refused:
            if refused.code != _WRITE_REFUSED:
                raise
            return Profile(db_hits=0, leaves=(), wrote=True)
        finally:
            await transaction.close()
    operators = _operators(plan)
    return Profile(
        db_hits=sum(int(op.get("dbHits", 0)) for op in operators),
        leaves=tuple(
            f"{str(op['operatorType']).split('@')[0]}[{op.get('args', {}).get('Details', '')}]"
            for op in operators
            if not op.get("children")
        ),
        rows=len(returned),
    )


async def profiles_from_fresh_statistics(
    driver: AsyncDriver, statements: list[SentStatement]
) -> list[Profile]:
    """Re-sample every index's statistics, then ``profile`` each statement, in order."""
    async with driver.session() as session:
        await (await session.run("CALL db.prepareForReplanning()")).consume()
    return [await profile(driver, statement, parameters) for statement, parameters in statements]
