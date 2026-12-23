"""
Timed Driver Proxy
==================

Wraps the shared ``AsyncDriver`` at the composition root, the one chokepoint every
``session.run(...)`` in ``adapters/persistence/neo4j/`` passes through (each opens its
own ``self.driver.session()``; wrapping the **one** driver instance at
``services_bootstrap/compose.py`` covers all of them). It does three things:

- applies a server-side per-transaction timeout to every query;
- sends an auto-commit statement again when the server ended it with
  ``DeadlockDetected`` (see *A statement a deadlock ended* below);
- opens every session on the database the server named at connect (see *The
  database a session is opened on* below).

The neo4j 5.x driver has no global "default tx timeout" knob — per-query timeout
is *only* via ``neo4j.Query(text, timeout=...)`` for ``session.run`` and
``session.begin_transaction(timeout=...)`` for explicit transactions. This module
applies one or the other automatically.

How the override works
----------------------

A ``contextvars.ContextVar`` carries an optional override that ``TimedSession``
resolves at each call. Two context managers set it:

- ``neo4j_query_timeout(seconds)`` — bound the enclosed query to ``seconds``
  (used by ``BulkUpsertBackend`` to grant ingestion the full 600s budget).
- ``unbounded_neo4j_query_timeout()`` — disable the timeout entirely (escape
  hatch for one-off long-running maintenance work).

Sentinel ``_UNSET`` distinguishes "no override set" (fall back to default) from
"explicitly unbounded" (``None``).

Inheritance: ``ContextVar`` values propagate across ``await`` and across
``asyncio.gather``; tasks created **inside** a ``with neo4j_query_timeout(...)``
block inherit the value at creation time. ``reset()`` on the token does NOT
reach into a still-running detached task, so callers must keep the awaited work
inside the block — SKUEL's ingestion path does not spawn detached tasks
mid-upsert, so this is not a hazard in practice.

The database a session is opened on
-----------------------------------

The driver's documentation (API, *Session Configuration*, ``database``): "it is
recommended to set one if the target database is known in advance", which
"potentially simplifies driver logic as well as reduces network communication". A
session that names none leaves the driver to resolve the home database, and under a
routing scheme (``neo4j://``, ``neo4j+s://``) it then refreshes an expired routing
table from the address it was built with, over a connection it opens for that and
closes after it.

No setting names the database. ``Neo4jConnection.connect`` reads the name from the
summary of its own connectivity probe, the composition root hands it to
``TimedDriver``, and ``session()`` and ``execute_query()`` pass it as the default
``database`` / ``database_``. A caller that names a database gets the one it named. A
driver wrapped with no name (the connection read none, a test double) adds nothing.

The name is read once per connect. A session opened on it stays in that database: a
home database changed on the server afterwards is not followed until the process
connects again.

A statement a deadlock ended
----------------------------

When two transactions each wait on a lock the other holds, the server ends one of them
with ``Neo.TransientError.Transaction.DeadlockDetected``. An auto-commit statement it
ends commits nothing, so ``TimedSession.run`` sends it again — the same text, the same
parameters — after a short jittered pause that doubles each time, up to
``DEADLOCK_ATTEMPTS`` sends in all; the last error is raised unchanged. Every other
error is raised at once, sent once. A statement that commits in batches
(``CALL (…) { … } IN TRANSACTIONS``) is the exception: the batches committed before the one
the server ended stay committed (the Cypher manual, *CALL subqueries in transactions*),
so sending it again runs them a second time.

The kill can arrive while the result is being read, not only when ``run`` returns, so
each attempt reads its result whole (``result.graph()``) inside the retry: the caller
gets a result already buffered, and every reading method (``data``, ``single``,
``consume``, ``async for`` …) reads from that buffer. Each statement that was sent
again is logged once — its head (never its parameters), the attempts, whether it
landed and the seconds it took — INFO when it landed, WARNING when the attempts ran
out.

An explicit transaction (``begin_transaction``, whose ``tx.run`` is the driver's own)
is never sent again here: a deadlock ends the whole transaction and rolls back what
it wrote before, which one statement cannot redo. A driver-managed transaction
(``execute_query``, ``execute_read`` / ``execute_write``) is retried by the driver.

Why ``Neo4jSchemaManager`` stays raw
-------------------------------------

``compose.py`` deliberately constructs ``Neo4jSchemaManager(raw_driver)`` (NOT
the wrapped driver) because startup DDL — vector index creation on the
``:Entity`` label, full-text indexes, domain indexes — can exceed the 120s
default on a large graph. A timed abort there would block bootstrap. Migration
and one-off index scripts that instantiate ``Neo4jConnection`` directly bypass
the wrapper for the same reason.

See:
    - services_bootstrap/compose.py (wrap site + raw_driver carve-out)
    - core/config/unified_config.py::DatabaseConfig.transaction_timeout
    - /docs/decisions/ADR-044-neo4j-committed-architectural-choice.md
    - /docs/decisions/ADR-087-status-guarded-conditional-writes.md (Decision 4: what a
      status-guarded write may send again)
"""

