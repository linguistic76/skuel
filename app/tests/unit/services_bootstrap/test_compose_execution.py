"""Execution test for compose_services() — the composition root actually runs.

Testing-gap roadmap item 3: compose.py (~2k lines) wires the whole app,
including _event_wiring.py's 45+ event subscriptions, but until this test it
was only ever *read as text* by a test (test_user_context_builder_wiring.py),
and the integration conftest builds services manually from adapters —
bypassing compose entirely. A compose-time TypeError (constructor signature
drift) or a dropped event subscription shipped green and only failed at
server boot.

This test CALLS compose_services() for real, in both intelligence tiers.
Every service constructor, every post-construction wire, and the full
_wire_event_subscribers() pass run against a real InMemoryEventBus. Only the
startup tasks that genuinely talk to Neo4j are patched (see
_patch_db_startup_seams) — the driver double raises on any other query
attempt, so new hidden I/O in the composition path fails loudly here.

compose_services re-raises TypeError/AttributeError/ImportError/NameError by
design ("programming errors must propagate"), so a wiring bug surfaces as the
original traceback, not a Result failure.
"""

import dataclasses
import functools
from types import SimpleNamespace
from typing import NoReturn

import pytest

from adapters.infrastructure.event_bus import InMemoryEventBus
from adapters.persistence.neo4j.neo4j_schema_manager import Neo4jSchemaManager
from adapters.persistence.neo4j.session_backend import SessionBackend
from adapters.persistence.neo4j_adapter import Neo4jAdapter
from core.config.unified_config import UnifiedConfig
from core.services.ingestion.unified_ingestion_service import UnifiedIngestionService
from core.utils.result_simplified import Result
from services_bootstrap._container import Services
from services_bootstrap.compose import compose_services

# ---------------------------------------------------------------------------
# Golden subscription contract
# ---------------------------------------------------------------------------
# EXACT per-event handler counts after compose_services(), per tier. Counts
# are hand-derived from _event_wiring.py (+ the FULL-tier ZPD snapshot
# subscriptions in _intelligence_hub.py) and empirically cross-checked against
# a real compose run. Exact equality is deliberate: several events carry
# multiple handlers (TaskCompleted has 4 — context invalidation, PS
# auto-complete, dependent scheduling, task intelligence), and
# a zero-handler check would miss dropping one of them. Adding a subscription
# is a wiring-contract change — update the table here alongside it.


