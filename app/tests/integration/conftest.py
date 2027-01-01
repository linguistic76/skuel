"""
Integration Test Fixtures
==========================

Provides test infrastructure for integration tests with real Neo4j database.

Setup:
- Neo4j testcontainer (shared), plus the bootstrapped app's own (``skuel_app_container``)
- Temporary file system
- Real service instances
"""

import asyncio
import contextlib
import shutil
import tempfile
from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from neo4j import AsyncGraphDatabase

from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.persistence.neo4j.data_version_guard import (
    DATA_MIGRATIONS,
    require_migration_records,
)
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_owner, seed_user_uid

# Whether the app can boot on this run's tier: the one read of the credential store, after
# collection; every test that boots the app carries NEEDS_THE_APP or NEEDS_LIVE_AI.
from tests.integration._app_boot import pytest_collection_modifyitems  # noqa: F401
from tests.integration._container_lifecycle import bounded_neo4j_container

# The graph census: what each test wrote that the graph's invariants refuse — a uid
# outside the grammar, a stored value no read can read, a stored key no read reads.
from tests.integration._graph_census import (  # noqa: F401
    pytest_make_collect_report,
    pytest_runtest_call,
    pytest_runtest_setup,
)

# The graph census's controls write to these: what they write is wiped once it is read.
from tests.integration._graph_census_controls import (  # noqa: F401
    control_app_graph,
    control_graph,
)
from tests.integration._neo4j_pin import NEO4J_SERVER_VERSION, running_kernel_version

# The personal-vault sync rig (ADR-070 / R4) — one fixture, two test files.
from tests.integration._vault_rig import rig  # noqa: F401

# Lazy imports to avoid circular import issues
# These are imported inside fixtures that need them

# NOTE: No custom event_loop fixture needed - pytest-asyncio provides one automatically
# with better cleanup handling for async fixtures


@pytest.fixture(scope="session")
def neo4j_container():
    """
    Start Neo4j container for integration tests.

    Note: Requires Docker to be running.
    Image = the calendar release pinned in infrastructure/docker-compose.yml,
    read from that file by scripts/neo4j_pin.py (through
    tests/integration/_neo4j_pin.py) — one authored site, nothing to bump
    here (ADR-067 § 3a). JVM sizing and the reaper handshake
    come from the shared builder (tests/integration/_container_lifecycle.py).

    ⚠ The APOC profile here is DELIBERATELY more permissive than compose, which
    sets both `..._unrestricted` and `..._allowlist` to `apoc.meta.*`. Do not
    "fix" it to match production: this fixture's job is plugin liveness ("did
    the image bump break APOC?"), which needs `apoc.version()` — itself outside
    `apoc.meta.*` — plus the wider namespaces the canary probes.

    The production profile is exercised separately, against its own container,
    by tests/integration/test_apoc_allowlist_lockdown.py, which also uses THIS
    fixture as the positive control for its refusal assertions. Both profiles
    are load-bearing; neither replaces the other.
    """
    container = bounded_neo4j_container()
    container.with_env("NEO4J_PLUGINS", '["apoc"]')
    # Allow APOC procedures without role checks
    container.with_env("NEO4J_dbms_security_procedures_unrestricted", "apoc.*")

    # Start container
    container.start()

    yield container

    # Cleanup
    container.stop()


@pytest.fixture(scope="session")
def neo4j_uri(neo4j_container):
    """Get Neo4j connection URI."""
    return neo4j_container.get_connection_url()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def neo4j_driver(neo4j_uri):
    """Create Neo4j driver connected to test container.

    Opened like the app opens a graph: the container starts empty, so the
    data-version check stamps it with every migration record
    (``data_version_guard.DATA_MIGRATIONS``). Every fixture that clears the graph
    keeps the records (``clean_neo4j``).
    """
    driver = AsyncGraphDatabase.driver(neo4j_uri, auth=("neo4j", "testpassword"))

    # Verify connection
    async with driver.session() as session:
        result = await session.run("RETURN 1 as test")
        record = await result.single()
        assert record["test"] == 1
    await require_migration_records(driver, DATA_MIGRATIONS)

    yield driver

    # Cleanup
    await driver.close()


@pytest.fixture
def connection_settings() -> Generator[None]:
    """Settings a ``Neo4jConnection`` can be built against, for a test that opens one.

    ``Neo4jConnection`` reads ``get_settings()`` for its driver config, and the
    settings validate a Neo4j password even when the connection is handed its own.
    A developer's credential store has one; CI's environment has none, so the
    container's is put in the environment (the ``skuel_app`` fixture's way), and
    the cached settings are rebuilt on the way in and out.
    """
    from core.config.settings import reload_config

    with pytest.MonkeyPatch.context() as env:
        env.setenv("NEO4J_PASSWORD", "testpassword")
        reload_config()
        yield
    reload_config()


@pytest.fixture(scope="module")
def scratch_neo4j_container():
    """A graph of its own for one module, for tests that empty or read the WHOLE graph.

    The data-version guard needs an empty graph, and the UTC instants migration's
    census reads every stamp on the graph — the shared container, full of the
    session's users and every test's leftovers, is neither. Module-scoped, so the
    container is stopped when its module is done rather than held all session.
    """
    container = bounded_neo4j_container()
    container.start()
    yield container
    container.stop()


@pytest.fixture(scope="session")
def skuel_app_container():
    """
    The bootstrapped app's own Neo4j — the pinned image, a private graph.

    Deliberately NOT the shared ``neo4j_container``: bootstrapping the app
    syncs its schema into whatever graph it reaches — uniqueness constraints
    on ``:User`` uid and email among ~70 indexes — and the shared graph is not
    a graph those constraints accept. ``clean_neo4j`` preserves ``:User`` nodes
    across tests and the suite seeds the same uid / email more than once, so
    the sync fails on the duplicates, and a half-synced constraint set then
    refuses later tests' user writes. A private graph keeps the app fixture
    independent of suite order in both directions.

    No APOC: the runtime calls no ``apoc.*`` procedure (SKUEL001), and the
    plugin liveness canary has the shared container for that.
    """
    container = bounded_neo4j_container()

    container.start()
    yield container
    container.stop()


