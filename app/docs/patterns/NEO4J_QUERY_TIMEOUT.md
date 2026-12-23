---
title: "Neo4j Per-Query Server-Side Timeout"
updated: 2026-12-23
status: current
category: patterns
tags: [neo4j, persistence, performance, timeout, adapters]
related: [ADR-044, ADR-064, ADR-087]
---

# Neo4j Per-Query Server-Side Timeout

**Core Principle:** "Every Neo4j query has a server-side ceiling — set once at compose, override per operation."

## What it gives you

Every `session.run(...)`, `driver.execute_query(...)`, and `session.begin_transaction(...)` that flows through the app-wide shared driver carries a server-side `Query(timeout=)` / `begin_transaction(timeout=)` ceiling. A runaway Cypher is **aborted by the Neo4j server**, not by the client giving up.

- **Default:** `120s` (`DatabaseConfig.transaction_timeout`, env `NEO4J_TRANSACTION_TIMEOUT`, `0`=unbounded).
- **Bulk ingestion:** `600s` (baked into `BulkUpsertBackend.upsert_nodes` / `create_relationships` / `upsert_with_relationships`).
- **Startup DDL:** untimed — `Neo4jSchemaManager` is constructed from the raw (unwrapped) driver in compose; vector / full-text / domain index creation on a large `:Entity` label can exceed 120s legitimately.
- **Migration / one-off scripts** that build their own `Neo4jConnection` directly bypass the wrapper for the same reason.

## How the chokepoint works

There is no global "default tx timeout" knob on the neo4j 5.x driver, and every `session.run` site across `adapters/persistence/neo4j/` opens its own `self.driver.session()`. The wrapper creates the chokepoint that doesn't exist by proxying the **one** shared `AsyncDriver` at the composition root. It does three things there: it applies the timeout below, it sends an auto-commit statement again when a deadlock ended it (§ A statement a deadlock ended), and it opens every session on the database the server named at connect (§ The database a session is opened on).

```text
services_bootstrap/compose.py — compose_services   (right after driver validation)
    raw_driver = driver
    driver = TimedDriver(raw_driver, default_timeout=cfg.transaction_timeout or None,
                         database=<the name connect read>)
    │
    ├── Neo4jQueryExecutor(driver)          # MEGA-QUERY + analytics
    ├── create_all_backends(driver, ...)    # every backend, ingestion's write + bulk-upsert included
    └── Neo4jSchemaManager(raw_driver)      # startup DDL: untimed by design
```

`TimedDriver.session()` returns a `TimedSession` that:

- wraps `str` queries in `neo4j.Query(text, timeout=resolved)` on `.run()`;
- respects a caller-supplied `Query` (its own `timeout` wins);
- on `.run()`, reads each result whole before handing it back, and sends the statement again when the server ended it with `DeadlockDetected` (below);
- injects `timeout=resolved` into `.begin_transaction()` when the caller passed none (so `CypherExecutor` batch ingestion via `tx.run(...)` inherits the limit);
- delegates everything else (`close`, `last_bookmarks`, `cancel`, etc.) via `__getattr__`.

`TimedDriver.session()` and `TimedDriver.execute_query()` also pass the driver's database as the default `database` / `database_` (below).

The `LiteralString` pyright friction is contained in a single localized `# pyright: ignore[reportArgumentType]` inside `_as_timed_query`, mirroring the precedent at `ingestion_write_backend.py:54`.

## Override mechanism — `contextvars`

```python
from adapters.persistence.neo4j.timed_driver import (
    neo4j_query_timeout,
    unbounded_neo4j_query_timeout,
)

# Bound the enclosed block to N seconds:
with neo4j_query_timeout(600.0):
    async with self._driver.session() as session:
        result = await session.run(very_long_query, params)

# Remove the bound entirely (escape hatch — admin maintenance, etc.):
with unbounded_neo4j_query_timeout():
    ...
```

Semantics:

- The override is a `ContextVar` with a `_UNSET` sentinel that distinguishes "no override in scope" (use the default) from "explicitly unbounded" (`None` → no server timeout).
- Propagates across `await` and `asyncio.gather` within the current task.
- A task created with `asyncio.create_task` *inside* the `with` block inherits the value at creation time. **Resetting on `with` exit does NOT reach into a child task that is still running** — keep the awaited work inside the block.
- Calling order: per-op override > driver default > 120s.

