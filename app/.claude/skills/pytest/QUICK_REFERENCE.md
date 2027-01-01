# Pytest - Quick Reference

> **Fast lookup** for common syntax, methods, and operations

---

## Running Tests

```bash
./dev test-unit -q                             # unit tier, parallel (-n logical --maxprocesses 8 --dist loadfile; no Docker)
./dev test-unit -n 1 -k "create"               # ... one worker (-n 0 = in-process serial); flags forward
uv run pytest tests/unit/ -q                   # the same tier, serial (bare pytest adds no -n)
uv run pytest tests/integration/ -q            # needs LOCAL Docker (testcontainers Neo4j); serial by ruling
uv run pytest tests/unit/test_foo.py -k "create" -x --tb=short
./dev test | test-unit | test-integration | test-quick | smoke   # flags forward: -k, -x, --tb=short
./dev test --cov                               # coverage — opt-in, the one path (coverage.xml + coverage.json + htmlcov/)
./dev coverage-summary                         # the gap picture from coverage.json: per-package rates, zero-coverage files, large low-coverage files
```

**When to use**: coverage is never collected by default (`addopts` carries only `--strict-markers --strict-config -v`; pass rate is the metric) — `--cov` on any of the pytest `./dev test*` arms (`test`, `test-unit`, `test-integration`, `test-quick`) is the one path that collects it; `test-js` forwards to vitest, which has no `--cov`. CI runs both tiers: `unit_tests` (`uv run pytest tests/unit/ -n logical --maxprocesses 8 --dist loadfile -x --tb=short -q` — the runner's parallel shape) and `integration_tests` (`tests/integration/` on the runner's Docker daemon, `INTELLIGENCE_TIER=core`, serial), each path-gated on Python changes. Only the unit tier is parallel: the integration tier's session fixtures (Neo4j testcontainers + an app boot) would be built once per xdist worker.

---

## Canonical Snippets

### Async test (asyncio_mode = "auto")

```python
@pytest.mark.asyncio  # conventional; auto mode makes it optional for async def tests
async def test_create_task_success(tasks_service, sample_task):
    result = await tasks_service.create(sample_task)
    assert result.is_ok, f"Expected success, got: {result.error}"
    assert result.value.title == sample_task.title
```

**When to use**: Any test calling a service/backend — all SKUEL I/O is async. `asyncio_mode = "auto"` is set in `[tool.pytest.ini_options]`.

### Async fixture — MUST be `@pytest_asyncio.fixture`

```python
import pytest_asyncio

@pytest_asyncio.fixture
async def tasks_service(production_backends, event_bus):
    return TasksCoreService(backend=production_backends["tasks_backend"], event_bus=event_bus)
```

**When to use**: Any `async def` fixture. Plain `@pytest.fixture` on an async fixture hands the test an un-awaited coroutine.

### Mocking a backend that returns Result[T]

```python
from unittest.mock import AsyncMock
from core.utils.result_simplified import Result, Errors

backend.get = AsyncMock(return_value=Result.ok(task))
backend.get.return_value = Result.fail(Errors.not_found("Task", "task.missing"))
backend.get.side_effect = [Result.ok(t1), Result.fail(Errors.not_found("Task", "x"))]
```

**When to use**: Unit tests — mock at the backend boundary, never internal service methods. Mocks must return `Result`, never raw values.

### Testing errors

```python
result = await tasks_service.get("nonexistent-uid")
assert result.is_error                                  # NOT .is_err (SKUEL003)
assert "not found" in result.error.message.lower()      # ownership miss = 404, not 403
```

**When to use**: Every failure-path test. Check `is_ok`/`is_error` FIRST, then touch `.value`/`.error`.

### Integration test (real Neo4j)

```python
@pytest.mark.asyncio
@pytest.mark.integration
async def test_create_roundtrip(tasks_backend, clean_neo4j):
    result = await tasks_backend.create(task)
    assert result.is_ok, f"Create failed: {result.error}"
```

**When to use**: Graph relationships, round-trips, guard tests. An `AsyncMock` backend resolves ANY attribute — it silently "passes" calls to methods that don't exist; only real Neo4j catches that bug class. Prove guard tests fail first against the broken code.

---

## Key Infrastructure

### Shared fixtures — `tests/conftest.py` (root)

| Fixture | Provides |
|---------|----------|
| Embedding mocks | `mock_embedding_vector`, `mock_embeddings_service`, `mock_embeddings_unavailable`, `mock_vector_search_service`, `mock_vector_search_unavailable`, `services_with_embeddings` (re-exported from `tests/fixtures/embedding_fixtures.py`) |