def _expected_handler_counts(full_tier: bool) -> dict[type, int]:
    """Import-fresh golden counts (function keeps import errors inside the test run)."""
    from core.events import (
        CalendarEventCompleted,
        CalendarEventCreated,
        CalendarEventDeleted,
        CalendarEventRescheduled,
        CalendarEventUpdated,
        ChoiceCreated,
        ChoiceDeleted,
        ChoiceMade,
        ChoiceOutcomeRecorded,
        ChoiceUpdated,
        EmbeddingStored,
        EntityLinksChanged,
        GoalAbandoned,
        GoalAchieved,
        GoalContributionsChanged,
        GoalCreated,
        GoalHabitsChanged,
        GoalMilestoneReached,
        GoalProgressUpdated,
        GoalReopened,
        GoalUpdated,
        HabitCompleted,
        HabitCompletionBulk,
        HabitCreated,
        HabitMissed,
        HabitStreakBroken,
        HabitStreakMilestone,
        HabitUpdated,
        KnowledgeCreated,
        KnowledgeMastered,
        KnowledgeStudyingStarted,
        LearningPathCompleted,
        LearningPathProgressUpdated,
        LearningPathStarted,
        PathStepCompleted,
        PrincipleAlignmentAssessed,
        PrincipleCreated,
        PrincipleDeleted,
        PrincipleStrengthChanged,
        PrincipleUpdated,
        TaskCompleted,
        TaskCreated,
        TaskDeleted,
        TaskPriorityChanged,
        TaskReopened,
        TasksBulkCompleted,
        TaskUpdated,
    )
    from core.events.curriculum_events import PathStepEnrolled
    from core.events.knowledge_substance_events import (
        KnowledgeAppliedInTask,
        KnowledgeBuiltIntoHabit,
        KnowledgeBulkAppliedInTask,
        KnowledgeBulkBuiltIntoHabit,
        KnowledgeBulkInformedChoice,
        KnowledgeInformedChoice,
        KnowledgePracticedInEvent,
        KnowledgeReflectedInEntry,
    )
    from core.events.learning_loop_events import (
        ActivityReportWritten,
        EntryReportGenerated,
        ReportSubmitted,
        RevisedExerciseCreated,
        UserEntryApproved,
        UserEntryRevisionRequested,
    )
    from core.events.principle_events import (
        PrincipleConflictRevealed,
        PrincipleReflectionRecorded,
    )
    from core.events.search_events import SearchExecuted
    from core.events.user_entry_events import (
        EntryShared,
        UserEntryCreated,
        UserEntryProcessingCompleted,
        UserEntryProcessingFailed,
        UserEntryProcessingStarted,
    )

    counts: dict[type, int] = {
        # Tasks
        TaskCreated: 1,
        TaskCompleted: 4,  # invalidate + PS auto-complete + dependents + intelligence
        TaskReopened: 1,  # invalidate — the vault door's reopen publishes no TaskUpdated
        TaskUpdated: 1,
        TaskDeleted: 1,
        TaskPriorityChanged: 2,
        TasksBulkCompleted: 1,
        # Goals
        GoalContributionsChanged: 1,  # goal progress — the contribution tally's one trigger
        GoalHabitsChanged: 1,  # goal progress — a habit-based goal's membership trigger
        GoalCreated: 1,
        GoalUpdated: 1,
        GoalAchieved: 4,  # invalidate + event handler + PS auto-complete + staged milestone report
        GoalReopened: 2,  # invalidate (the vault door publishes no GoalUpdated) + progress
        GoalAbandoned: 2,
        GoalMilestoneReached: 1,
        GoalProgressUpdated: 2,
        # Habits
        HabitCreated: 1,
        HabitUpdated: 1,
        HabitCompleted: 3,  # invalidate + goal progress + intelligence
        HabitCompletionBulk: 1,
        HabitMissed: 2,
        HabitStreakBroken: 2,
        HabitStreakMilestone: 3,  # invalidate + badge awarding + staged milestone report
        # Principles
        PrincipleCreated: 1,
        PrincipleUpdated: 1,
        PrincipleDeleted: 1,
        PrincipleStrengthChanged: 2,
        PrincipleAlignmentAssessed: 1,
        PrincipleReflectionRecorded: 1,
        PrincipleConflictRevealed: 1,
        # Choices
        ChoiceCreated: 1,
        ChoiceUpdated: 1,
        ChoiceDeleted: 1,
        ChoiceMade: 3,  # invalidate + PS auto-complete + decision-pattern intelligence
        ChoiceOutcomeRecorded: 2,
        # Calendar events
        CalendarEventCreated: 2,
        CalendarEventUpdated: 1,
        CalendarEventCompleted: 4,  # invalidate + auto-complete + practice + intelligence
        CalendarEventDeleted: 1,
        CalendarEventRescheduled: 2,
        # UserEntry lifecycle + learning loop
        UserEntryCreated: 3,  # exercise linker + learning-loop iteration tracking + the teacher's bell (Submit & Share arc R10)
        UserEntryProcessingStarted: 1,
        # Link doors — immediate context invalidation (UnifiedRelationshipService)
        EntityLinksChanged: 1,
        UserEntryProcessingCompleted: 1,
        UserEntryProcessingFailed: 2,  # invalidate + interaction FAILED transition
        UserEntryApproved: 3,  # student notification + learning-loop tracking + interaction COMPLETED
        UserEntryRevisionRequested: 2,  # student notification + interaction REPORT_GENERATED
        ReportSubmitted: 3,  # student notification + learning-loop tracking + interaction COMPLETED
        RevisedExerciseCreated: 1,
        EntryReportGenerated: 1,  # interaction REPORT_GENERATED (AI report path, ADR-051)
        ActivityReportWritten: 1,  # the subject's bell (Submit & Share arc R10)
        EntryShared: 1,  # the recipient's bell — a new person share (Submit & Share arc R10)
        # Curriculum / learning
        KnowledgeCreated: 1,
        KnowledgeMastered: 5,  # invalidate + LP/PS-mastery/PS-progress chains + recs
        KnowledgeStudyingStarted: 1,  # invalidate context on IN_PROGRESS transition
        LearningPathStarted: 2,  # invalidate + LP progress init on enrollment
        LearningPathCompleted: 3,  # invalidate + recommendations + staged milestone report
        LearningPathProgressUpdated: 1,
        PathStepCompleted: 2,  # invalidate + PS→LP progress chain
        PathStepEnrolled: 2,  # invalidate + default-group enrolment
        # Knowledge substance tracking
        KnowledgeAppliedInTask: 1,
        KnowledgePracticedInEvent: 1,
        KnowledgeBuiltIntoHabit: 1,
        KnowledgeInformedChoice: 1,
        KnowledgeReflectedInEntry: 1,
        KnowledgeBulkAppliedInTask: 1,
        KnowledgeBulkBuiltIntoHabit: 1,
        KnowledgeBulkInformedChoice: 1,
        # Task→Ku grounding on each stored task vector (TaskGroundingService)
        EmbeddingStored: 1,
        # Discovery analytics
        SearchExecuted: 1,
    }

    if full_tier:
        # ZPDSnapshotHandler subscriptions (_intelligence_hub.py, FULL tier only)
        for zpd_event in (
            UserEntryApproved,
            ReportSubmitted,
            KnowledgeMastered,
            PathStepCompleted,
            LearningPathProgressUpdated,
        ):
            counts[zpd_event] += 1

    return counts