async def _stop_graph_health_poller() -> None:
    """Cancel the poller ``bootstrap_skuel()`` starts, and wait for it to unwind.

    The app runs it until process exit. Left running here, it is suspended inside a
    transaction when the driver closes, and the connection that transaction holds
    outlives the event loop — the driver's ``__del__`` then raises at interpreter exit.
    """
    from scripts.dev import bootstrap

    task = bootstrap._graph_health_task
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    bootstrap._graph_health_task = None


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def skuel_app(skuel_app_container, tmp_path_factory):
    """
    Bootstrap the whole SKUEL app once per session — against its own testcontainer.

    ``bootstrap_skuel()`` takes its Neo4j target from the process environment
    (``DatabaseConfig.from_env`` reads ``NEO4J_URI`` / ``NEO4J_USERNAME``), and
    ``tests/conftest.py``'s ``load_dotenv()`` has already filled that
    environment from ``.env`` — whose ``NEO4J_URI`` is the production AuraDB
    instance. So the container is written over those variables here, BEFORE
    the cached settings are built, and the kernel check below refuses to yield
    an app whose driver reached anything else.

    The password only has to be non-empty for config validation: the
    container runs with auth disabled and ignores the tuple. ``get_credential``
    reads the credential store before the environment, so on a machine with a
    keychain the stored value is what the driver sends (and the container
    ignores); the env value fills a store-less process (CI).

    The app's tier is the run's (``tests/conftest.py``): CORE, or FULL under ``--live-ai``.

    The app's analytics service is given a session temp directory as its report
    directory: the default is ``data/reports`` in the working tree, which a test
    that calls the service's file writer must leave as it found it.

    Consumers: every integration module that drives the composed app — its
    routes, its services or its driver (each takes ``skuel_app: FastHTMLApp``),
    the RAG data fixtures below (which write through the app's driver, i.e. into
    this graph), and ``test_skuel_app_fixture.py`` — this guard, kept as a
    permanent test.
    """
    from core.config.settings import reload_config
    from scripts.dev.bootstrap import bootstrap_skuel

    with pytest.MonkeyPatch.context() as env:
        env.setenv("NEO4J_URI", skuel_app_container.get_connection_url())
        env.setenv("NEO4J_USERNAME", "neo4j")
        env.setenv("NEO4J_PASSWORD", "testpassword")
        # get_settings() is lru_cached — anything that built it earlier in the
        # session built it against .env.
        reload_config()

        container = await bootstrap_skuel()
        env.setattr(
            container.services.analytics,
            "report_dir",
            tmp_path_factory.mktemp("analytics_reports"),
        )
        try:
            version = await running_kernel_version(container.services.neo4j_driver)
            if version != NEO4J_SERVER_VERSION:
                raise RuntimeError(
                    f"skuel_app bootstrapped against a Neo4j kernel reporting {version!r}, "
                    f"not the pinned testcontainer ({NEO4J_SERVER_VERSION!r}). An '-aura' "
                    "suffix means the app read .env's NEO4J_URI — the production graph. "
                    "Refusing to yield it."
                )
            yield container.app
        finally:
            await _stop_graph_health_poller()
            await container.services.cleanup()
            reload_config()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def ensure_test_users(neo4j_driver):
    """
    Ensure all test user UIDs have User nodes in the database.

    This fixture creates User nodes for all UIDs used across integration tests,
    preventing "User not found" errors when creating user relationships.

    Created before any tests run (session scope).
    """
    from datetime import UTC, datetime

    # All test user UIDs used across integration tests
    test_user_uids = [
        seed_user_uid("test"),
        seed_user_uid("test_event_ku_flow"),
        seed_user_uid("test_goal_recommendations"),
        seed_user_uid("test_habit_goal_flow"),
        seed_user_uid("test_integration"),
        seed_user_uid("test_ku_lp_flow"),
        seed_user_uid("test_task_goal_flow"),
        seed_user_uid("mike"),  # Used in askesis tests
        seed_user_uid("test_123"),  # Used in some tests
        seed_user_uid("test_456"),  # Used in some tests
        # Semantic search integration test users
        seed_user_uid("test_learning"),
        seed_user_uid("discovery"),
        seed_user_uid("test_perf"),
        # Per-domain core-operations suites. These became REQUIRED when the CRUD
        # door started writing the (User)-[:OWNS]->(entity) edge in the same
        # statement as the node: an entity owned by a user that does not exist
        # is the exact shape that used to diverge the two OWNER_ONLY read
        # mechanisms, so `create` now refuses it instead of leaving an orphan.
        # A new test that creates owned entities must add its uid here — the
        # failure names the missing owner.
        seed_user_uid("test_user"),
        seed_user_uid("test_tasks_core"),
        seed_user_uid("test_goals_core"),
        seed_user_uid("test_habits_core"),
        seed_user_uid("test_events_core"),
        seed_user_uid("test_choices_core"),
        seed_user_uid("test_principles_core"),
        seed_user_uid("test_async_embeddings"),
        seed_user_uid("intent_pipeline"),
        seed_user_uid("cascade"),
        seed_user_uid("other"),
        # paths_completed counts (:User)-[:ENROLLED_IN {status: completed}]->
        # edges the real enroll door and progress recount write.
        seed_user_uid("paths_completed"),
        seed_user_uid("paths_other"),
        # completion_velocity's trailing window counts (:User)-[:OWNS]->(:Task)
        # rows by completion_date, so each window shape needs a real owner.
        seed_user_uid("velocity_window"),
        seed_user_uid("velocity_stale"),
        seed_user_uid("velocity_vault"),
        # consistency_score's trailing window counts
        # (:User)-[:OWNS]->(:HabitCompletion) rows by completed_at, so each
        # window shape needs a real owner.
        seed_user_uid("consistency_window"),
        seed_user_uid("consistency_stale"),
        seed_user_uid("consistency_bulk"),
        # The HabitCompletion native/string completed_at split — seeded rows hang
        # off a real owner via :OWNS, like every other completion.
        seed_user_uid("temporal_split"),
        # The windowed completion reads seed both completed_at shapes off this owner.
        seed_user_uid("completion_range"),
        # The vault ✅ write-back round trip: the real sync ingests a temp
        # vault as this owner and the extracted Tasks hang off it via :OWNS.
        seed_user_uid("vault_done_hash"),
        # The status-guarded write primitive (ADR-087): its branch matrix and its
        # concurrency proof create real owned Tasks and race writers against them.
        seed_user_uid("status_guard"),
        # The three-click sequence (complete → Undo → complete) driven through the
        # real Task services — its tasks are owned like any other.
        seed_user_uid("three_click"),
        # The Goal complete → reopen → complete cycle (ADR-087 PR-3): the stamp clear
        # and the progress reset ride one write-time condition, proven on real goals.
        seed_user_uid("goal_cycle"),
        # The goal progress dashboard's habit and knowledge figures (F8-4): the
        # supporting habit's completions hang off this owner via :OWNS and its
        # mastery is the owner's :MASTERED edge.
        seed_user_uid("goal_dashboard"),
        # The Askesis aggregation tool's backend count (tool-selection first
        # slice): OWNS-scoped achieved-goal counts, plus a second owner to prove
        # cross-tenant isolation in the query itself.
        seed_user_uid("agg_count"),
        seed_user_uid("agg_other"),
        # Instant and calendar-day reads over rows seeded through their real writers:
        # an insight's native stamps served by its route, the embodiment window over
        # recorded habit completions, and an event's calendar-day reads.
        seed_user_uid("insight_native"),
        seed_user_uid("embodiment_window"),
        seed_user_uid("event_calendar_days"),
        seed_user_uid("ku_application_discovery"),
        # The owner the run ingests as. A file that names no owner is stamped with
        # it, so the bulk door's unknown-owner refusal (ADR-086) makes it REQUIRED.
        INGESTION_TEST_OWNER,
    ]

    async def create_users():
        """Create all test User nodes."""
        async with neo4j_driver.session() as session:
            for user_uid in dict.fromkeys(test_user_uids):
                result = await session.run(
                    """
                    MERGE (u:User {uid: $user_uid})
                    ON CREATE SET u.title = $user_uid,
                                  u.created_at = datetime($created_at)
                    """,
                    user_uid=user_uid,
                    created_at=datetime.now(UTC).isoformat(),
                )
                await result.consume()  # Ensure transaction commits

    # Create all test users before tests
    await create_users()

    yield

    # Cleanup after all tests (delete test users)
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (u:User)
            WHERE u.uid IN $user_uids
            DETACH DELETE u
            """,
            user_uids=test_user_uids,
        )


@pytest_asyncio.fixture
async def clean_neo4j(neo4j_driver, create_moc_test_user, ensure_test_users):
    """
    Clean Neo4j database before each test (after creating test users).

    Deletes all nodes EXCEPT User nodes, which are preserved across tests
    for user relationship creation, and the graph's migration record, which
    a connection opened onto the graph afterwards reads (``data_version_guard.py``).

    Also ensures vector indexes are created for semantic search tests.
    """

    async def cleanup():
        async with neo4j_driver.session() as session:
            # Delete all nodes except User nodes and the migration record
            await session.run(
                "MATCH (n) WHERE NOT n:User AND NOT n:MigrationRecord DETACH DELETE n"
            )

    async def create_vector_indexes():
        """Create the vector indexes the semantic search tests query.

        The whole-corpus ``:Entity`` index and the ``:Ku`` index — the one the
        hub's learning-aware search reads (``LEARNING_STATE_LABELS``).
        """
        async with neo4j_driver.session() as session:
            for index_name, label in (
                ("entity_embedding_idx", "Entity"),
                ("ku_embedding_idx", "Ku"),
            ):
                result = await session.run(f"""
                    CREATE VECTOR INDEX {index_name} IF NOT EXISTS
                    FOR (n:{label})
                    ON (n.embedding)
                    OPTIONS {{
                        indexConfig: {{
                            `vector.dimensions`: 1024,
                            `vector.similarity_function`: 'cosine'
                        }}
                    }}
                """)
                await result.consume()  # Ensure transaction commits

    # Cleanup before test
    await cleanup()

    # Create indexes after cleanup
    await create_vector_indexes()

    yield

    # Cleanup after test
    await cleanup()


@pytest.fixture
def temp_yaml_dir() -> Generator[Path]:
    """Create temporary directory for YAML files."""
    temp_dir = tempfile.mkdtemp(prefix="skuel_yaml_test_")
    yield Path(temp_dir)
    shutil.rmtree(temp_dir)


@pytest.fixture
def production_backends(neo4j_driver):
    """Every backend the composition root builds, over the shared container.

    ``create_all_backends`` is the one constructor of the domain backends; a test
    never copies its arguments (``tests/unit/test_production_backend_census.py``).
    Function-scoped: a test that patches a backend method patches only its own.
    """
    return build_production_backends(neo4j_driver)


@pytest.fixture
def ku_backend(production_backends):
    """The composition root's Ku backend."""
    return production_backends["ku_backend"]


