"""Unit tests for the TimedDriver / TimedSession proxy."""

from __future__ import annotations

import warnings
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from neo4j import Query
from neo4j.exceptions import ClientError, Neo4jError, TransientError
from structlog.testing import capture_logs

from adapters.persistence.neo4j import timed_driver
from adapters.persistence.neo4j.timed_driver import (
    DEADLOCK_ATTEMPTS,
    DEADLOCK_DETECTED,
    DEADLOCK_FIRST_PAUSE,
    SENT_AGAIN,
    TimedDriver,
    TimedSession,
    neo4j_query_timeout,
    unbounded_neo4j_query_timeout,
)
from core.config.unified_config import DatabaseConfig


class _Result:
    """A driver result: ``graph()`` reads it whole, or raises the error it was given."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.read_whole = 0

    async def graph(self) -> object:
        self.read_whole += 1
        if self.error is not None:
            raise self.error
        return object()


def _raw_session(*answers: _Result | BaseException) -> MagicMock:
    """A raw session whose ``run`` answers each of ``answers`` in turn: a result, or an error
    raised by ``run`` itself."""
    raw = MagicMock()
    raw.run = AsyncMock(side_effect=list(answers))
    return raw


def _error(code: str) -> Neo4jError:
    """The error the driver raises for a server failure with ``code``, built as it builds it
    (``hydrate`` is the driver's own constructor and warns that it is internal)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return Neo4jError.hydrate(code=code, message=f"{code} from the server")


# ---------------------------------------------------------------------------
# TimedSession.run — str wrapping + override semantics
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_wraps_str_with_default_timeout() -> None:
    """A str query is wrapped into a Query carrying the default timeout."""
    answer = _Result()
    raw = _raw_session(answer)
    session = TimedSession(raw, default_timeout=10.0)

    result = await session.run("MATCH (n) RETURN n")

    assert result is answer
    raw.run.assert_awaited_once()
    sent_query = raw.run.await_args.args[0]
    assert isinstance(sent_query, Query)
    assert sent_query.timeout == 10.0


@pytest.mark.asyncio
async def test_run_respects_override() -> None:
    """`neo4j_query_timeout(5.0)` overrides the session default."""
    raw = _raw_session(_Result())
    session = TimedSession(raw, default_timeout=120.0)

    with neo4j_query_timeout(5.0):
        await session.run("MATCH (n) RETURN n")

    sent_query = raw.run.await_args.args[0]
    assert isinstance(sent_query, Query)
    assert sent_query.timeout == 5.0


@pytest.mark.asyncio
async def test_run_respects_unbounded() -> None:
    """`unbounded_neo4j_query_timeout()` sets the query timeout to None."""
    raw = _raw_session(_Result())
    session = TimedSession(raw, default_timeout=120.0)

    with unbounded_neo4j_query_timeout():
        await session.run("MATCH (n) RETURN n")

    sent_query = raw.run.await_args.args[0]
    assert isinstance(sent_query, Query)
    assert sent_query.timeout is None


@pytest.mark.asyncio
async def test_run_does_not_clobber_caller_query() -> None:
    """A caller-supplied Query is forwarded untouched (its timeout wins)."""
    raw = _raw_session(_Result())
    session = TimedSession(raw, default_timeout=10.0)

    original = Query("RETURN 1", timeout=7.0)  # type: ignore[arg-type]
    await session.run(original)

    sent_query = raw.run.await_args.args[0]
    assert sent_query is original
    assert sent_query.timeout == 7.0


# ---------------------------------------------------------------------------
# TimedSession.run — a statement a deadlock ended is sent again
# ---------------------------------------------------------------------------


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses ``run`` takes before sending a statement again, taken at once."""
    taken: list[float] = []

    async def sleep(seconds: float) -> None:
        taken.append(seconds)

    monkeypatch.setattr(timed_driver, "asyncio", SimpleNamespace(sleep=sleep))
    return taken


@pytest.mark.asyncio
async def test_each_attempt_reads_its_result_whole_before_returning_it(
    pauses: list[float],
) -> None:
    """The result handed back has been read whole: a kill carried by the stream is met
    inside ``run``, never by the caller's read."""
    answer = _Result()
    session = TimedSession(_raw_session(answer), default_timeout=10.0)

    assert await session.run("MATCH (n) RETURN n") is answer
    assert answer.read_whole == 1
    assert pauses == []


@pytest.mark.asyncio
async def test_a_deadlock_raised_by_run_itself_is_sent_again(pauses: list[float]) -> None:
    answer = _Result()
    raw = _raw_session(_error(DEADLOCK_DETECTED), answer)
    session = TimedSession(raw, default_timeout=10.0)

    assert await session.run("MATCH (n) SET n.x = 1") is answer
    assert raw.run.await_count == 2
    assert len(pauses) == 1


@pytest.mark.asyncio
async def test_a_deadlock_carried_by_the_result_is_sent_again(pauses: list[float]) -> None:
    killed, answer = _Result(_error(DEADLOCK_DETECTED)), _Result()
    raw = _raw_session(killed, answer)
    session = TimedSession(raw, default_timeout=10.0)

    assert await session.run("MATCH (n) SET n.x = 1") is answer
    assert raw.run.await_count == 2
    assert killed.read_whole == 1


@pytest.mark.asyncio
async def test_the_statement_is_sent_again_unchanged(pauses: list[float]) -> None:
    """The same text, timeout and parameters (positional and keyword) on every attempt."""
    raw = _raw_session(_error(DEADLOCK_DETECTED), _Result(_error(DEADLOCK_DETECTED)), _Result())
    session = TimedSession(raw, default_timeout=10.0)

    await session.run("MATCH (n {uid: $uid}) SET n.x = $x", {"uid": "u1"}, x=2)

    sends = raw.run.await_args_list
    assert len(sends) == 3
    first = sends[0]
    assert isinstance(first.args[0], Query)
    for sent in sends:
        assert sent.args[0].text == first.args[0].text
        assert sent.args[0].timeout == 10.0
        assert sent.args[1] == {"uid": "u1"}
        assert sent.kwargs == {"x": 2}


@pytest.mark.asyncio
async def test_attempts_are_bounded_and_the_last_error_is_raised_unchanged(
    pauses: list[float],
) -> None:
    errors = [_error(DEADLOCK_DETECTED) for _ in range(DEADLOCK_ATTEMPTS)]
    raw = _raw_session(*errors)
    session = TimedSession(raw, default_timeout=10.0)

    with pytest.raises(TransientError) as raised:
        await session.run("MATCH (n) SET n.x = 1")

    assert raw.run.await_count == DEADLOCK_ATTEMPTS
    assert raised.value is errors[-1]
    assert len(pauses) == DEADLOCK_ATTEMPTS - 1


@pytest.mark.asyncio
async def test_the_pauses_start_between_the_bounds_and_double(pauses: list[float]) -> None:
    raw = _raw_session(*(_error(DEADLOCK_DETECTED) for _ in range(DEADLOCK_ATTEMPTS)))
    session = TimedSession(raw, default_timeout=10.0)

    with pytest.raises(TransientError):
        await session.run("MATCH (n) SET n.x = 1")

    low, high = DEADLOCK_FIRST_PAUSE
    assert low <= pauses[0] <= high
    assert pauses == [pauses[0] * 2**n for n in range(DEADLOCK_ATTEMPTS - 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code",
    [
        "Neo.TransientError.Transaction.LockAcquisitionTimeout",
        "Neo.TransientError.Transaction.Outdated",
        "Neo.TransientError.General.TransactionMemoryLimit",
        "Neo.TransientError.General.DatabaseUnavailable",
    ],
)
@pytest.mark.parametrize("where", ["run", "result"])
async def test_any_other_transient_error_is_raised_at_once_sent_once(
    code: str, where: str, pauses: list[float]
) -> None:
    """Only ``DeadlockDetected`` is a statement the server ended with nothing committed and
    nothing else wrong; every other transient error reaches the caller as it came."""
    error = _error(code)
    assert isinstance(error, TransientError)
    raw = _raw_session(error if where == "run" else _Result(error), _Result())
    session = TimedSession(raw, default_timeout=10.0)

    with pytest.raises(TransientError) as raised:
        await session.run("MATCH (n) SET n.x = 1")

    assert raised.value is error
    assert raw.run.await_count == 1
    assert pauses == []


@pytest.mark.asyncio
async def test_a_client_error_is_raised_at_once_sent_once(pauses: list[float]) -> None:
    error = _error("Neo.ClientError.Statement.SyntaxError")
    assert isinstance(error, ClientError)
    raw = _raw_session(error, _Result())
    session = TimedSession(raw, default_timeout=10.0)

    with pytest.raises(ClientError):
        await session.run("MATCH (n")

    assert raw.run.await_count == 1


@pytest.mark.asyncio
async def test_a_transaction_from_begin_transaction_is_never_sent_again(
    pauses: list[float],
) -> None:
    """A deadlock ends an explicit transaction whole; its ``run`` is the driver's own."""
    tx = MagicMock()
    tx.run = AsyncMock(side_effect=[_error(DEADLOCK_DETECTED), _Result()])
    raw = MagicMock()
    raw.begin_transaction = AsyncMock(return_value=tx)
    session = TimedSession(raw, default_timeout=10.0)

    opened = await session.begin_transaction()
    with pytest.raises(TransientError):
        await opened.run("MATCH (n) SET n.x = 1")

    assert opened is tx
    assert tx.run.await_count == 1
    assert pauses == []


def test_a_driver_managed_transaction_is_the_raw_sessions_own() -> None:
    """``execute_write`` and ``execute_read`` are forwarded, never wrapped: the driver
    retries a managed transaction, and its statements never pass through ``run`` here."""
    raw = MagicMock()
    session = TimedSession(raw, default_timeout=10.0)

    assert "execute_write" not in vars(TimedSession)
    assert "execute_read" not in vars(TimedSession)
    assert session.execute_write is raw.execute_write
    assert session.execute_read is raw.execute_read


@pytest.mark.asyncio
async def test_a_statement_that_landed_after_a_deadlock_logs_one_info_line(
    pauses: list[float],
) -> None:
    raw = _raw_session(_error(DEADLOCK_DETECTED), _Result())
    session = TimedSession(raw, default_timeout=10.0)

    with capture_logs() as logs:
        await session.run(
            "MATCH (n {uid: $uid})\n   SET n.secret = $secret", uid="u-9", secret="s3"
        )

    (line,) = logs
    assert line["event"] == SENT_AGAIN
    assert line["log_level"] == "info"
    assert line["statement"] == "MATCH (n {uid: $uid}) SET n.secret = $secret"
    assert line["attempts"] == 2
    assert line["outcome"] == "landed"
    assert isinstance(line["seconds"], float)
    assert "u-9" not in str(line) and "s3" not in str(line)


@pytest.mark.asyncio
async def test_a_statement_whose_attempts_ran_out_logs_one_warning(pauses: list[float]) -> None:
    raw = _raw_session(*(_error(DEADLOCK_DETECTED) for _ in range(DEADLOCK_ATTEMPTS)))
    session = TimedSession(raw, default_timeout=10.0)

    with capture_logs() as logs, pytest.raises(TransientError):
        await session.run("MATCH (n) SET n.x = 1")

    (line,) = logs
    assert line["event"] == SENT_AGAIN
    assert line["log_level"] == "warning"
    assert line["attempts"] == DEADLOCK_ATTEMPTS
    assert line["outcome"] == "attempts ran out"


@pytest.mark.asyncio
async def test_a_statement_that_landed_first_time_logs_nothing(pauses: list[float]) -> None:
    session = TimedSession(_raw_session(_Result()), default_timeout=10.0)

    with capture_logs() as logs:
        await session.run("MATCH (n) RETURN n")

    assert logs == []


# ---------------------------------------------------------------------------
# TimedSession.begin_transaction — default injection + caller override
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_begin_transaction_injects_default() -> None:
    """`begin_transaction()` with no explicit timeout receives the default."""
    raw = MagicMock()
    raw.begin_transaction = AsyncMock()
    session = TimedSession(raw, default_timeout=42.0)

    await session.begin_transaction()

    raw.begin_transaction.assert_awaited_once()
    assert raw.begin_transaction.await_args.kwargs["timeout"] == 42.0


@pytest.mark.asyncio
async def test_begin_transaction_honors_explicit_caller_value() -> None:
    """An explicit `timeout=` survives the wrapper."""
    raw = MagicMock()
    raw.begin_transaction = AsyncMock()
    session = TimedSession(raw, default_timeout=42.0)

    await session.begin_transaction(timeout=99.0)

    assert raw.begin_transaction.await_args.kwargs["timeout"] == 99.0


@pytest.mark.asyncio
async def test_begin_transaction_respects_override() -> None:
    """`neo4j_query_timeout(...)` flows through to `begin_transaction` too."""
    raw = MagicMock()
    raw.begin_transaction = AsyncMock()
    session = TimedSession(raw, default_timeout=42.0)

    with neo4j_query_timeout(300.0):
        await session.begin_transaction()

    assert raw.begin_transaction.await_args.kwargs["timeout"] == 300.0


# ---------------------------------------------------------------------------
# TimedDriver — session factory + execute_query wrapping
# ---------------------------------------------------------------------------


def test_driver_session_returns_timed_session() -> None:
    """`driver.session()` returns a TimedSession proxying the raw session."""
    raw_driver = MagicMock()
    raw_driver.session = MagicMock(return_value="raw-session-sentinel")
    driver = TimedDriver(raw_driver, default_timeout=120.0)

    sess = driver.session(database="neo4j")

    assert isinstance(sess, TimedSession)
    raw_driver.session.assert_called_once_with(database="neo4j")
    assert sess._raw == "raw-session-sentinel"  # type: ignore[attr-defined]


def test_driver_session_names_the_database_it_was_given() -> None:
    """A session a caller opens without a database is opened on the driver's own."""
    raw_driver = MagicMock()
    driver = TimedDriver(raw_driver, default_timeout=120.0, database="graph")

    driver.session()

    raw_driver.session.assert_called_once_with(database="graph")


def test_driver_session_keeps_the_callers_database() -> None:
    """A caller that names a database gets that one, and its other settings pass through."""
    raw_driver = MagicMock()
    driver = TimedDriver(raw_driver, default_timeout=120.0, database="graph")

    driver.session(database="system", fetch_size=50)

    raw_driver.session.assert_called_once_with(database="system", fetch_size=50)


def test_driver_without_a_database_adds_nothing_to_a_session() -> None:
    """A driver wrapped with no database opens a session with what the caller passed."""
    raw_driver = MagicMock()
    driver = TimedDriver(raw_driver, default_timeout=120.0)

    driver.session()
    driver.session(fetch_size=50)

    assert raw_driver.session.call_args_list[0] == ((), {})
    assert raw_driver.session.call_args_list[1] == ((), {"fetch_size": 50})


@pytest.mark.asyncio
async def test_execute_query_names_the_database_it_was_given() -> None:
    """`driver.execute_query` without a `database_` runs on the driver's own database."""
    raw_driver = MagicMock()
    raw_driver.execute_query = AsyncMock()
    driver = TimedDriver(raw_driver, default_timeout=120.0, database="graph")

    await driver.execute_query("MATCH (n) RETURN n", {"k": "v"})

    assert raw_driver.execute_query.await_args.kwargs == {"database_": "graph"}


@pytest.mark.asyncio
async def test_execute_query_keeps_the_callers_database() -> None:
    """A caller's own `database_` is the one sent, beside its other settings."""
    raw_driver = MagicMock()
    raw_driver.execute_query = AsyncMock()
    driver = TimedDriver(raw_driver, default_timeout=120.0, database="graph")

    await driver.execute_query("MATCH (n) RETURN n", database_="system", routing_="r")

    assert raw_driver.execute_query.await_args.kwargs == {"database_": "system", "routing_": "r"}


@pytest.mark.asyncio
async def test_driver_without_a_database_adds_nothing_to_execute_query() -> None:
    """A driver wrapped with no database sends `execute_query` what the caller passed."""
    raw_driver = MagicMock()
    raw_driver.execute_query = AsyncMock()
    driver = TimedDriver(raw_driver, default_timeout=120.0)

    await driver.execute_query("MATCH (n) RETURN n", routing_="r")

    assert raw_driver.execute_query.await_args.kwargs == {"routing_": "r"}


@pytest.mark.asyncio
async def test_execute_query_wraps_str_with_default_timeout() -> None:
    """`driver.execute_query(str, ...)` wraps the string into a timed Query."""
    raw_driver = MagicMock()
    raw_driver.execute_query = AsyncMock(return_value=("records", "summary", "keys"))
    driver = TimedDriver(raw_driver, default_timeout=120.0)

    await driver.execute_query("MATCH (n) RETURN n", {"k": "v"})

    sent_query = raw_driver.execute_query.await_args.args[0]
    assert isinstance(sent_query, Query)
    assert sent_query.timeout == 120.0


@pytest.mark.asyncio
async def test_execute_query_respects_override() -> None:
    """`neo4j_query_timeout(...)` applies to `driver.execute_query` too."""
    raw_driver = MagicMock()
    raw_driver.execute_query = AsyncMock()
    driver = TimedDriver(raw_driver, default_timeout=120.0)

    with neo4j_query_timeout(15.0):
        await driver.execute_query("MATCH (n) RETURN n")

    sent_query = raw_driver.execute_query.await_args.args[0]
    assert isinstance(sent_query, Query)
    assert sent_query.timeout == 15.0


# ---------------------------------------------------------------------------
# Config — env loading
# ---------------------------------------------------------------------------


def test_transaction_timeout_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """`NEO4J_TRANSACTION_TIMEOUT=45` lands in DatabaseConfig.transaction_timeout."""
    monkeypatch.setenv("NEO4J_TRANSACTION_TIMEOUT", "45")
    cfg = DatabaseConfig.from_env()
    assert cfg.transaction_timeout == 45.0


def test_transaction_timeout_default_when_env_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default is 120.0s when NEO4J_TRANSACTION_TIMEOUT is unset."""
    monkeypatch.delenv("NEO4J_TRANSACTION_TIMEOUT", raising=False)
    cfg = DatabaseConfig.from_env()
    assert cfg.transaction_timeout == 120.0