The root conftest also runs `load_dotenv()` — the `.env` values the developer runs the app with are in the test process (credential backend, vault paths). **The run names three itself**: the tier (`INTELLIGENCE_TIER` is CORE, or FULL when the command line says `--live-ai` — a paid provider run, TESTING.md § The Test App's Tier) and the two ingestion owners. The Neo4j target is overridden by the app fixture below.

### Shared fixtures — `tests/integration/conftest.py`

| Fixture | Provides |
|---------|----------|
| `neo4j_container` / `neo4j_uri` / `neo4j_driver` (session) | Testcontainers Neo4j via `bounded_neo4j_container()` (`tests/integration/_container_lifecycle.py`) — the tag read from `infrastructure/docker-compose.yml` (`tests/integration/_neo4j_pin.py`), the JVM capped for the test graphs, Ryuk's `ACK` read so a killed session is reaped, `auto_remove=True` so Docker removes the container and its volumes when Neo4j ends (one that fails to boot takes its logs with it: TESTING.md § Troubleshooting) — + the async driver (`AsyncGraphDatabase.driver`, then `require_migration_records` stamps the empty graph with every migration record). `scratch_neo4j_container` (module) for a test that empties or reads the whole graph; `connection_settings` for a test that opens a `Neo4jConnection` |
| `skuel_app_container` / `skuel_app` (session) | The whole app bootstrapped via `scripts/dev/bootstrap.py` **against a testcontainer of its own** (same pinned image, no APOC): the fixture overrides `NEO4J_URI` / `NEO4J_USERNAME` / `NEO4J_PASSWORD` with that container before settings are built, and refuses to yield an app whose driver reports any other kernel (`.env` names the production AuraDB instance — `tests/integration/test_skuel_app_fixture.py` is the permanent guard). Private, not shared, because the app's boot syncs uniqueness constraints on `:User` that the shared graph's accumulated users violate. Seed app-fixture data through `skuel_app.state.services.neo4j_driver`, never `neo4j_driver`. At the CORE tier it needs no API key and holds no provider client; `--live-ai` composes it at FULL, which demands `OPENAI_API_KEY` (`EnvironmentValidator.REQUIRED_VARS`). A test that takes it carries `NEEDS_THE_APP` (the live Askesis tests `NEEDS_LIVE_AI`) from `tests/integration/_app_boot.py`, never a `skipif` of its own: one read of the credential store after collection, at FULL only, skips them when the key is not configured (`NEEDS_LIVE_AI` also skips at CORE) and ends the run (exit 2) when the store cannot be read; a test whose fixtures reach `skuel_app` without a mark ends the run, named |
| `clean_neo4j` | Per-test wipe of everything but `:User` and `:MigrationRecord` nodes (before and after) + creates the `entity_embedding_idx` vector index |
| `ensure_test_users` (session) | MERGEs the shared test users, each uid `seed_user_uid(name)`, plus the resolved ingestion fallback owner. **Required by any test that creates or ingests an owned entity** — the `:OWNS` write doors refuse an owner with no `:User` node (ADR-086) |
| `production_backends` | Every backend `create_all_backends` builds, over `neo4j_driver` (`build_production_backends(driver)` for any other driver, `tests/helpers/production_backends.py`). Never construct one of those backends by hand — `tests/unit/test_production_backend_census.py` fails it |
| `{tasks,goals,habits,events,choices,principles}_backend` / `_service`, `ku_backend` | The domain's entry of `production_backends` (`TasksBackend`, …) + the CORE sub-service per domain |
| `services` | `TestServices` — the domain facades (`tasks`, `goals`, `events`, `choices`, `principles`, `lp`, `ps`, `users` + aliases) over real backends; Activity backends wrapped so `create()` accepts a dict |
| `event_bus` | Real `InMemoryEventBus`; `create_relationship` / `count_relationships` — raw edge helpers; `user_uid` — `seed_user_uid("test_async_embeddings")` (there is no `test_user_uid`) |
| `laptop_zone` (root conftest, opt-in) | A Vancouver user, whatever zone the process is in; `forced_zone(zone)` (`tests/helpers/forced_zone.py`) moves the process's own zone for one block |
| `held_run_clock` (root conftest, opt-in, module scope) | Stands the process clock on `RUN_INSTANT` for a module that takes its day from `tests/helpers/run_clock.py`, so a run crossing midnight stays on one day |

### Mock factories and doubles

```python
from tests.fixtures.service_factories import create_mock_backend, create_mock_driver, create_tasks_service_for_testing
from tests.fixtures.llm_doubles import scripted_llm, failing_llm, embeddings_double   # real shapes, no network
from tests.helpers.status_guarded_backend import guarded_backend                      # ADR-087 status writes
from tests.fixtures.csrf import attach_csrf                                          # cookie + header on a request stub
from core.services.relationship_builder import relate  # mock backend.add_relationship, not a chain

backend = create_mock_backend({"get": Result.ok(task)})   # AsyncMock CRUD with Result defaults; unscripted methods return a Mock
service = create_tasks_service_for_testing(backend=backend)
```

A `TestClient` against a `@csrf_protected` route sets the cookie AND sends the `X-CSRF-Token` header — `tests/unit/adapters/test_ai_routes_http.py`.

### Config — `pyproject.toml [tool.pytest.ini_options]`

`asyncio_mode = "auto"` · `--strict-markers --strict-config` · markers: `integration`, `slow`, `asyncio`, and the ones the tier's own checks read (SKILL.md § Markers and Config) (undeclared markers ERROR under strict; a declared marker nobody selects is deleted) · `timeout = 120` + `timeout_func_only = true` (pytest-timeout: a per-test-body hang detector, fixture setup uncharged; `@pytest.mark.timeout(N)` with a reason for a test that needs more — the plugin registers that marker itself).

---

## Common Pitfalls

| Problem | Solution |
|---------|----------|
| `.is_err` | `.is_error` (SKUEL003) |
| `@pytest.fixture` on an `async def` fixture | `@pytest_asyncio.fixture` |
| `Mock()` for an async method → "coroutine was never awaited" / not awaitable | `AsyncMock(return_value=Result.ok(...))` |
| Mock returns raw value (`= task`) | Return `Result.ok(task)` — services unwrap Result |
| Mocked backend "passes" for a method that doesn't exist | Guard with an integration round-trip against real Neo4j |
| Unit tests green but a Cypher path broken | Mocks resolve any attribute — run `./dev test-integration` (real Neo4j; CI's `integration_tests` job runs the same tier) |
| New `@pytest.mark.foo` errors | `--strict-markers` — declare it in `pyproject.toml` markers list |
| Mocking domain models (`mock_task.is_overdue.return_value`) | Construct the real frozen dataclass; mock only the backend |
| Event assertions on real bus | Mock bus: `event_bus.publish_async.assert_called_once()` + check event type |
| Test data leaks between integration tests | Depend on `clean_neo4j` (keeps `:User` and `:MigrationRecord` nodes only) |
| `Failed: Timeout (>120.0s) from pytest-timeout` | The test body hung (pytest-timeout) — find the wait that never returns; only a test that provably needs longer gets `@pytest.mark.timeout(N)` |
| A unit test passes alone, fails under `./dev test-unit` | Parallel unsafety — a fixed path, port, or module state another worker also touches; fix the test (`tmp_path`, per-test state), never a serial marker |
| A "today" test goes red in CI between 00:00 and 07:00Z | The host day ≠ the Vancouver day; probe with `time_machine.travel(ts, tick=…)` at 03:00Z (no `faketime` on the laptop) and build days with `today_in(current_zone())` |
| A run fails a batch of "today" tests, and they pass re-run | It crossed midnight (07:00Z in the default zone): read the failure's clock first. Fix: `RUN_TODAY` + `usefixtures("held_run_clock")`; find the rest with `tests/helpers/midnight_probe.py` |
| `Read the clock inside a test, or take the day from tests/helpers/run_clock.py` (unit tier) | The static census (`tests/unit/test_import_time_clock_reads.py`): a clock read at import. `RUN_TODAY` + the hold, or a literal when the test never asks what day it is |
| Proving a new test fails on the old code | `git stash push -- <tree>`, run a scratch copy, `git stash pop` — never while a background suite runs; `git add` a staged deletion first |
| `Task(uid="task:x")` / `"task_001"` in a fixture | Outside the uid grammar — the integration census fails the test. Seed `task.x` (authored); a user seed is `seed_user_uid("name")` (`tests/helpers/seed_uids.py`) |
| `the test wrote uids the uid grammar refuses` | Fix the seed; a test that writes one on purpose carries `@pytest.mark.outside_uid_grammar("why")` (`tests/integration/_graph_census.py`) |
| `the test wrote nodes no read can read` | A raw-Cypher seed holds a value its field's type refuses (a retired enum value, non-JSON metadata) or leaves out a property its class requires: seed every required property, each of its type; a test that writes one on purpose carries `@pytest.mark.stores_unreadable_value("why")` (`tests/integration/_graph_census.py`) |
| `the test wrote properties no read reads` | A raw-Cypher seed stores a key its node's class neither declares nor registers as node state (a User's `username` — its name is `title`): seed the field the read reads, or drop the key; one a backend writes and reads is registered in `NODE_STATE` (`core/models/node_state.py`); a test that writes one on purpose carries `@pytest.mark.stores_undeclared_key("why")` |
| `… is on <module or class>, and no test in it wrote …` | A class or module marker none of its tests earned, judged at its last test when every test in the scope ran — delete it, or move it to the tests that write the finding |
| `RealConfigReadError: a unit test read the real config` (or `…caught the refusal; read at <file:line>`) | A unit test reached the real `get_settings()` (`tests/unit/conftest.py`) — it would pass on the laptop and fail in CI, which has no config. Stub it in the reading module: `monkeypatch.setattr(module, "get_settings", settings_stub(debug=False))` (`tests/helpers/settings_stub.py`); only a test of `get_settings()` itself is `@pytest.mark.reads_real_settings` |
| `These uid literals are outside the uid grammar` (unit tier) | The static census (`tests/unit/test_integration_seed_uids.py`) read a literal in `tests/integration`. Fix it; one the runtime census never sees (scratch container, never written, a property) carries `outside_uid_grammar("why", static_only=True)` |

---

**See Also**: [SKILL.md](SKILL.md) for full patterns · [async-testing.md](async-testing.md) · [fixtures-reference.md](fixtures-reference.md) · [mocking-patterns.md](mocking-patterns.md)