# ---------------------------------------------------------------------------
# Container completeness contract
# ---------------------------------------------------------------------------
# Services fields that legitimately compose to None. Everything else must be
# non-None after compose_services() — a field that silently composes to None
# is exactly the "ships green, 500s at runtime" gap this test closes.

NONE_OK_BOTH_TIERS = frozenset(
    {
        # This test passes prometheus_metrics=None (optional instrumentation).
        "prometheus_metrics",
    }
)

NONE_OK_CORE_TIER = NONE_OK_BOTH_TIERS | frozenset(
    {
        # Digital-layer services — legitimately absent at INTELLIGENCE_TIER=core
        # (ADR-043 graceful degradation).
        "embeddings_service",
        "vector_search_service",
        "embedding_worker",
        "askesis",
        "journal",
        "transcription",
        "batch_transcription",
        "zpd_service",
    }
)

NONE_OK_FULL_NO_TRANSCRIPTION = NONE_OK_BOTH_TIERS | frozenset(
    {
        # Transcription opt-out (TRANSCRIPTION_ENABLED=false) at FULL tier —
        # only the Deepgram-backed pair is absent; the rest of the Digital
        # layer must still compose.
        "transcription",
        "batch_transcription",
    }
)


# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------


class _NoDatabaseDriver:
    """Stands in for neo4j.AsyncDriver during composition.

    Composition must only *construct* services (constructors store the driver;
    they never query). Any real query attempt during compose is a bug — this
    double turns it into an immediate, attributable failure instead of a hang
    against a nonexistent database.
    """

    def session(self, **_session_config: object) -> NoReturn:
        raise AssertionError(
            "compose_services opened a Neo4j session during composition — "
            "startup DB work must go through a seam patched in "
            "_patch_db_startup_seams (see this test module)."
        )

    async def execute_query(self, *_args: object, **_kwargs: object) -> NoReturn:
        raise AssertionError(
            "compose_services executed a Neo4j query during composition — "
            "startup DB work must go through a seam patched in "
            "_patch_db_startup_seams (see this test module)."
        )

    async def close(self) -> None:
        return None