## When (and when NOT) to wrap

| Scenario | Wrap? | Why |
|---|---|---|
| Standard CRUD, list queries, single-entity reads | ❌ No | 120s default is generous (typical query: ms to seconds). |
| MEGA-QUERY (`user_context_queries.execute_mega_query`) | ❌ No | Typically 5–30s, well under 120s — a true runaway is still caught. |
| Heavy analytics (`cross_domain_backend.find_knowledge_hubs`, `analyze_prerequisite_depth`) | ❌ No | Same — default headroom is enough; if a tenant's graph legitimately needs longer, wrap that one call site. |
| Bulk ingestion (`upsert_nodes` / `create_relationships` / `upsert_with_relationships`) | ✅ Already wrapped (600s) | Large MD/YAML imports legitimately exceed 120s; the wrap is in `BulkUpsertBackend`. |
| Constraint / index creation on a large label | ✅ Use `unbounded_neo4j_query_timeout()` | DDL workloads can run minutes on a populated graph; `Neo4jSchemaManager` already gets the raw driver at compose. |
| One-off admin maintenance through the wrapped driver | Consider `unbounded_neo4j_query_timeout()` | Only when you're certain it's intentional and bounded by another mechanism. |

## Configuration

| Env var | Default | Maps to | Effect |
|---|---|---|---|
| `NEO4J_TRANSACTION_TIMEOUT` | `120` | `DatabaseConfig.transaction_timeout` | Per-query server-side ceiling, in seconds. `0` is treated as unbounded (compose maps `0` → `None`). |

The other `NEO4J_*` knobs (`NEO4J_CONNECTION_TIMEOUT`, `NEO4J_CONNECTION_ACQUISITION_TIMEOUT`, `NEO4J_MAX_TRANSACTION_RETRY_TIME`, pool size, lifetime) bound *driver-level* operations (connection establishment, pool acquisition, managed-tx retry) — NOT a single query's execution time. Both layers are wired and complementary.

## A statement a deadlock ended