@pytest_asyncio.fixture
async def ingestion_service(neo4j_driver):
    """Create real UnifiedIngestionService."""

    service = build_ingestion_service(driver=neo4j_driver, default_user_uid=INGESTION_TEST_OWNER)

    yield service


@pytest_asyncio.fixture
async def user_service(neo4j_driver, production_backends):
    """Create UserService for user-entity tracking tests."""
    from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
    from adapters.persistence.neo4j.user_context_queries import UserContextQueryExecutor
    from core.services.user_service import UserService

    user_backend = production_backends["users_backend"]

    # UserService takes an injected UserContextQueryExecutor for context building
    # (built at the composition root in production). Mirror that here.
    # The cross-domain backend initializes the stats aggregator (used by
    # get_profile_hub_data) — mirrors services_bootstrap.
    query_executor = Neo4jQueryExecutor(neo4j_driver)
    service = UserService(
        user_repo=user_backend,
        query_executor=UserContextQueryExecutor(query_executor),
        cross_domain_backend=production_backends["cross_domain_backend"],
    )

    yield service


@pytest_asyncio.fixture
async def test_user(neo4j_driver):
    """
    Create and return a test User object for rich context pattern tests.

    Returns a User domain model that can be used in tests that need access
    to user properties (e.g., test_user.uid).
    """
    from datetime import UTC, datetime

    from core.models.user.user import User

    # Create a test user with minimal required fields
    test_user_obj = User(
        uid=seed_user_uid("test_rich_context"),
        title="Test User",
        description="User for rich context pattern tests",
        email="test@example.com",
        display_name="Test User",
        created_at=datetime.now(UTC),
        is_active=True,
    )

    # Ensure the user exists in Neo4j
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MERGE (u:User {uid: $uid})
            ON CREATE SET
                u.title = $title,
                u.description = $description,
                u.email = $email,
                u.display_name = $display_name,
                u.created_at = datetime($created_at),
                u.is_active = $is_active
            """,
            uid=test_user_obj.uid,
            title=test_user_obj.title,
            description=test_user_obj.description,
            email=test_user_obj.email,
            display_name=test_user_obj.display_name,
            created_at=test_user_obj.created_at.isoformat(),
            is_active=test_user_obj.is_active,
        )

    yield test_user_obj

    # Cleanup: Delete the test user from Neo4j
    async with neo4j_driver.session() as session:
        await session.run(
            "MATCH (u:User {uid: $uid}) DETACH DELETE u",
            uid=test_user_obj.uid,
        )


@pytest_asyncio.fixture
async def create_test_users(neo4j_driver):
    """Ensure the user_test_123/user_test_456 User nodes exist (idempotent MERGE).

    Deliberately NO per-test teardown: these two uids are also owned by the
    session-scoped ``ensure_test_users`` fixture, and a function-scoped
    DETACH DELETE here destroyed them for every later test in the session —
    an order-dependent failure (surfaced 2026-08-21 by the ownership-bundle
    PR-2 run: ``test_reingest_removes_stale_owner_edge`` found user_test_123
    gone whenever a tracking test had run first). Session-end cleanup in
    ``ensure_test_users`` deletes them once, at the right time.
    """
    from datetime import UTC, datetime

    async with neo4j_driver.session() as session:
        for user_uid in (seed_user_uid("test_123"), seed_user_uid("test_456")):
            await session.run(
                """
                MERGE (u:User {uid: $user_uid})
                ON CREATE SET u.title = $user_uid,
                              u.created_at = datetime($created_at)
                RETURN u
                """,
                user_uid=user_uid,
                created_at=datetime.now(UTC).isoformat(),
            )


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def create_moc_test_user(neo4j_driver):
    """Create test user node for MOC integration tests."""
    from datetime import UTC, datetime

    async with neo4j_driver.session() as session:
        result = await session.run(
            """
            MERGE (u:User {uid: $user_uid}) ON CREATE SET u.title = $user_uid
            ON CREATE SET u.created_at = datetime($created_at)
            RETURN u
            """,
            user_uid=seed_user_uid("test_integration"),
            created_at=datetime.now(UTC).isoformat(),
        )
        await result.consume()  # Ensure transaction commits

    yield

    # Cleanup after all tests
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MATCH (u:User {uid: $user_test_integration})
            DETACH DELETE u
            """,
            user_test_integration=seed_user_uid("test_integration"),
        )