class _FakeNeo4jAdapter(Neo4jAdapter):
    """A Neo4jAdapter that never connects: ``get_driver()`` answers the double it holds."""

    def __init__(self, driver: _NoDatabaseDriver) -> None:
        super().__init__()
        self.driver = driver

    async def connect(self) -> NoReturn:
        raise AssertionError(
            "compose_services connected the Neo4j adapter during composition — "
            "startup DB work must go through a seam patched in "
            "_patch_db_startup_seams (see this test module)."
        )


class _FakeConnection:
    """Stands in for the get_connection() singleton (content/chunk adapters store it)."""

    def __init__(self, driver: _NoDatabaseDriver) -> None:
        self.driver = driver


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


COMPOSE_DEFAULT_OWNER = "user_c0b05e0000000001"


@pytest.fixture
def compose_config(tmp_path, hermetic_credentials) -> UnifiedConfig:
    """Real UnifiedConfig with vault roots redirected into tmp_path.

    VaultConfig's root defaults are captured from the environment at import time,
    so the instance attributes are overridden directly — the test must never read
    or scan the developer's real vaults. The owners are set here too, so the
    composed app names the same ones on every machine.

    Depends on hermetic_credentials because UnifiedConfig() itself reads a
    credential (DatabaseConfig's NEO4J_PASSWORD default factory) — the
    credential store must already be neutralized when that happens, or its
    singleton would be created against the developer's real backend.
    """
    config = UnifiedConfig()

    personal = tmp_path / "personal_vault"
    content = tmp_path / "content_vault"
    user_vaults = tmp_path / "user_vaults"
    for root in (personal, content, user_vaults):
        root.mkdir()

    config.vault.vault_root = str(personal)
    config.vault.ingestion_root = str(content)
    config.vault.user_vaults_root = str(user_vaults)
    config.vault.vault_transport = "filesystem"
    # The owners a run names (ADR-091 S9): boot supplies no account in their place.
    config.vault.default_user_uid = COMPOSE_DEFAULT_OWNER
    config.vault.personal_vault_owner_uid = COMPOSE_DEFAULT_OWNER
    config.vault.content_owner_uid = COMPOSE_DEFAULT_OWNER

    # No background schema poll in a unit test.
    config.database.schema_monitoring_enabled = False

    return config


@pytest.fixture
def startup_calls(monkeypatch, tmp_path) -> dict[str, int]:
    """Patch the ONLY compose-time awaits that touch Neo4j; record each call.

    These are startup *tasks* (index DDL, cleanup sweeps, system-user upsert),
    not wiring — the wiring itself runs unpatched. The returned dict lets
    tests assert the tasks were actually invoked, so compose can't silently
    drop one either.
    """
    calls: dict[str, int] = {}

    def _record(name: str) -> None:
        calls[name] = calls.get(name, 0) + 1

    def _make_sync_stub(name: str):
        async def _fake_sync(
            self: Neo4jSchemaManager, *args: object, **kwargs: object
        ) -> Result[dict[str, list[str]]]:
            _record(name)
            return Result.ok({"created": [], "failed": []})

        return _fake_sync

    for sync_method in (
        "sync_auth_indexes",
        "sync_vector_indexes",
        "sync_domain_indexes",
        "sync_fulltext_indexes",
        "sync_conversation_indexes",
    ):
        monkeypatch.setattr(Neo4jSchemaManager, sync_method, _make_sync_stub(sync_method))

    async def _fake_drop_stale(self: Neo4jSchemaManager) -> Result[dict[str, list[str]]]:
        _record("drop_stale_indexes")
        return Result.ok({"dropped": [], "failed": []})

    monkeypatch.setattr(Neo4jSchemaManager, "drop_stale_indexes", _fake_drop_stale)

    def _make_cleanup_stub(name: str):
        async def _fake_cleanup(self: SessionBackend) -> Result[int]:
            _record(name)
            return Result.ok(0)

        return _fake_cleanup

    monkeypatch.setattr(
        SessionBackend, "cleanup_expired_sessions", _make_cleanup_stub("cleanup_expired_sessions")
    )
    monkeypatch.setattr(
        SessionBackend, "cleanup_expired_tokens", _make_cleanup_stub("cleanup_expired_tokens")
    )

    # get_connection() lazily creates a REAL env-configured driver singleton;
    # keep the unit test hermetic (content/reference-chunk adapters only store it).
    fake_connection = _FakeConnection(_NoDatabaseDriver())

    async def _fake_get_connection() -> _FakeConnection:
        return fake_connection

    monkeypatch.setattr(
        "adapters.persistence.neo4j.neo4j_connection.get_connection", _fake_get_connection
    )

    return calls