When two transactions each wait on a lock the other holds, the server ends one with `Neo.TransientError.Transaction.DeadlockDetected`. An auto-commit statement it ends commits nothing (measured: ADR-087, amendment 2026-12-05), so `TimedSession.run` sends it again — the same text and parameters, a fresh server-side timeout per send — after a pause drawn between 10 and 30 ms that doubles each time, up to `DEADLOCK_ATTEMPTS` (4) sends; the last error is raised unchanged. Every other error is raised at once, sent once. A statement that commits in batches (`CALL (…) { … } IN TRANSACTIONS`) is the exception: the batches committed before the one the server ended stay committed ([Cypher manual, *CALL subqueries in transactions*](https://neo4j.com/docs/cypher-manual/current/subqueries/subqueries-in-transactions/)), so sending it again runs them a second time.

- **The result is buffered.** The kill arrives when the result is read, not when `run` returns, so each send reads its result whole (`result.graph()`) inside the retry. A caller reads every result from that buffer (`data`, `single`, `consume`, `async for`, …); nothing read through `TimedSession.run` streams.
- **One log line per statement sent again:** its head (never its parameters), the sends, whether it landed and the seconds it took — INFO when it landed, WARNING when the sends ran out. That line is the measure of how often it happens.
- **Not on this path:** an explicit transaction (`begin_transaction` → `tx.run`) — a kill ends the whole transaction and rolls back what it wrote before, which one statement cannot redo — and a driver-managed one (`execute_query`, `execute_read` / `execute_write`), which the driver retries itself.

## The database a session is opened on

The driver's documentation ([API, *Session Configuration*, `database`](https://neo4j.com/docs/api/python-driver/5.28/api.html)): "This option has no explicit value by default, but it is recommended to set one if the target database is known in advance. This has the benefit of ensuring a consistent target database name throughout the session in a straightforward way and potentially simplifies driver logic as well as reduces network communication resulting in better performance."

A session that names none leaves the driver to resolve the home database. Under a routing scheme (`neo4j://`, `neo4j+s://`) it then refreshes an expired routing table from the address it was built with, over a connection it opens for that and closes after it: name resolution, a TLS handshake and a sign-in before the first statement can go. The live instance's routing table lives ten seconds, so that was the cost of the first read after any ten quiet seconds. A session that names its database refreshes the table over a connection the pool keeps: one round trip.

- **No setting names the database.** `Neo4jConnection.probe_connectivity`, which `connect` runs, keeps the name the server gives in the summary of its `RETURN 1` as `connection.database`; `compose_services` hands it to `TimedDriver`; `session()` and `execute_query()` pass it as the default. `Neo4jConnection.execute_query` (the content and reference-chunk adapters' path) opens its session on the same name.
- **A caller that names a database gets the one it named.** A driver wrapped with no name (the connection read none, a test double) adds nothing.
- **Read once per connect.** A home database changed on the server afterwards is not followed until the process connects again.
- **Unnamed, by design:** the probe itself (it is how the name is read), the data-version check `connect` runs after it, and startup DDL on the raw driver (`Neo4jSchemaManager(raw_driver)`). A one-off script that opens sessions on a driver of its own names none either; one that composes the app gets the wrapped driver and its name.

## Relationship to server-side `db.transaction.timeout`

The Neo4j server itself has a global default tx timeout (`db.transaction.timeout`, set to `600s` in `docs/deployment/DO_MIGRATION_GUIDE.md`). That setting is the **fallback** for transactions that arrive without a per-tx timeout. With this app, every query now carries a client-supplied `timeout=`, so the server config is effectively superseded by ours — keep the server bound as a defense-in-depth ceiling, but the day-to-day limit is the value in `.env`.

## Where to look

- **Implementation:** `adapters/persistence/neo4j/timed_driver.py` (`TimedDriver`, `TimedSession`, `neo4j_query_timeout`, `unbounded_neo4j_query_timeout`, `_as_timed_query`, the `DEADLOCK_*` constants); `adapters/persistence/neo4j/neo4j_connection.py` (`probe_connectivity` reads the database name).
- **Wiring:** `compose_services` in `services_bootstrap/compose.py` (the one wrap site, where the name is handed over, + the `Neo4jSchemaManager(raw_driver)` carve-out).
- **Config:** `core/config/unified_config.py` (`DatabaseConfig.transaction_timeout`).
- **Ingestion wrap site:** `adapters/persistence/neo4j/bulk_upsert_backend.py` (`with neo4j_query_timeout(600.0):`).
- **Tests:** `tests/unit/test_timed_driver.py` (a fake session captures the `Query` object; the retry's exact code, its bound, its pauses, its log line, a transaction from `begin_transaction` never sent again, and `execute_write` / `execute_read` the raw session's own), `tests/integration/test_timed_driver.py` (against the pinned calendar-release testcontainer — tag read from `infrastructure/docker-compose.yml`; busy Cartesian-product Cypher — no APOC, per SKUEL001; every reading method on the buffered result), `tests/integration/test_deadlock_victim_sent_again.py` (the student's share, unshare, delete and turn-in, each the victim of a real kill, land as they do after the review write), `tests/integration/test_sessions_name_the_database.py` (the name connect reads is the server's own, the wrapped driver's sessions and the connection's own reads carry it, a name the server does not hold is refused), `tests/unit/services_bootstrap/test_compose_execution.py` (`TestWrappedDriverNamesTheDatabase`: the name reaches the driver every service holds).

## See also

- [ADR-044 — Neo4j as Committed Architectural Choice](../decisions/ADR-044-neo4j-committed-architectural-choice.md)
- [ADR-064 — Neo4j Per-Query Server-Side Timeout](../decisions/ADR-064-neo4j-per-query-timeout.md)
- [`docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md`](MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md) — the backend layer the wrapper sits above.
- [`docs/deployment/DO_MIGRATION_GUIDE.md`](../deployment/DO_MIGRATION_GUIDE.md) — server-side `db.transaction.timeout` configuration.
- [`@neo4j-cypher-patterns` skill — Best Practice 6](../../.claude/skills/neo4j-cypher-patterns/SKILL.md#6-per-query-server-side-timeout-timeddriver) — actionable how-to for query authors.
- [ADR-080 — AuraDB Three-Horizon Strategy](../decisions/ADR-080-auradb-three-horizon-strategy.md) — the **startup** connectivity sibling of this per-query ceiling. The timeout bounds a query that runs too long; `connect_with_retry` / `probe_connectivity` (Horizon 0, `neo4j_connection.py`) bound a server that *isn't answering yet* (a paused/waking AuraDB Free instance). Distinct concerns, same driver seam.