@pytest_asyncio.fixture
async def services(neo4j_driver, production_backends):
    """
    Create unified services fixture with all domain services and their relationship services.

    Provides access to:
    - services.choices.relationships
    - services.principles.relationships
    - services.lp.relationships
    - services.ps.graph
    - services.ps.semantic
    """
    from dataclasses import dataclass
    from unittest.mock import MagicMock

    from core.models.pathways.path_step import PathStep
    from core.services.choices_service import ChoicesService
    from core.services.events_service import EventsService
    from core.services.goals_service import GoalsService
    from core.services.lp_service import LpService
    from core.services.principles_service import PrinciplesService
    from core.services.ps_service import PsService
    from core.services.tasks_service import TasksService
    from core.services.user_service import UserService

    @dataclass
    class TestServices:
        """Container for test services."""

        choices: ChoicesService
        principles: PrinciplesService
        lp: LpService
        ps: PsService
        knowledge: PsService  # Alias for ps (used by rich context tests)
        learning_paths: LpService  # Alias for lp (used by curriculum tests)
        path_steps: PsService  # Alias for ps (used by curriculum tests)
        tasks: TasksService
        goals: GoalsService
        events: EventsService
        users: UserService

    # Test backend wrapper - accepts dicts and converts to dataclasses
    class TestBackendWrapper:
        """Wrapper to make backends accept dicts (for test compatibility)."""

        def __init__(self, backend, model_class):
            self.backend = backend
            self.model_class = model_class
            # Expose driver for test access
            self.driver = backend.driver

        async def create(self, entity):
            """Create - accepts dict or dataclass.

            A dict holds model values (an ``EntityType`` member, dates), not their
            JSON form: a leaf model refuses its type as a plain string. Pass the
            model itself.
            """
            import dataclasses

            # Convert a dataclass (a domain model) to a dict first
            if dataclasses.is_dataclass(entity) and not isinstance(entity, type):
                # Manually extract fields to avoid deepcopy issues
                entity = {f.name: getattr(entity, f.name) for f in dataclasses.fields(entity)}

            # Now convert dict to target model class
            if isinstance(entity, dict):
                # Filter to only valid fields for the model
                if dataclasses.is_dataclass(self.model_class):
                    valid_fields = {f.name for f in dataclasses.fields(self.model_class)}
                    filtered_dict = {k: v for k, v in entity.items() if k in valid_fields}
                    entity = self.model_class(**filtered_dict)  # type: ignore[operator]
                else:
                    entity = self.model_class(**entity)

            return await self.backend.create(entity)

        def __getattr__(self, name):
            """Forward all other calls to backend."""
            return getattr(self.backend, name)

    # Create backends with test wrappers
    from core.models.event.event import Event
    from core.models.goal.goal import Goal
    from core.models.principle.principle import Principle
    from core.models.task.task import Task

    raw_tasks_backend = production_backends["tasks_backend"]
    tasks_backend = TestBackendWrapper(raw_tasks_backend, Task)

    raw_goals_backend = production_backends["goals_backend"]
    goals_backend = TestBackendWrapper(raw_goals_backend, Goal)

    raw_events_backend = production_backends["events_backend"]
    events_backend = TestBackendWrapper(raw_events_backend, Event)

    raw_ps_backend = production_backends["ps_backend"]
    ps_backend = TestBackendWrapper(raw_ps_backend, PathStep)

    from core.models.pathways.learning_path import LearningPath

    raw_lp_backend = production_backends["lp_backend"]
    lp_backend = TestBackendWrapper(raw_lp_backend, LearningPath)

    raw_principles_backend = production_backends["principles_backend"]
    principles_backend = TestBackendWrapper(raw_principles_backend, Principle)

    choices_backend = production_backends["choices_backend"]
    users_backend = production_backends["users_backend"]

    # Mock GraphIntelligenceService for services that require it
    mock_graph_intel = MagicMock()

    # Create QueryExecutor adapter for services that require it
    from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
    from adapters.persistence.neo4j.user_context_queries import UserContextQueryExecutor

    query_executor = Neo4jQueryExecutor(neo4j_driver)

    # Cross-domain query service (graph-direct cross-domain reads)
    from core.services.cross_domain import CrossDomainQueryService

    cross_domain_query = CrossDomainQueryService(production_backends["cross_domain_backend"])

    # The one knowledge intelligence every activity facade is handed, built as the
    # composition root builds it.
    from core.services.knowledge import ActivityKnowledgeIntelligenceService

    activity_knowledge_intelligence = ActivityKnowledgeIntelligenceService(
        backend=production_backends["activity_entity_backend"],
        graph_intel=mock_graph_intel,
    )

    # Create Choices service (requires graph_intel + cross_domain_query)
    choices_service = ChoicesService(
        backend=choices_backend,
        graph_intel=mock_graph_intel,
        cross_domain_query=cross_domain_query,
        activity_knowledge_intelligence=activity_knowledge_intelligence,
    )

    # Create Principles service (requires graph_intel + cross_domain_query)
    principles_service = PrinciplesService(
        backend=principles_backend,
        graph_intel=mock_graph_intel,
        cross_domain_query=cross_domain_query,
        activity_knowledge_intelligence=activity_knowledge_intelligence,
    )

    # Create PS service (used by LP service)
    # January 2026: graph_intel now REQUIRED for unified Curriculum architecture.
    # ps_intelligence_backend mirrors the production composition root (built here,
    # injected — the service never imports the adapter, ADR-044 / SKUEL022) so
    # ps.intelligence practice/readiness reads work against the testcontainer.

    ps_service = PsService(
        backend=ps_backend,
        graph_intel=mock_graph_intel,
        ps_intelligence_backend=production_backends["ps_intelligence_backend"],
    )

    # Create LP service (January 2026: intelligence created internally)
    lp_service = LpService(
        backend=lp_backend,
        ps_service=ps_service,
        graph_intel=mock_graph_intel,
    )

    # Create Tasks service (requires graph_intel + cross_domain_query)
    tasks_service = TasksService(
        backend=tasks_backend,
        cross_domain_query=cross_domain_query,
        graph_intel=mock_graph_intel,
        activity_knowledge_intelligence=activity_knowledge_intelligence,
    )

    # Create Goals service (requires graph_intel + cross_domain_query)
    goals_service = GoalsService(
        backend=goals_backend,
        graph_intel=mock_graph_intel,
        cross_domain_query=cross_domain_query,
        activity_knowledge_intelligence=activity_knowledge_intelligence,
    )

    # Create Events service (requires graph_intel + cross_domain_query)
    events_service = EventsService(
        backend=events_backend,
        graph_intel=mock_graph_intel,
        cross_domain_query=cross_domain_query,
        activity_knowledge_intelligence=activity_knowledge_intelligence,
    )

    # Create Users service (inject the UserContextQueryExecutor for context building)
    users_service = UserService(
        user_repo=users_backend, query_executor=UserContextQueryExecutor(query_executor)
    )

    # PATCH: Expose backends through core services for test access
    # Tests expect services.{domain}.core.backend.driver
    # But core services have .repo, not .backend
    # Add .backend as an alias for .repo + driver access
    tasks_service.core.backend = tasks_backend
    goals_service.core.backend = goals_backend
    events_service.core.backend = events_backend
    ps_service.core.backend = ps_backend
    lp_service.core.backend = lp_backend
    principles_service.core.backend = principles_backend

    services_container = TestServices(
        choices=choices_service,
        principles=principles_service,
        lp=lp_service,
        ps=ps_service,
        knowledge=ps_service,  # Alias for ps (used by rich context tests)
        learning_paths=lp_service,  # Alias for lp (used by curriculum tests)
        path_steps=ps_service,  # Alias for ps (used by curriculum tests)
        tasks=tasks_service,
        goals=goals_service,
        events=events_service,
        users=users_service,
    )

    yield services_container