@pytest.fixture
def hermetic_credentials(monkeypatch) -> None:
    """Force get_credential() onto the read-only env backend.

    `SKUEL_CREDENTIAL_BACKEND=env` resolves every credential from the process
    environment and cannot write — so this test's fake API keys reach neither
    the developer's real keychain nor anything else that outlives the test.
    The developer's `.env` selects `keyring`, and without this the keychain
    would answer first and the auto-migration would write into it.
    """
    monkeypatch.setenv("SKUEL_CREDENTIAL_BACKEND", "env")
    monkeypatch.delenv("EMAIL_ENABLED", raising=False)
    # tests/conftest.py runs load_dotenv() — a TRANSCRIPTION_ENABLED line in the
    # developer's .env would otherwise leak into the tier tests (locally, not CI).
    monkeypatch.delenv("TRANSCRIPTION_ENABLED", raising=False)


EXPECTED_STARTUP_CALLS_CORE = {
    "sync_auth_indexes",
    # sync_vector_indexes is FULL-tier only (no embeddings in CORE — ADR-043)
    "sync_domain_indexes",
    "sync_fulltext_indexes",
    "sync_conversation_indexes",
    "drop_stale_indexes",
    "cleanup_expired_sessions",
    "cleanup_expired_tokens",
}
EXPECTED_STARTUP_CALLS_FULL = EXPECTED_STARTUP_CALLS_CORE | {"sync_vector_indexes"}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


async def _compose(config: UnifiedConfig) -> tuple[Services, InMemoryEventBus]:
    event_bus = InMemoryEventBus()
    adapter = _FakeNeo4jAdapter(_NoDatabaseDriver())

    result = await compose_services(
        neo4j_adapter=adapter,
        event_bus=event_bus,
        config=config,
        prometheus_metrics=None,
        metrics_cache=None,
    )

    assert result.is_ok, f"compose_services failed: {result.error}"
    return result.value, event_bus


def _assert_container_complete(services: Services, none_ok: frozenset[str]) -> None:
    composed_none = [
        f.name
        for f in dataclasses.fields(Services)
        if f.name not in none_ok and getattr(services, f.name) is None
    ]
    assert not composed_none, (
        f"Services fields composed to None: {composed_none}. Either compose.py "
        f"stopped wiring them or they are newly tier-gated — if the latter, add "
        f"them to the NONE_OK sets in this test with the gating rationale."
    )


def _assert_subscriptions_wired(event_bus: InMemoryEventBus, *, full_tier: bool) -> None:
    expected_counts = _expected_handler_counts(full_tier)

    # The golden table is the EXACT subscription surface: an event type
    # subscribed during compose but absent from the table means a new
    # subscription bypassed the contract — add it to the table deliberately.
    unexpected = event_bus.get_all_event_types() - set(expected_counts)
    assert not unexpected, (
        f"Event types subscribed during compose but missing from the golden "
        f"table: {sorted(t.__name__ for t in unexpected)}. Add them to "
        f"_expected_handler_counts with their handler counts."
    )

    mismatched = {
        event_type.__name__: {
            "expected": expected,
            "actual": event_bus.get_handler_count(event_type),
        }
        for event_type, expected in expected_counts.items()
        if event_bus.get_handler_count(event_type) != expected
    }
    assert not mismatched, (
        f"Per-event handler counts diverged from the wiring contract: {mismatched}. "
        f"actual < expected — a subscription was dropped from "
        f"services_bootstrap/_event_wiring.py (or the intelligence hub) and that "
        f"composed behavior is dead. actual > expected — a subscription was added; "
        f"update _expected_handler_counts alongside the wiring change."
    )