from __future__ import annotations

import asyncio
import random
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Final

from neo4j import Query
from neo4j.exceptions import TransientError

from core.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator

    from neo4j import AsyncDriver

logger = get_logger("skuel.adapters.timed_driver")

#: The one server error an auto-commit statement is sent again for.
DEADLOCK_DETECTED: Final = "Neo.TransientError.Transaction.DeadlockDetected"
#: How many times a statement is sent, in all, before the deadlock it keeps meeting is raised.
DEADLOCK_ATTEMPTS: Final = 4
#: The first pause before a statement is sent again, in seconds, drawn between the two;
#: each pause after it is twice the one before.
DEADLOCK_FIRST_PAUSE: Final = (0.010, 0.030)
#: The event every line about a statement sent again carries, which a caller reads by name.
SENT_AGAIN: Final = "Statement sent again after a deadlock"
#: How much of a statement's text its retry log line carries.
_STATEMENT_HEAD_CHARS: Final = 120


# Sentinel: "no override set" — falls back to the driver's default_timeout.
# A plain ``None`` cannot serve as the sentinel because ``None`` IS a legal
# override value meaning "explicitly unbounded".
_UNSET: Any = object()

_timeout_override: ContextVar[Any] = ContextVar("neo4j_query_timeout_override", default=_UNSET)


@contextmanager
def neo4j_query_timeout(seconds: float | None) -> Iterator[None]:
    """Set a per-query server-side timeout for the enclosed block.

    ``seconds=None`` is treated as unbounded (use ``unbounded_neo4j_query_timeout``
    for readability). The override propagates across ``await`` and into tasks
    created inside the block; awaited work must complete inside the block, or
    its read of the ContextVar is undefined.
    """
    token = _timeout_override.set(seconds)
    try:
        yield
    finally:
        _timeout_override.reset(token)


@contextmanager
def unbounded_neo4j_query_timeout() -> Iterator[None]:
    """Disable the server-side timeout for the enclosed block.

    Escape hatch for one-off long-running maintenance work executed through the
    wrapped driver (e.g. an admin migration that exceeds the default).
    """
    token = _timeout_override.set(None)
    try:
        yield
    finally:
        _timeout_override.reset(token)


def _resolve_timeout(default: float | None) -> float | None:
    """Return the effective timeout: override if set, else the driver default."""
    override = _timeout_override.get()
    if override is _UNSET:
        return default
    # mypy: override is typed Any (sentinel union), narrow to float|None here.
    return override  # type: ignore[no-any-return]


def _as_timed_query(text: str, timeout: float | None) -> Query:
    """Build a ``neo4j.Query`` carrying the resolved timeout.

    ``Query`` wants a ``LiteralString`` for the text argument; the caller here
    passes a dynamic ``str`` (every backend in this layer composes Cypher from
    typed enum fragments — see ``ingestion_write_backend.py:54`` for the same
    pyright friction).
    """
    return Query(text, timeout=timeout)  # pyright: ignore[reportArgumentType]


def _statement_head(query: Query | str) -> str:
    """The start of a statement's text, whitespace collapsed: what a log line names it by."""
    text = query.text if isinstance(query, Query) else str(query)
    return " ".join(str(text).split())[:_STATEMENT_HEAD_CHARS]


def _log_sent_again(query: Query | str, attempts: int, *, landed: bool, started: float) -> None:
    """One line per statement sent again after a deadlock: INFO when it landed, WARNING when
    the attempts ran out."""
    fields = {
        "statement": _statement_head(query),
        "attempts": attempts,
        "outcome": "landed" if landed else "attempts ran out",
        "seconds": round(time.monotonic() - started, 3),
    }
    if landed:
        logger.info(SENT_AGAIN, **fields)
    else:
        logger.warning(SENT_AGAIN, **fields)