# ============================================================================
# LP Relationship Service Fixtures
# ============================================================================


@pytest_asyncio.fixture
async def lp_relationship_service(services):
    """
    Provide LP relationship service for integration tests.

    Accesses the UnifiedRelationshipService through the LP service facade.
    Used by test_lp_relationships_integration.py.
    """
    return services.lp.relationships


@pytest_asyncio.fixture
async def create_relationship(neo4j_driver):
    """
    Fixture to create relationships in Neo4j for testing.

    Provides a helper function that creates nodes and relationships
    between entities for integration tests.
    """

    async def _create_relationship(
        from_uid: str,
        from_label: str,
        to_uid: str,
        to_label: str,
        rel_type: str,
        properties: dict | None = None,
    ):
        """Create a relationship between two nodes (creating nodes if needed)."""
        async with neo4j_driver.session() as session:
            # Build properties clause for relationship
            props_clause = ""
            if properties:
                props_parts = [f"{k}: ${k}" for k in properties]
                props_clause = " {" + ", ".join(props_parts) + "}"

            # Create query with MERGE for nodes and CREATE for relationship
            # Each end takes the properties its class requires: a title, and an owner
            # when it is a user's activity (curriculum has none).
            query = f"""
                MERGE (a:{from_label} {{uid: $from_uid}})
                  ON CREATE SET a.title = $from_uid, a.user_uid = $from_owner,
                    a.created_at = datetime(), a.updated_at = datetime()
                MERGE (b:{to_label} {{uid: $to_uid}})
                  ON CREATE SET b.title = $to_uid, b.user_uid = $to_owner,
                    b.created_at = datetime(), b.updated_at = datetime()
                CREATE (a)-[r:{rel_type}{props_clause}]->(b)
                RETURN r
            """

            params = {
                "from_uid": from_uid,
                "to_uid": to_uid,
                "from_owner": seed_owner(from_label, seed_user_uid("relationship_seed")),
                "to_owner": seed_owner(to_label, seed_user_uid("relationship_seed")),
            }
            if properties:
                params.update(properties)

            await session.run(query, params)

    yield _create_relationship