def _handler_owner(handler: object) -> object:
    """The object a subscribed handler is bound to, through any ``functools.partial``."""
    while isinstance(handler, functools.partial):
        handler = handler.func
    return getattr(handler, "__self__", None)


def _assert_analytics_hears_no_event(services: Services, event_bus: InMemoryEventBus) -> None:
    """Analytics aggregate, they don't create: no event reaches the cross-domain analytics.

    Its figures are read from the graph when asked for, so it has nothing to hear —
    a handler bound to it is a writer of per-user analytics state, which is the shape
    this service exists without.
    """
    analytics = services.cross_domain_analytics
    assert analytics is not None
    subscribed = [
        (event_type.__name__, handler)
        for event_type in event_bus.get_all_event_types()
        for handler in (
            *event_bus._handlers.get(event_type, []),
            *event_bus._async_handlers.get(event_type, []),
        )
        if _handler_owner(handler) is analytics
    ]
    assert not subscribed, f"CrossDomainAnalyticsService is subscribed to: {subscribed}"


def _assert_ingestion_bus_wiring(
    services: Services, event_bus: InMemoryEventBus, *, embeddings_enabled: bool
) -> None:
    """The ingestion service holds the REAL bus in both tiers (Codex #1290).

    Ingestion publishes two unrelated kinds of event and only one is AI-shaped.
    The ADR-074 embedding requests are FULL-only — their worker isn't running at
    CORE — but the ADR-087 completion cascade a vault file's status change earns
    is Analog, and its subscribers (goal progress, PS engagement auto-complete,
    context invalidation) are wired unconditionally, as ``_assert_subscriptions_wired``
    proves. Withholding the bus from ingestion at CORE would make the vault door
    the single write path that does not cascade at $0 — while the app's own
    update chokepoints, which hold the real bus in both tiers, still would.
    """
    # The container types this as the route-facing ISP protocol, which names
    # neither field; narrowing to the concrete service is what lets the wiring
    # be inspected at all.
    ingestion = services.unified_ingestion
    assert isinstance(ingestion, UnifiedIngestionService)
    assert ingestion.event_bus is event_bus, (
        "ingestion must hold the real bus in BOTH tiers — the tier gate is "
        "embeddings_enabled, not the presence of a bus"
    )
    assert ingestion.embeddings_enabled is embeddings_enabled