class TimedSession:
    """Async session proxy that injects the resolved timeout into every query and sends an
    auto-commit statement a deadlock ended again.

    Wraps the real ``AsyncSession``. ``__getattr__`` forwards anything not
    overridden here (``close``, ``last_bookmarks``, ``cancel``, ``execute_read``,
    ``execute_write``, etc.) so the proxy is transparent to callers.

    ``CypherExecutor`` is annotated ``session: AsyncSession`` and receives a
    ``TimedSession`` — this is duck-typed, not subclassed. Backends are annotated
    ``driver: AsyncDriver``, so this proxy reaches them as the neo4j driver type and
    the executor sees an ``AsyncSession`` — no static mismatch even with ``arg-type``
    enforced on ``adapters/`` (SKUEL has no global ``arg-type`` disable). pyright is
    warning-gate only.
    """

    def __init__(self, raw: Any, default_timeout: float | None) -> None:
        self._raw = raw
        self._default_timeout = default_timeout

    async def run(self, query: Any, parameters: Any = None, **kwargs: Any) -> Any:
        """Forward to ``session.run``, wrapping ``str`` queries with a timed ``Query``, and
        send the statement again if a deadlock ended it.

        A caller-supplied ``Query`` object is forwarded untouched — its own
        ``timeout`` (if any) wins over ours. The other ``run()`` parameter
        spellings (``query`` / parameters / kwargs) match the real driver.

        Each attempt reads its result whole before returning it (the module docstring,
        *A statement a deadlock ended*): the result handed back is buffered.
        """
        if isinstance(query, str):
            query = _as_timed_query(query, _resolve_timeout(self._default_timeout))
        started = time.monotonic()
        pause = random.uniform(*DEADLOCK_FIRST_PAUSE)
        attempt = 1
        while True:
            try:
                result = await self._raw.run(query, parameters, **kwargs)
                await result.graph()
            except TransientError as error:
                if error.code != DEADLOCK_DETECTED:
                    raise
                if attempt == DEADLOCK_ATTEMPTS:
                    _log_sent_again(query, attempt, landed=False, started=started)
                    raise
                await asyncio.sleep(pause)
                pause *= 2
                attempt += 1
                continue
            if attempt > 1:
                _log_sent_again(query, attempt, landed=True, started=started)
            return result

    async def begin_transaction(
        self,
        metadata: dict[str, Any] | None = None,
        timeout: float | None = None,  # noqa: ASYNC109 — mirrors AsyncSession.begin_transaction
        **kwargs: Any,
    ) -> Any:
        """Forward to ``session.begin_transaction``, injecting the default ``timeout`` if absent.

        The transaction returned is the driver's own: its ``run`` is never sent again here.
        """
        if timeout is None:
            timeout = _resolve_timeout(self._default_timeout)
        return await self._raw.begin_transaction(metadata=metadata, timeout=timeout, **kwargs)

    async def __aenter__(self) -> TimedSession:
        await self._raw.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self._raw.__aexit__(exc_type, exc, tb)

    def __getattr__(self, name: str) -> Any:
        # Only called when an attribute isn't found on the proxy itself.
        return getattr(self._raw, name)


class TimedDriver:
    """``AsyncDriver`` proxy that hands out ``TimedSession`` and wraps ``execute_query``.

    Constructed once at the composition root. ``session()`` mirrors the real
    driver's sync factory (returns an async-context-manager). ``execute_query``
    is the one-call path used by ``IngestionWriteBackend`` and is wrapped
    likewise. Both run on ``database`` unless the caller names one. Anything
    else (``verify_connectivity``, ``get_server_info``, ``close``,
    ``encrypted``, etc.) forwards via ``__getattr__``.
    """

    def __init__(
        self,
        raw_driver: AsyncDriver,
        default_timeout: float | None,
        database: str | None = None,
    ) -> None:
        self._raw = raw_driver
        self._default_timeout = default_timeout
        # What a session or execute_query that names no database is given; empty with no name.
        self._session_database: dict[str, str] = {"database": database} if database else {}
        self._query_database: dict[str, str] = {"database_": database} if database else {}
        logger.info(
            "✅ Driver wrapped with %ss server-side query timeout, sessions on %s",
            default_timeout if default_timeout is not None else "unbounded",
            f"database {database!r}" if database else "the server's choice of database",
        )

    def session(self, **session_config: Any) -> TimedSession:
        return TimedSession(
            self._raw.session(**(self._session_database | session_config)), self._default_timeout
        )

    async def execute_query(
        self,
        query_: Any,
        parameters_: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Forward to ``driver.execute_query``, wrapping ``str`` queries with a timed ``Query``."""
        if isinstance(query_, str):
            query_ = _as_timed_query(query_, _resolve_timeout(self._default_timeout))
        return await self._raw.execute_query(query_, parameters_, **(self._query_database | kwargs))

    async def __aenter__(self) -> TimedDriver:
        await self._raw.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self._raw.__aexit__(exc_type, exc, tb)

    async def close(self) -> None:
        await self._raw.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw, name)


__all__ = [
    "DEADLOCK_ATTEMPTS",
    "DEADLOCK_DETECTED",
    "DEADLOCK_FIRST_PAUSE",
    "SENT_AGAIN",
    "TimedDriver",
    "TimedSession",
    "neo4j_query_timeout",
    "unbounded_neo4j_query_timeout",
]