@pytest_asyncio.fixture
async def count_relationships(neo4j_driver):
    """
    Fixture to count relationships in Neo4j for testing.

    Provides a helper function that counts outgoing relationships
    of a specific type from an entity.
    """

    async def _count_relationships(uid: str, rel_type: str) -> int:
        """Count outgoing relationships of a specific type."""
        async with neo4j_driver.session() as session:
            query = f"""
                MATCH (n {{uid: $uid}})-[r:{rel_type}]->()
                RETURN count(r) as count
            """
            result = await session.run(query, uid=uid)
            record = await result.single()
            return record["count"] if record else 0

    yield _count_relationships


# ============================================================================
# RAG Test Data Fixtures
# ============================================================================


@pytest_asyncio.fixture
async def populated_test_data(skuel_app: FastHTMLApp):
    """
    Populate Neo4j with test data for RAG tests.

    Creates:
    - Test user with context
    - Sample knowledge units
    - Prerequisites relationships

    Used by:
    - test_askesis_ask_endpoint.py
    - test_askesis_rag_wiring.py
    """
    from datetime import UTC, datetime

    # Get driver from bootstrapped services
    services = skuel_app.state.services
    driver = services.neo4j_driver

    test_user_uid = seed_user_uid("test_rag")

    # Test knowledge units for RAG tests
    test_kus = [
        {
            "uid": "ku.async-programming",
            "title": "Async Programming",
            "description": "Concurrent code patterns in Python",
            "domain": "programming",
        },
        {
            "uid": "ku.python-basics",
            "title": "Python Basics",
            "description": "Python fundamentals and syntax",
            "domain": "programming",
        },
        {
            "uid": "ku.concurrency",
            "title": "Concurrency Patterns",
            "description": "Making code run in parallel",
            "domain": "programming",
        },
    ]

    async with driver.session() as session:
        # Create test user (title is required by User dataclass)
        await session.run(
            """
            MERGE (u:User {uid: $user_uid})
            ON CREATE SET u.title = $user_uid, u.created_at = datetime($created_at)
            """,
            user_uid=test_user_uid,
            created_at=datetime.now(UTC).isoformat(),
        )

        # Create test knowledge units
        for ku in test_kus:
            await session.run(
                """
                MERGE (k:Entity {uid: $uid})
                ON CREATE SET
                    k.title = $title,
                    k.description = $description,
                    k.domain = $domain,
                    k.created_at = datetime($created_at),
                    k.updated_at = datetime($created_at)
                """,
                uid=ku["uid"],
                title=ku["title"],
                description=ku["description"],
                domain=ku["domain"],
                created_at=datetime.now(UTC).isoformat(),
            )

        # Create prerequisite relationship: async_programming REQUIRES python_basics
        await session.run(
            """
            MATCH (a:Entity {uid: 'ku.async-programming'})
            MATCH (b:Entity {uid: 'ku.python-basics'})
            MERGE (a)-[:REQUIRES]->(b)
            """
        )

    yield {
        "user_uid": test_user_uid,
        "knowledge_uids": [ku["uid"] for ku in test_kus],
    }

    # Cleanup - remove test data
    async with driver.session() as session:
        # Delete test KUs
        await session.run(
            """
            MATCH (k:Entity)
            WHERE k.uid IN $uids
            DETACH DELETE k
            """,
            uids=[ku["uid"] for ku in test_kus],
        )
        # Delete test user
        await session.run(
            """
            MATCH (u:User {uid: $user_uid})
            DETACH DELETE u
            """,
            user_uid=test_user_uid,
        )