class TestComposeServicesExecution:
    """compose_services() must wire the full container in both tiers."""

    async def test_core_tier_composes_and_wires_events(
        self, monkeypatch, compose_config, startup_calls, hermetic_credentials
    ) -> None:
        monkeypatch.setenv("INTELLIGENCE_TIER", "core")
        # CORE must not require any AI credential — prove it by removing them.
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

        services, event_bus = await _compose(compose_config)

        assert services.intelligence_tier is not None
        assert not services.intelligence_tier.ai_enabled
        _assert_container_complete(services, NONE_OK_CORE_TIER)
        _assert_subscriptions_wired(event_bus, full_tier=False)
        _assert_analytics_hears_no_event(services, event_bus)
        assert set(startup_calls) == EXPECTED_STARTUP_CALLS_CORE
        _assert_ingestion_bus_wiring(services, event_bus, embeddings_enabled=False)

    async def test_full_tier_composes_and_wires_events(
        self, monkeypatch, compose_config, startup_calls, hermetic_credentials
    ) -> None:
        monkeypatch.setenv("INTELLIGENCE_TIER", "full")
        # Fake keys: FULL-tier compose constructs SDK clients but never calls
        # the vendor APIs (hermetic_credentials guarantees these fake values
        # cannot leak into a real credential store).
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-compose-execution-not-a-real-key")
        monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-test-compose-execution-not-a-real-key")
        # Anthropic is optional even in FULL — exercise the skip branch.
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        services, event_bus = await _compose(compose_config)

        assert services.intelligence_tier is not None
        assert services.intelligence_tier.ai_enabled
        _assert_container_complete(services, NONE_OK_BOTH_TIERS)
        _assert_subscriptions_wired(event_bus, full_tier=True)
        _assert_analytics_hears_no_event(services, event_bus)
        assert set(startup_calls) == EXPECTED_STARTUP_CALLS_FULL
        _assert_ingestion_bus_wiring(services, event_bus, embeddings_enabled=True)

    async def test_full_tier_without_transcription_composes(
        self, monkeypatch, compose_config, startup_calls, hermetic_credentials
    ) -> None:
        monkeypatch.setenv("INTELLIGENCE_TIER", "full")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-compose-execution-not-a-real-key")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        # The flag must make the Deepgram credential irrelevant — prove it by
        # removing the key entirely, not just leaving it unread.
        monkeypatch.setenv("TRANSCRIPTION_ENABLED", "false")
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

        services, event_bus = await _compose(compose_config)

        assert services.intelligence_tier is not None
        assert services.intelligence_tier.ai_enabled
        assert services.embeddings_service is not None
        assert services.embedding_worker is not None
        assert services.transcription is None
        assert services.batch_transcription is None
        _assert_container_complete(services, NONE_OK_FULL_NO_TRANSCRIPTION)
        _assert_subscriptions_wired(event_bus, full_tier=True)
        _assert_analytics_hears_no_event(services, event_bus)
        assert set(startup_calls) == EXPECTED_STARTUP_CALLS_FULL


class _SessionRecordingDriver(_NoDatabaseDriver):
    """Refuses a session during composition; once ``opened`` is a list, keeps each one's settings."""

    def __init__(self) -> None:
        self.opened: list[dict[str, object]] | None = None

    def session(self, **session_config: object) -> object:  # type: ignore[override]
        if self.opened is None:
            return super().session(**session_config)
        self.opened.append(session_config)
        return object()


class TestWrappedDriverNamesTheDatabase:
    """The driver every service holds opens its sessions on the database connect read."""

    @pytest.fixture(autouse=True)
    def _core_tier(self, monkeypatch, startup_calls, hermetic_credentials) -> None:
        monkeypatch.setenv("INTELLIGENCE_TIER", "core")

    async def _sessions_opened_with(
        self, config: UnifiedConfig, connection: object | None
    ) -> list[dict[str, object]]:
        raw = _SessionRecordingDriver()
        adapter = _FakeNeo4jAdapter(raw)
        adapter.connection = connection
        result = await compose_services(
            neo4j_adapter=adapter, event_bus=InMemoryEventBus(), config=config
        )
        assert result.is_ok, f"compose_services failed: {result.error}"
        assert result.value.neo4j_driver is not None
        raw.opened = []
        result.value.neo4j_driver.session()
        return raw.opened

    async def test_the_name_the_connection_read_reaches_every_session(self, compose_config) -> None:
        opened = await self._sessions_opened_with(
            compose_config, SimpleNamespace(database="the_server_named_this")
        )

        assert opened == [{"database": "the_server_named_this"}]

    async def test_a_connection_that_read_no_name_adds_nothing(self, compose_config) -> None:
        opened = await self._sessions_opened_with(compose_config, SimpleNamespace(database=None))

        assert opened == [{}]

    async def test_an_adapter_with_no_connection_adds_nothing(self, compose_config) -> None:
        opened = await self._sessions_opened_with(compose_config, None)

        assert opened == [{}]


async def _compose_result(config: UnifiedConfig) -> Result[Services]:
    return await compose_services(
        neo4j_adapter=_FakeNeo4jAdapter(_NoDatabaseDriver()),
        event_bus=InMemoryEventBus(),
        config=config,
        prometheus_metrics=None,
        metrics_cache=None,
    )