# ========================================================================
# GUIDED PIPELINE TEST DATA (Askesis ZPD + GuidanceMode path)
# ========================================================================


@pytest_asyncio.fixture
async def enrolled_user_with_lp(skuel_app: FastHTMLApp):
    """
    Populate Neo4j with the minimum graph for Askesis's guided pipeline to activate.

    The guided pipeline requires (all three must be true):
    1. The enrollment gate passes (PS-first): user_context.current_ps_uids or
       user_context.enrolled_path_uids is non-empty
    2. user_context.active_path_steps_rich has a non-mastered candidate
       → (User)-[:IN_PROGRESS]->(PathStep) where ps.status in ['draft','active']
          and the user holds no MASTERED edge to it
    3. The PathStep references at least one Ku

    The PathStep also REQUIRES_KNOWLEDGE an evidenced prerequisite Ku, so the
    citations branch (PREREQUISITE intent + a matched knowledge entity) has a
    citation to retrieve.

    Uses direct Cypher so the fixture doesn't depend on service-level wiring
    that itself might be under test.
    """
    from datetime import UTC, datetime

    services = skuel_app.state.services
    driver = services.neo4j_driver

    user_uid = seed_user_uid("test_guided")
    lp_uid = "lp.test.guided-pipeline"
    ps_uid = "ps.test.guided-step"
    ku_uid = "ku.test-guided-concept"  # kind derives from the :Ku label/entity_type, never the uid spelling
    prereq_ku_uid = "ku.test-guided-prerequisite"
    created_at = datetime.now(UTC).isoformat()

    async with driver.session() as session:
        # User (MEMBER role so per-user tier gate passes; title required by User dataclass)
        await session.run(
            """
            MERGE (u:User {uid: $user_uid})
            SET u.title = $user_uid, u.role = 'MEMBER', u.created_at = datetime($ts)
            """,
            user_uid=user_uid,
            ts=created_at,
        )

        # Ku — knowledge unit the PathStep teaches
        await session.run(
            """
            MERGE (k:Entity:Ku {uid: $uid})
            SET k.title = 'Test Guided Concept',
                k.entity_type = 'ku',
                k.description = 'A concept used to verify guided pipeline activation',
                k.status = 'active',
                k.created_at = datetime($ts),
                k.updated_at = datetime($ts)
            """,
            uid=ku_uid,
            ts=created_at,
        )

        # LearningPath
        await session.run(
            """
            MERGE (lp:Entity:LearningPath {uid: $uid})
            SET lp.title = 'Test Guided LP',
                lp.entity_type = 'learning_path',
                lp.status = 'active',
                lp.created_at = datetime($ts),
                lp.updated_at = datetime($ts)
            """,
            uid=lp_uid,
            ts=created_at,
        )

        # PathStep — non-mastered and readable, so choose_path_step chooses it.
        # Kus are resolved via edges/entity_type (context_retriever), not uid shape.
        await session.run(
            """
            MERGE (ps:Entity:PathStep {uid: $uid})
            SET ps.title = 'Test Guided PathStep',
                ps.entity_type = 'path_step',
                ps.status = 'active',
                ps.mastery_threshold = 0.7,
                ps.intent = 'Verify guided pipeline activation',
                ps.knowledge_uids = [$ku_uid],
                ps.created_at = datetime($ts),
                ps.updated_at = datetime($ts)
            """,
            uid=ps_uid,
            ku_uid=ku_uid,
            ts=created_at,
        )

        # LP → PS containment
        await session.run(
            """
            MATCH (lp:LearningPath {uid: $lp_uid})
            MATCH (ps:PathStep {uid: $ps_uid})
            MERGE (lp)-[:CONTAINS_STEP]->(ps)
            """,
            lp_uid=lp_uid,
            ps_uid=ps_uid,
        )

        # PS → Ku via CONTAINS_KNOWLEDGE (what the MEGA-query traverses for knowledge_relationships)
        await session.run(
            """
            MATCH (ps:PathStep {uid: $ps_uid})
            MATCH (k:Ku {uid: $ku_uid})
            MERGE (ps)-[:CONTAINS_KNOWLEDGE]->(k)
            """,
            ps_uid=ps_uid,
            ku_uid=ku_uid,
        )

        # PS → prerequisite Ku via an EVIDENCED REQUIRES_KNOWLEDGE edge (outgoing
        # from the step, per the graph contract) — what the Askesis citations
        # branch reads: a PREREQUISITE question that matches this PathStep cites
        # this edge's source + evidence.
        await session.run(
            """
            MERGE (k:Entity:Ku {uid: $prereq_ku_uid})
            SET k.title = 'Test Guided Prerequisite',
                k.entity_type = 'ku',
                k.description = 'What the guided step builds on',
                k.status = 'active',
                k.created_at = datetime($ts),
                k.updated_at = datetime($ts)
            WITH k
            MATCH (ps:PathStep {uid: $ps_uid})
            MERGE (ps)-[r:REQUIRES_KNOWLEDGE]->(k)
            SET r.source = 'curriculum',
                r.confidence = 0.9,
                r.evidence = ['Fixture: the guided step is authored on this concept']
            """,
            prereq_ku_uid=prereq_ku_uid,
            ps_uid=ps_uid,
            ts=created_at,
        )

        # Enrollment: (User)-[:ENROLLED_IN]->(LearningPath) → populates enrolled_path_uids
        await session.run(
            """
            MATCH (u:User {uid: $user_uid})
            MATCH (lp:LearningPath {uid: $lp_uid})
            MERGE (u)-[:ENROLLED_IN]->(lp)
            """,
            user_uid=user_uid,
            lp_uid=lp_uid,
        )

        # Actively studying: (User)-[:IN_PROGRESS]->(PathStep) → populates
        # active_path_steps_rich + current_ps_uids (the edge PsMasteryService writes)
        await session.run(
            """
            MATCH (u:User {uid: $user_uid})
            MATCH (ps:PathStep {uid: $ps_uid})
            MERGE (u)-[:IN_PROGRESS]->(ps)
            """,
            user_uid=user_uid,
            ps_uid=ps_uid,
        )

    yield {
        "user_uid": user_uid,
        "lp_uid": lp_uid,
        "ps_uid": ps_uid,
        "ku_uid": ku_uid,
        "prereq_ku_uid": prereq_ku_uid,
    }

    # Cleanup
    async with driver.session() as session:
        await session.run(
            """
            MATCH (n)
            WHERE n.uid IN $uids
            DETACH DELETE n
            """,
            uids=[user_uid, lp_uid, ps_uid, ku_uid, prereq_ku_uid],
        )


# ========================================================================
# ASYNC EMBEDDING TEST FIXTURES (January 2026)
# ========================================================================


@pytest.fixture
def embeddings_service():
    """Create embeddings service with mock backend + inference client.

    Tests that use this fixture immediately override service methods (e.g.,
    create_batch_embeddings) with AsyncMock, so a mock backend + mock inference
    client is sufficient. The vendor SDK now lives in the adapter, so there is
    no HF_API_TOKEN to set up here.
    """
    from unittest.mock import MagicMock

    from core.services.embeddings_service import EmbeddingsService
    from core.utils.result_simplified import Result

    async def _stored(*, uid: str, **_: object) -> Result[list[dict[str, object]]]:
        """The store's answer for a node it wrote: its uid, not a private note."""
        return Result.ok([{"uid": uid, "private_note": False}])

    mock_backend = MagicMock()
    mock_backend.store_embedding_metadata = AsyncMock(side_effect=_stored)
    mock_backend.get_embedding_metadata = AsyncMock()
    mock_backend.get_cached_embedding = AsyncMock()
    # Freshness pre-check reads (ADR-074 §8): no stored rows = nothing fresh,
    # so the worker embeds the full batch — the pre-#493 behavior these tests
    # were written against.
    mock_backend.get_embedding_freshness = AsyncMock(return_value=Result.ok([]))
    mock_backend.touch_embedding_updated_at = AsyncMock(return_value=Result.ok([{"touched": 0}]))
    mock_client = MagicMock()
    mock_client.model = "BAAI/bge-m3"
    mock_client.dimension = 1024
    mock_client.max_input_chars = 20000
    mock_client.embed = AsyncMock()
    return EmbeddingsService(mock_backend, embedding_client=mock_client)


@pytest.fixture
def event_bus():
    """Create a simple event bus for testing."""
    from adapters.infrastructure.event_bus import InMemoryEventBus

    return InMemoryEventBus()


@pytest.fixture
def user_uid():
    """Standard test user UID."""
    return seed_user_uid("test_async_embeddings")


@pytest_asyncio.fixture
async def tasks_backend(production_backends):
    """The composition root's tasks backend."""
    return production_backends["tasks_backend"]


@pytest_asyncio.fixture
async def tasks_service(tasks_backend, event_bus):
    """Create tasks core service for testing."""
    from core.services.tasks.tasks_core_service import TasksCoreService

    return TasksCoreService(backend=tasks_backend, event_bus=event_bus)


@pytest_asyncio.fixture
async def goals_backend(production_backends):
    """The composition root's goals backend."""
    return production_backends["goals_backend"]


@pytest_asyncio.fixture
async def goals_service(goals_backend, event_bus):
    """Create goals core service for testing."""

    from core.services.goals.goals_core_service import GoalsCoreService

    return GoalsCoreService(
        backend=goals_backend,
        event_bus=event_bus,
    )


@pytest_asyncio.fixture
async def habits_backend(production_backends):
    """The composition root's habits backend."""
    return production_backends["habits_backend"]


@pytest_asyncio.fixture
async def habits_service(habits_backend, event_bus):
    """Create habits core service for testing."""
    from core.services.habits.habits_core_service import HabitsCoreService

    return HabitsCoreService(backend=habits_backend, event_bus=event_bus)


@pytest_asyncio.fixture
async def events_backend(production_backends):
    """The composition root's events backend."""
    return production_backends["events_backend"]


@pytest_asyncio.fixture
async def events_service(events_backend, event_bus):
    """Create events core service for testing."""
    from core.services.events.events_core_service import EventsCoreService

    return EventsCoreService(backend=events_backend, event_bus=event_bus)


@pytest_asyncio.fixture
async def choices_backend(production_backends):
    """The composition root's choices backend."""
    return production_backends["choices_backend"]


@pytest_asyncio.fixture
async def choices_service(choices_backend, event_bus):
    """Create choices core service for testing."""
    from core.services.choices.choices_core_service import ChoicesCoreService

    return ChoicesCoreService(backend=choices_backend, event_bus=event_bus)


@pytest_asyncio.fixture
async def principles_backend(production_backends):
    """The composition root's principles backend."""
    return production_backends["principles_backend"]


@pytest_asyncio.fixture
async def principles_service(principles_backend, event_bus):
    """Create principles core service for testing."""
    from core.services.principles.principles_core_service import PrinciplesCoreService

    return PrinciplesCoreService(backend=principles_backend, event_bus=event_bus)