class TestBootNamesItsOwners:
    """Boot refuses an owner the configuration does not name (ADR-091 S9).

    No account stands in for a missing ``SKUEL_DEFAULT_USER_UID``, personal-vault or
    content-vault owner: an unset one, or one that is not a user uid, is a
    configuration error at boot.
    """

    @pytest.fixture(autouse=True)
    def _core_tier(self, monkeypatch) -> None:
        monkeypatch.setenv("INTELLIGENCE_TIER", "core")

    async def test_named_owners_compose_and_ingestion_takes_the_default(
        self, compose_config, startup_calls
    ) -> None:
        services, _ = await _compose(compose_config)

        ingestion = services.unified_ingestion
        assert isinstance(ingestion, UnifiedIngestionService)
        assert ingestion.default_user_uid == COMPOSE_DEFAULT_OWNER

    @pytest.mark.parametrize("unset", ["", "   "])
    async def test_an_unset_default_owner_fails_boot(
        self, compose_config, startup_calls, unset: str
    ) -> None:
        compose_config.vault.default_user_uid = unset

        result = await _compose_result(compose_config)

        assert result.is_error
        assert "SKUEL_DEFAULT_USER_UID" in result.expect_error().message

    async def test_an_unset_personal_vault_owner_fails_boot(
        self, compose_config, startup_calls
    ) -> None:
        compose_config.vault.personal_vault_owner_uid = ""

        result = await _compose_result(compose_config)

        assert result.is_error
        assert "SKUEL_PERSONAL_VAULT_OWNER" in result.expect_error().message

    async def test_an_unset_content_vault_owner_fails_boot(
        self, compose_config, startup_calls
    ) -> None:
        compose_config.vault.content_owner_uid = ""

        result = await _compose_result(compose_config)

        assert result.is_error
        assert "SKUEL_CONTENT_VAULT_OWNER" in result.expect_error().message

    @pytest.mark.parametrize("owner", ["system", "user_linguistic76", "user_c0b05e00"])
    async def test_an_owner_that_is_not_a_user_uid_fails_boot(
        self, compose_config, startup_calls, owner: str
    ) -> None:
        """A username-shaped uid (``user_{username}``) is not a user uid."""
        compose_config.vault.default_user_uid = owner

        result = await _compose_result(compose_config)

        assert result.is_error
        assert "SKUEL_DEFAULT_USER_UID" in result.expect_error().message


class TestTaskCompletionReadsNoTaskPatterns:
    """A task completion, wired as the app composes it, reads no task history.

    Curriculum is authored in the content vault (ADR-091 S8), so nothing on the
    completion path mines the user's tasks for knowledge. The test composes the
    real app, counts every ``get_user_tasks`` read on the tasks facade, and runs
    the composed completion handler with its two graph-writing steps stubbed.
    """

    async def test_a_completion_reads_no_tasks(
        self, monkeypatch, compose_config, startup_calls, hermetic_credentials
    ) -> None:
        from unittest.mock import AsyncMock

        from core.events.task_events import TaskCompleted
        from core.models.type_hints import UserUID

        monkeypatch.setenv("INTELLIGENCE_TIER", "core")
        services, _ = await _compose(compose_config)
        assert services.tasks is not None

        task_reads = AsyncMock(return_value=Result.ok([]))
        monkeypatch.setattr(services.tasks, "get_user_tasks", task_reads)
        handler = services.tasks.event_handler
        calibrate = AsyncMock()
        monkeypatch.setattr(handler, "_calibrate_duration", calibrate)
        monkeypatch.setattr(handler, "_check_principle_alignment", AsyncMock())

        await handler.handle_task_completed(
            TaskCompleted(task_uid="task_done", user_uid=UserUID("user_learner"))
        )

        # The handler ran (control), and nothing on its path read the tasks.
        calibrate.assert_awaited_once()
        task_reads.assert_not_awaited()
