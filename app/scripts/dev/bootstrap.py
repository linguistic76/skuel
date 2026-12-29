"""
SKUEL Composition Root
======================

Clean bootstrap following the composition root pattern.
main.py should only do three things:
1. Load config
2. Build services (once)
3. Wire routes/handlers via parameters (no globals)

This eliminates:
- Service registry globals
- Route imports of service locators
- Hidden dependencies in request handlers
"""

__version__ = "1.0"


import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fasthtml.common import StaticFiles, fast_app
from starlette.middleware import Middleware

from adapters.inbound.auth.context_middleware import AuthContextMiddleware
from adapters.inbound.boundary import (
    install_malformed_body_guard,
)
from adapters.inbound.csrf import CSRFMiddleware
from adapters.inbound.fasthtml_types import FastHTMLApp, RouteDecorator
from adapters.inbound.middleware import (
    RequestIDMiddleware,
    RequestTimingMiddleware,
    StaticCacheHeadersMiddleware,
)
from adapters.inbound.status_pages import install_status_pages
from adapters.persistence.neo4j.query.cypher import CURRICULUM_COMPOSITION_EDGES
from adapters.persistence.neo4j.stored_value_census_backend import StoredValueCensusBackend
from adapters.persistence.neo4j.uid_census_backend import UidCensusBackend
from core.config import Environment, UnifiedConfig
from core.events.embedding_publisher import EMBEDDING_EVENT_TYPES
from core.ports.infrastructure_protocols import DrainableEventBusOperations, EventBusOperations
from core.ports.service_protocols import GraphAuthOperations
from core.utils.logging import get_logger
from core.utils.zone_context import default_zone
from services_bootstrap import Services, compose_services, initialize_system_service
from ui.theme import chartjs_headers, skuel_headers

if TYPE_CHECKING:
    from adapters.persistence.neo4j_adapter import Neo4jAdapter
    from core.infrastructure.monitoring import PrometheusMetrics

logger = get_logger("skuel.bootstrap")

# Module-level handle for the graph-health poller so the task isn't
# garbage-collected mid-flight (RUF006); lives until process exit.
_graph_health_task: asyncio.Task[None] | None = None


@dataclass(frozen=True)
class AppContainer:
    """
    Simple app container - the result of composition.
    Contains everything needed to run SKUEL with explicit dependencies.
    """

    app: FastHTMLApp
    rt: RouteDecorator
    services: Services  # Business services (includes SearchRouter)
    config: UnifiedConfig  # Application configuration
    prometheus_metrics: Any  # Prometheus metrics
    event_bus: Any  # InMemoryEventBus — held for graceful drain on shutdown


async def bootstrap_skuel() -> AppContainer:
    """
    Composition root: THE SINGLE PLACE where the entire app is wired together.

    Clean 4-step bootstrap process:
    1. Load configuration
    2. Build infrastructure (DB, event bus)
    3. Compose business services
    4. Wire routes with explicit dependencies

    Returns complete, ready-to-run application.
    """
    logger.info("🚀 Starting SKUEL bootstrap (composition root)")

    try:
        # Step 1: Load configuration
        config = _load_config()

        # Step 2: Build infrastructure
        (
            neo4j_adapter,
            event_bus,
            prometheus_metrics,
            metrics_cache,
            _query_metrics_cache,
        ) = await _build_infrastructure()

        # Step 3: Compose business services
        services = await _compose_services(
            neo4j_adapter, event_bus, config, prometheus_metrics, metrics_cache
        )
        if services.uid_census_backend is None:
            raise RuntimeError("Service composition produced no uid census backend")
        if services.stored_value_census_backend is None:
            raise RuntimeError("Service composition produced no stored-value census backend")
        _start_graph_health_poller(
            neo4j_adapter,
            prometheus_metrics,
            services.uid_census_backend,
            services.stored_value_census_backend,
        )

        # Step 4: Wire routes
        static_dir = getattr(config.application, "static_directory", None)
        if services.graph_auth is None:
            # Fail-fast: AuthContextMiddleware enforces graph sessions per
            # request — an app without graph_auth cannot revoke sessions
            raise RuntimeError("Service composition produced no graph_auth service")
        app, rt = _create_web_app(config, services.graph_auth, static_dir)

        await _wire_routes(app, rt, services, config, prometheus_metrics)

        container = AppContainer(
            app=app,
            rt=rt,
            services=services,
            config=config,
            prometheus_metrics=prometheus_metrics,
            event_bus=event_bus,
        )

        # Store container on app state for lifespan access
        app.state.container = container
        # Also store services directly for test access
        app.state.services = services

        logger.info("🎉 SKUEL bootstrap complete - composition root pattern")
        return container

    except Exception as e:
        # Don't log here - let the main handler log it once
        raise RuntimeError(f"SKUEL bootstrap failed: {e}") from e


def _load_config() -> UnifiedConfig:
    """Step 1: Load and validate application configuration"""
    from core.config import get_settings, validate_environment

    # Validate environment requirements first
    # This will raise ConfigurationError if requirements not met
    validate_environment()
    logger.info("✅ Environment validated - all requirements met")

    # Load application settings (validation refuses an unknown SKUEL_TIMEZONE)
    config = get_settings()
    logger.info(f"✅ Configuration loaded: {config.environment}")
    logger.info(f"✅ Default time zone (SKUEL_TIMEZONE): {default_zone().key}")
    return config


async def _build_infrastructure() -> tuple[Any, EventBusOperations, Any, Any, Any]:
    """Step 2: Build core infrastructure (database, event bus, metrics)"""
    from adapters.infrastructure.event_bus import InMemoryEventBus
    from adapters.persistence.neo4j_adapter import Neo4jAdapter
    from core.infrastructure.monitoring import (
        MetricsCache,
        PrometheusMetrics,
        QueryMetricsCache,
    )

    # Import MetricsEventHandler here to avoid circular dependency
    from core.infrastructure.monitoring.metrics_event_handler import MetricsEventHandler

    # Import set_query_metrics_cache to wire global instance
    from core.utils.metrics import set_query_metrics_cache

    # Create Neo4j adapter and connect
    neo4j_adapter = Neo4jAdapter()
    await neo4j_adapter.connect()
    logger.info("✅ Neo4j adapter connected")

    # Initialize Prometheus metrics
    # Prometheus is THE source of truth for production monitoring
    prometheus_metrics = PrometheusMetrics()
    logger.info("✅ Prometheus metrics initialized (source of truth)")

    # Initialize metrics cache
    # Cache provides debugging access (last 100 items) while Prometheus is primary
    metrics_cache = MetricsCache(prometheus_metrics, enabled=True)
    logger.info("✅ MetricsCache initialized (debugging access to last 100 items)")

    # Initialize query metrics cache
    # Query-level performance tracking with Prometheus as source of truth
    query_metrics_cache = QueryMetricsCache(prometheus_metrics, enabled=True)
    set_query_metrics_cache(query_metrics_cache)
    logger.info("✅ QueryMetricsCache initialized and set as global instance")

    # Initialize event bus with metrics cache
    event_bus = InMemoryEventBus(metrics_cache=metrics_cache)
    logger.info("✅ Event bus initialized with MetricsCache")

    # Initialize metrics event handler
    # Subscribes to domain events and tracks entity creation/completion
    _metrics_handler = MetricsEventHandler(event_bus, prometheus_metrics)
    logger.info("✅ MetricsEventHandler initialized and subscribed to domain events")

    return neo4j_adapter, event_bus, prometheus_metrics, metrics_cache, query_metrics_cache


def _start_graph_health_poller(
    neo4j_adapter: Neo4jAdapter,
    prometheus_metrics: PrometheusMetrics,
    uid_census: UidCensusBackend,
    stored_values: StoredValueCensusBackend,
) -> None:
    """Start the background task that refreshes the graph-health gauges every 5 minutes."""
    from core.infrastructure.monitoring import (
        STORED_VALUE_SAMPLE,
        UID_BREACH_SAMPLE,
        check_aura_cap_headroom,
        check_stored_values,
        check_uid_grammar,
        check_undeclared_keys,
    )

    async def update_graph_health_metrics() -> None:
        """
        Background task to query Neo4j for graph health statistics.

        Runs at startup, then every 5 minutes, to track:
        - Graph density (avg relationships per entity)
        - Relationship counts by layer
        - Lateral relationship breakdown
        - Blocking/dependency chains
        - Orphaned entities
        - Knowledge-subgraph structural health (ADR-080 Horizon-1): Ku count,
          orphan Kus, avg Ku degree, composition/prerequisite/ORGANIZES coverage
        - The uid census's breaches: uids outside the uid grammar, uids two
          nodes hold (logged ERROR while either holds — production's alert)
        """
        # Staleness baseline: without it the gauge exports 0 and the alert fires
        # at boot; refreshed only after an error-free pass (inside the try)
        # so a failed poll leaves it stale and GraphHealthPollerStale can fire.
        prometheus_metrics.relationships.poll_last_success.set_to_current_time()
        while True:
            try:
                # Query 1: Overall graph stats (entities, relationships, density)
                query_stats = """
                MATCH (n)
                WITH count(n) as total_nodes
                OPTIONAL MATCH ()-[r]->()
                WITH total_nodes, count(r) as total_rels
                RETURN
                    total_nodes,
                    total_rels,
                    CASE WHEN total_nodes > 0
                         THEN toFloat(total_rels) / total_nodes
                         ELSE 0.0
                    END as density
                """
                result_stats = await neo4j_adapter.driver.execute_query(query_stats)
                if result_stats.records:
                    record = result_stats.records[0]
                    prometheus_metrics.relationships.total_entities.set(record["total_nodes"])
                    prometheus_metrics.relationships.total_relationships.set(record["total_rels"])
                    prometheus_metrics.relationships.graph_density.set(record["density"])
                    # Production has no Prometheus to evaluate the cap alerts —
                    # this in-process check guards the AuraDB caps where they bind.
                    check_aura_cap_headroom(record["total_nodes"], record["total_rels"])

                # Query 2: Orphaned entities (nodes with no relationships)
                query_orphaned = """
                MATCH (n)
                WHERE NOT (n)-[]-()
                RETURN count(n) as orphaned_count
                """
                result_orphaned = await neo4j_adapter.driver.execute_query(query_orphaned)
                if result_orphaned.records:
                    orphaned_count = result_orphaned.records[0]["orphaned_count"]
                    prometheus_metrics.relationships.orphaned_entities.set(orphaned_count)

                # Query 3: Specific relationship type counts
                query_rel_types = """
                MATCH ()-[r]->()
                RETURN type(r) as rel_type, count(*) as count
                """
                result_rel_types = await neo4j_adapter.driver.execute_query(query_rel_types)

                # Track specific relationship types
                blocks_count = 0
                enables_count = 0
                contains_count = 0
                organizes_count = 0

                # Layer counts
                hierarchical_count = 0
                lateral_count = 0
                semantic_count = 0
                cross_domain_count = 0

                # Lateral category counts
                structural_count = 0  # SIBLING, COUSIN
                dependency_count = 0  # BLOCKS, ENABLES
                semantic_lateral_count = 0  # RELATED_TO, SIMILAR_TO
                associative_count = 0  # ALTERNATIVE_TO, STACKS_WITH

                for record in result_rel_types.records:
                    rel_type = record["rel_type"]
                    count = record["count"]

                    # Specific types
                    if rel_type == "BLOCKS":
                        blocks_count = count
                        dependency_count += count
                        lateral_count += count
                    elif rel_type == "ENABLES":
                        enables_count = count
                        dependency_count += count
                        lateral_count += count
                    elif rel_type == "CONTAINS":
                        contains_count = count
                        hierarchical_count += count
                    elif rel_type == "ORGANIZES":
                        organizes_count = count
                        hierarchical_count += count
                    elif rel_type in ("SIBLING", "COUSIN"):
                        structural_count += count
                        lateral_count += count
                    elif rel_type in ("RELATED_TO", "SIMILAR_TO"):
                        semantic_lateral_count += count
                        lateral_count += count
                    elif rel_type in ("ALTERNATIVE_TO", "STACKS_WITH"):
                        associative_count += count
                        lateral_count += count
                    elif rel_type == "SERVES_LIFE_PATH":
                        cross_domain_count += count
                    elif ":" in rel_type:  # Semantic relationships (namespace:type)
                        semantic_count += count

                # Update specific relationship counts
                prometheus_metrics.relationships.blocking_relationships.set(blocks_count)
                prometheus_metrics.relationships.enables_relationships.set(enables_count)
                prometheus_metrics.relationships.contains_relationships.set(contains_count)
                prometheus_metrics.relationships.organizes_relationships.set(organizes_count)

                # Update layer counts
                prometheus_metrics.relationships.relationships_by_layer.labels(
                    layer="hierarchical"
                ).set(hierarchical_count)
                prometheus_metrics.relationships.relationships_by_layer.labels(layer="lateral").set(
                    lateral_count
                )
                prometheus_metrics.relationships.relationships_by_layer.labels(
                    layer="semantic"
                ).set(semantic_count)
                prometheus_metrics.relationships.relationships_by_layer.labels(
                    layer="cross_domain"
                ).set(cross_domain_count)

                # Update lateral category counts
                prometheus_metrics.relationships.lateral_by_category.labels(
                    category="structural"
                ).set(structural_count)
                prometheus_metrics.relationships.lateral_by_category.labels(
                    category="dependency"
                ).set(dependency_count)
                prometheus_metrics.relationships.lateral_by_category.labels(
                    category="semantic"
                ).set(semantic_lateral_count)
                prometheus_metrics.relationships.lateral_by_category.labels(
                    category="associative"
                ).set(associative_count)

                # Query 4: Knowledge-subgraph structural health (ADR-080 Horizon-1).
                # Knowledge-scoped view — the raw signals the KnowledgeHealthService
                # interprets, matching KnowledgeHealthBackend. Degree/orphans exclude
                # learner-state telemetry (_TELEMETRY_EDGE_LIST) so the gauge stays
                # structural as usage grows; prerequisite/ORGANIZES counts scope BOTH
                # endpoints to knowledge nodes (DEPENDS_ON is also the Task edge;
                # ORGANIZES is used across domains).
                query_knowledge = """
                CALL () {
                    MATCH (k:Entity {entity_type: 'ku'})
                    WITH k, count{ (k)-[r]-() WHERE NOT type(r) IN
                        ['VIEWED','IN_PROGRESS','MASTERED','MARKED_AS_READ',
                         'BOOKMARKED','INTERESTED_IN','PINNED'] } AS deg
                    RETURN count(k) AS total_kus,
                           coalesce(avg(deg), 0.0) AS avg_degree,
                           count(CASE WHEN deg = 0 THEN 1 END) AS orphan_kus
                }
                CALL () {
                    MATCH (k:Entity {entity_type: 'ku'})
                    WHERE exists{ (:Entity {entity_type: 'path_step'})
                                  -[:__COMPOSITION__]->(k) }
                    RETURN count(k) AS composed_kus
                }
                CALL () {
                    RETURN count{ (a)-[:PREREQUISITE_FOR|DEPENDS_ON|REQUIRES_PREREQUISITE|REQUIRES_STEP]->(b)
                        WHERE (a.entity_type IN ['ku','path_step','learning_path','exercise'])
                          AND (b.entity_type IN ['ku','path_step','learning_path','exercise'])
                    } AS prerequisite_edges
                }
                CALL () {
                    RETURN count{ (a)-[:ORGANIZES]->(b)
                        WHERE (a.entity_type IN ['ku','path_step','learning_path','exercise'])
                          AND (b.entity_type IN ['ku','path_step','learning_path','exercise'])
                    } AS organizes_edges
                }
                RETURN total_kus, avg_degree, orphan_kus, composed_kus,
                       prerequisite_edges, organizes_edges
                """.replace("__COMPOSITION__", CURRICULUM_COMPOSITION_EDGES)
                result_knowledge = await neo4j_adapter.driver.execute_query(query_knowledge)
                if result_knowledge.records:
                    krec = result_knowledge.records[0]
                    prometheus_metrics.relationships.knowledge_kus_total.set(krec["total_kus"])
                    prometheus_metrics.relationships.knowledge_orphan_kus.set(krec["orphan_kus"])
                    prometheus_metrics.relationships.knowledge_avg_ku_degree.set(krec["avg_degree"])
                    prometheus_metrics.relationships.knowledge_composed_kus.set(
                        krec["composed_kus"]
                    )
                    prometheus_metrics.relationships.knowledge_prerequisite_edges.set(
                        krec["prerequisite_edges"]
                    )
                    prometheus_metrics.relationships.knowledge_organizes_edges.set(
                        krec["organizes_edges"]
                    )

                # Query 5: the uid census's breaches — filtered by the grammar on
                # the server, so a graph that fits sends back two zeros.
                breaches = await uid_census.read_breaches(UID_BREACH_SAMPLE)
                if breaches.is_error:
                    raise RuntimeError(f"uid census unreadable: {breaches.expect_error()}")
                prometheus_metrics.relationships.uids_outside_grammar.set(breaches.value.outside)
                prometheus_metrics.relationships.uids_shared.set(breaches.value.shared)
                check_uid_grammar(breaches.value)

                # Query 6: every stored value read as its field's type — a value a
                # read would refuse fails every read of its node — and every stored key
                # no read reads, from the same read.
                census = await stored_values.read_summary(STORED_VALUE_SAMPLE)
                if census.is_error:
                    raise RuntimeError(f"stored-value census unreadable: {census.expect_error()}")
                prometheus_metrics.relationships.stored_values_unreadable.set(
                    census.value.unreadable.count
                )
                check_stored_values(census.value.unreadable)
                prometheus_metrics.relationships.stored_keys_undeclared.set(
                    census.value.undeclared.count
                )
                check_undeclared_keys(census.value.undeclared)

                prometheus_metrics.relationships.poll_last_success.set_to_current_time()
                logger.debug("✅ Graph health metrics updated")

            except Exception as e:
                logger.error(f"Error updating graph health metrics: {e}")

            # Poll-first: the first pass runs at startup so cap gauges never read
            # 0-because-unpolled; sleeping outside the try prevents a hot loop
            # when a pass fails.
            await asyncio.sleep(300)

    # Reference kept so the poller isn't garbage-collected mid-flight (RUF006);
    # module-level lifetime is intentional — it runs until process exit.
    global _graph_health_task
    _graph_health_task = asyncio.create_task(update_graph_health_metrics())
    logger.info("✅ Graph health metrics update task started (5 min interval)")


async def _compose_services(
    neo4j_adapter: Any,
    event_bus: EventBusOperations,
    config: UnifiedConfig,
    prometheus_metrics: Any,
    metrics_cache: Any,
) -> Services:
    """
    Step 3: Compose all business services with dependency injection.

    This is the composition root boundary where Results are converted to exceptions.
    Following "Result inside, exception at boundary" pattern.

    Returns:
        Services with all business services wired
    """
    services_result = await compose_services(
        neo4j_adapter, event_bus, config, prometheus_metrics, metrics_cache
    )

    # Convert Result to exception at boundary
    if services_result.is_error:
        error = services_result.expect_error()
        logger.error(f"❌ Service composition failed: {error.message}")
        raise RuntimeError(f"Failed to compose services: {error.message}") from None

    services = services_result.value
    logger.info("✅ All services composed and ready")
    return services


async def _wire_routes(
    app: FastHTMLApp,
    rt: RouteDecorator,
    services: Services,
    config: UnifiedConfig,
    prometheus_metrics: Any,
) -> None:
    """Step 4: Wire all routes with explicit service dependencies"""
    await _wire_all_routes(app, rt, services, config, prometheus_metrics)
    logger.info("✅ Routes wired with explicit dependencies")


def _create_web_app(
    config: UnifiedConfig,
    graph_auth: GraphAuthOperations,
    static_directory: str | None = None,
) -> tuple[FastHTMLApp, RouteDecorator]:
    """
    Create FastHTML app with headers but no routes yet.

    Args:
        config: Application configuration; its environment decides whether the app
            answers an unhandled exception with a traceback
        graph_auth: GraphAuthService for per-request session enforcement
            (AuthContextMiddleware fail-fasts on None)
        static_directory: Override static files directory (defaults to ./static relative to current working directory)

    Returns:
        Tuple of (FastHTML app, router)
    """

    # Import UI foundation
    from adapters.inbound.auth import get_session_middleware_config

    # Get session configuration for FastHTML
    session_config = get_session_middleware_config()

    # Starlette's `debug` answers an unhandled exception with its traceback, the exception's
    # message and the source lines around it. It is on in the local and development
    # environments. In staging, production and test it is off: an unhandled exception is
    # answered 500 with no detail.
    #
    # FastHTML's `live` is left at its default, off, in every environment. It reloads only
    # the documents FastHTML builds, and SKUEL's pages build their own (`BasePage`,
    # `AuthPage`); the server does not restart on a code change (`main.py`).
    developing = config.environment in (Environment.LOCAL, Environment.DEVELOPMENT)

    app, rt = fast_app(
        debug=developing,
        pico=False,  # Disable pico CSS
        # FastHTML wraps a fragment answered to a request without HX-Request in a document
        # of its own. That document's default headers, ahead of the ones below, load an
        # HTMX script from a CDN: HTMX 4 by FastHTML's default, HTMX 2 with htmx4=False.
        # SKUEL's pages load the vendored HTMX whose version ui/theme.py names, and a
        # FastHTML default does not decide which HTMX major a SKUEL document loads. So
        # SKUEL opts out of the HTMX 4 default here, and FastHTML's header stays on HTMX 2.
        # This call builds the app SKUEL serves, so this is the one place the choice is
        # made (ADR-067 § 1).
        htmx4=False,
        hdrs=(
            # SKUEL headers (output.css + HTMX + Alpine + main.css + skuel.js)
            *skuel_headers(),
            # Chart.js for data visualization
            *chartjs_headers(),
        ),
        lifespan=skuel_lifespan,
        # FastHTML built-in session support
        secret_key=session_config["secret_key"],
        session_cookie=session_config["session_cookie"],
        max_age=session_config["max_age"],
        sess_https_only=session_config["https_only"],
        same_site=session_config["same_site"],
    )

    logger.info("✅ Session support configured (FastHTML built-in)")

    # FastHTML refuses a body it cannot read inside parameter extraction — before
    # any route guard runs — with a plain-text 400; this chokepoint gives that
    # refusal the API's validation shape.
    install_malformed_body_guard(app)

    # A refused request: a page navigation is shown a page (Page Not Found at 404, a page at 405
    # and 403, the sign-in page at 401); every other request the plain status, as text/plain.
    install_status_pages(app)

    # Auth context — enforces the graph session per request (revoked sessions
    # force re-login) and mirrors session auth flags into a ContextVar so page
    # chrome (BasePage/navbar in ui/) reads auth state without importing
    # adapters. MUST run INSIDE SessionMiddleware to see request.session:
    # FastHTML appends the session middleware last (innermost), and
    # add_middleware() prepends (outermost) — so append directly instead of
    # using add_middleware(), which would place this outside the session.
    app.user_middleware.append(Middleware(AuthContextMiddleware, graph_auth=graph_auth))

    # CSRF defense-in-depth: a signed-in request is held to a token derived from its session,
    # behind SameSite=Strict on the session cookie. Appended last, so it runs INSIDE both the
    # session middleware and the auth context, which clears a session the graph has ended.
    app.user_middleware.append(Middleware(CSRFMiddleware, secret_key=session_config["secret_key"]))

    # Configure static files path (idempotent and path-safe)
    # Default: ./static relative to current working directory (not source file)
    static_path = Path(static_directory).resolve() if static_directory else Path.cwd() / "static"

    # INFRASTRUCTURE TOLERANCE: Static directory creation is the ONE exception to fail-fast.
    # Rationale:
    # - Static files are PRESENTATION layer, not business logic
    # - API routes can serve requests without CSS/JS
    # - This allows app to run in minimal/degraded mode for debugging
    # - All BUSINESS dependencies (Neo4j, Deepgram, etc.) still fail-fast
    try:
        static_path.mkdir(parents=True, exist_ok=True)
        logger.info(f"📁 Static directory ensured: {static_path}")
    except (PermissionError, OSError) as e:
        logger.warning(f"⚠️ Cannot create static directory: {static_path} - {e}")
        logger.warning("📝 INFRASTRUCTURE TOLERANCE: App will run but static files won't serve")

    # One static mechanism: the /static mount below. fast_app() also installs
    # a root-scope extension catch-all (`/{fname:path}.{ext:static}` serving
    # from CWD) which (a) served ANY static-ext repo file publicly (verified:
    # /tailwind.config.js → 200) and (b) shadowed every root-scope .js/.html
    # route registered after it — /service-worker.js and /offline.html 404'd,
    # so the PWA service worker never installed (TECHNICAL_DEBT item 11).
    app.router.routes = [
        r for r in app.router.routes if "{fname:path}" not in getattr(r, "path", "")
    ]

    # Mount static files (will work even if directory creation failed).
    # Cache headers are applied via StaticCacheHeadersMiddleware below.
    app.mount("/static", StaticFiles(directory=str(static_path)), name="static")

    # Add request timing middleware for performance diagnosis.
    # Added BEFORE RequestIDMiddleware deliberately: add_middleware()
    # prepends, so RequestID ends up OUTSIDE timing — its contextvar is
    # still set when timing's finally-block log lines fire, keeping the
    # duration/SLOW warnings request-correlated.
    app.add_middleware(RequestTimingMiddleware)

    # Add request ID middleware for log correlation
    # Adds X-Request-ID header to responses and sets context var for structured logs
    app.add_middleware(RequestIDMiddleware)

    # Force browser revalidation of static assets (Cache-Control: no-cache).
    # Without this, heuristic caching can serve a stale asset without checking the
    # server — that once hid a fixed skuel.js behind a cached broken version.
    #
    # TODO(caching): Revisit static caching strategy. `no-cache` is blunt but
    # always-correct; a proper scheme would cache version-stamped vendor assets
    # (lucide/alpine/htmx/chart.js/vis-network) as immutable + long-lived and
    # content-hash app assets (skuel.js, output.css). Needs a planning pass to
    # understand cache semantics before changing.
    app.add_middleware(StaticCacheHeadersMiddleware)

    # Browser security headers (SecurityHeadersMiddleware) are NOT registered
    # here: add_middleware would place them inside Starlette's
    # ServerErrorMiddleware, leaving unhandled-exception 500s unstamped
    # (Codex #794). main.py wraps the served app as the outermost ASGI layer
    # instead, covering every response including 500s.

    return app, rt


async def _wire_all_routes(
    app: FastHTMLApp,
    rt: RouteDecorator,
    services: Services,
    _config: UnifiedConfig,
    prometheus_metrics: Any,
) -> None:
    """Wire all routes with explicit service dependencies.

    Organized into 4 sections:
    1. INFRASTRUCTURE — system health, auth, admin, monitoring, metrics
    2. ENTITY DOMAIN ROUTES — mostly DomainRouteConfig / register_domain_routes
       (which registers nothing when the primary service is missing), plus the
       orchestrator-driven and manual @rt() entity surfaces
    3. MANUAL ROUTES — custom wiring that doesn't fit DomainRouteConfig
    4. PWA ROUTES — root-scope static asset serving

    IMPORT BOUNDARY: Route modules are imported here to prevent them from importing
    the composition root. This maintains clean dependency direction.

    DEPENDENCY INJECTION CONTRACT: All route module create_*_routes() functions
    MUST accept services as explicit parameters. Route modules MUST NOT pull
    services from any global registry, service locator, or DI container.
    """

    # ========================================================================
    # Section 1: INFRASTRUCTURE (always registered)
    # ========================================================================

    # System routes (includes SystemService initialization).
    # Initialize the SystemService instance composed in compose.py — the SAME
    # object the AdminOrchestrator captured. Creating a fresh instance here would
    # register checkers on a throwaway the orchestrator never sees, leaving
    # /admin/system with empty component health.
    assert services.system is not None, "SystemService must be composed before initialization"
    init_result = await initialize_system_service(services.system, services)
    if init_result.is_error:
        raise ValueError(f"Failed to initialize SystemService: {init_result.error}")

    from adapters.inbound.system_routes import create_system_routes

    create_system_routes(rt, services)

    from adapters.inbound.auth_routes import create_auth_routes

    create_auth_routes(rt, services)

    from adapters.inbound.admin_routes import create_admin_routes

    create_admin_routes(rt, services)

    from adapters.inbound.metrics_routes import create_metrics_routes

    create_metrics_routes(rt)

    # ========================================================================
    # Section 2: ENTITY DOMAIN ROUTES
    # Most register through DomainRouteConfig / register_domain_routes, which
    # logs a warning and registers nothing when the primary service is missing —
    # those need no guard here. The orchestrator-driven and manual @rt() modules
    # in this section do not (DOMAIN_ROUTE_CONFIG_PATTERN.md § Route Wiring Patterns).
    # ========================================================================

    # -- Explore (merged Ku + PathStep discovery) --
    from adapters.inbound.explore_routes import create_explore_routes

    create_explore_routes(rt, services)

    # -- Curriculum --
    from adapters.inbound.ku_routes import create_ku_routes

    create_ku_routes(rt, services)

    from adapters.inbound.exercises_routes import create_exercises_routes

    create_exercises_routes(rt, services)

    from adapters.inbound.revised_exercises_routes import create_revised_exercises_routes

    create_revised_exercises_routes(rt, services)

    from adapters.inbound.pathways_routes import create_pathways_routes

    create_pathways_routes(rt, services)

    if services.askesis is not None:
        from adapters.inbound.askesis_routes import create_askesis_routes

        create_askesis_routes(rt, services)

    # -- Activity Domain read-focused UI --
    from adapters.inbound.tasks_routes import create_tasks_routes

    create_tasks_routes(rt, services)

    from adapters.inbound.goals_routes import create_goals_routes

    create_goals_routes(rt, services)

    from adapters.inbound.habits_routes import create_habits_routes

    create_habits_routes(rt, services)

    from adapters.inbound.events_routes import create_events_routes

    create_events_routes(rt, services)

    from adapters.inbound.choices_routes import create_choices_routes

    create_choices_routes(rt, services)

    from adapters.inbound.principles_routes import create_principles_routes

    create_principles_routes(rt, services)

    # -- UserEntry (ADR-054) — unified submissions + journals surface --
    from adapters.inbound.user_entry_routes import create_user_entry_routes

    create_user_entry_routes(rt, services)

    # -- PS+Activity Templates --
    # Templates are vault-authored curriculum (ADR-091 S8): the app registers the
    # engagement lifecycle endpoints (PsEngagementService) and the teacher's
    # read-only templates panel on the PS detail page.
    from adapters.inbound.ps_engagement_routes import create_ps_engagement_routes
    from adapters.inbound.templates_ui import create_templates_ui_routes

    create_ps_engagement_routes(rt, services)
    create_templates_ui_routes(rt, services)

    # -- Forms --
    from adapters.inbound.form_templates_routes import create_form_templates_routes

    create_form_templates_routes(rt, services)

    from adapters.inbound.form_submissions_routes import create_form_submissions_routes

    create_form_submissions_routes(rt, services)

    # -- Other entity domains --
    from adapters.inbound.finance_routes import create_finance_routes

    create_finance_routes(rt, services)

    from adapters.inbound.lifepath_routes import create_lifepath_routes

    create_lifepath_routes(rt, services)

    from adapters.inbound.context_routes import create_context_aware_routes

    create_context_aware_routes(rt, services)

    from adapters.inbound.insights_routes import create_insights_routes

    create_insights_routes(rt, services)

    from adapters.inbound.self_checkin_routes import create_self_checkin_routes

    create_self_checkin_routes(rt, services)

    from adapters.inbound.search_routes import create_search_routes

    create_search_routes(rt, services)

    from adapters.inbound.picker_routes import create_picker_routes

    create_picker_routes(rt, services)

    from adapters.inbound.analytics_routes import create_analytics_routes

    create_analytics_routes(rt, services)

    from adapters.inbound.calendar_routes import create_calendar_routes

    create_calendar_routes(rt, services)

    from adapters.inbound.ingestion_routes import create_ingestion_routes

    create_ingestion_routes(rt, services)

    if services and services.vault_reconciler:
        from adapters.inbound.vault_routes import create_vault_routes

        create_vault_routes(
            rt,
            services.vault_reconciler,
            services.user,
            entry_grounding=services.entry_grounding,
        )

    if services and services.user:
        from adapters.inbound.device_routes import create_device_routes

        create_device_routes(app, rt, services.user)

    from adapters.inbound.home_routes import create_home_routes

    create_home_routes(rt, services)

    from adapters.inbound.today_routes import create_today_routes

    create_today_routes(rt, services)

    from adapters.inbound.journals_routes import create_journals_routes

    create_journals_routes(rt, services)

    from adapters.inbound.settings_routes import create_settings_routes

    create_settings_routes(rt, services)

    from adapters.inbound.notifications_routes import create_notifications_routes

    create_notifications_routes(rt, services)

    from adapters.inbound.groups_routes import create_groups_routes

    create_groups_routes(rt, services)

    from adapters.inbound.groups_hub_routes import create_groups_hub_routes

    create_groups_hub_routes(rt, services)

    from adapters.inbound.teaching_routes import create_teaching_routes

    create_teaching_routes(rt, services)

    from adapters.inbound.transcription_routes import create_transcription_routes

    create_transcription_routes(rt, services)

    # -- Graph / Visualization --
    from adapters.inbound.hierarchy_routes import create_hierarchy_routes

    create_hierarchy_routes(rt, services)

    from adapters.inbound.lateral_routes import create_lateral_routes

    create_lateral_routes(rt, services)

    from adapters.inbound.visualization_routes import create_visualization_routes

    create_visualization_routes(rt, services)

    from adapters.inbound.orchestration_routes import create_orchestration_routes

    create_orchestration_routes(rt, services)

    from adapters.inbound.advanced_routes import create_advanced_routes

    create_advanced_routes(rt, services)

    # -- Hubs --
    from adapters.inbound.library_routes import create_library_routes

    create_library_routes(rt, services)

    from adapters.inbound.learning_paths_ui import create_learning_paths_ui_routes

    create_learning_paths_ui_routes(rt, services)

    # ========================================================================
    # Section 3: MANUAL ROUTES (custom wiring — not DomainRouteConfig)
    # ========================================================================

    from adapters.inbound.admin_dashboard_ui import create_admin_dashboard_routes

    assert services.admin_orchestrator is not None, "AdminOrchestrator not initialised"
    assert services.prereq_suggestions is not None, "PrereqSuggestionService not initialised"
    create_admin_dashboard_routes(
        rt,
        orchestrator=services.admin_orchestrator,
        prereq_suggestions=services.prereq_suggestions,
    )

    if services.cross_domain_analytics:
        from adapters.inbound.analytics_api import register_analytics_routes

        register_analytics_routes(rt, services.cross_domain_analytics)

    from adapters.inbound.ai_routes import create_ai_routes

    create_ai_routes(rt, services)

    from adapters.inbound.sidebar_badges_ui import setup_sidebar_badges_routes
    from adapters.inbound.user_profile_ui import setup_user_profile_routes

    setup_user_profile_routes(rt, services)
    setup_sidebar_badges_routes(rt, services)

    if services.user_relationships:
        from adapters.inbound.user_pins_api import create_user_pins_routes

        create_user_pins_routes(rt, services.user_relationships)

    if services.user:
        from adapters.inbound.focus_routes import create_focus_routes

        create_focus_routes(rt, services.user, services.tasks, services.goals)

    # ========================================================================
    # Section 4: PWA ROUTES
    # ========================================================================

    from adapters.inbound.pwa_routes import create_pwa_routes

    create_pwa_routes(rt)

    # ========================================================================
    # Startup summary
    # ========================================================================

    route_count = len(app.router.routes)
    logger.info(f"Route wiring complete: {route_count} routes registered")


# ============================================================================
# LIFECYCLE MANAGEMENT
# ============================================================================


async def startup_skuel(
    container: AppContainer,
) -> None:  # skuel-lint: disable=SKUEL029 -- lifespan lifecycle: awaited by skuel_lifespan; spawns asyncio.create_task workers
    """Handle application startup events"""
    logger.info("🌟 SKUEL Application started on http://localhost:8000")

    # Start embedding background worker (async background task - January 2026)
    # Worker processes EmbeddingRequested events in batches for zero-latency user experience
    if container.services.embedding_worker:
        background_task = asyncio.create_task(
            container.services.embedding_worker.start(), name="embedding_worker"
        )
        # Store task reference on app state for shutdown cleanup
        container.app.state.embedding_worker_task = background_task
        logger.info(
            f"✅ Embedding background worker started "
            f"({len(EMBEDDING_EVENT_TYPES)} embeddable entity types + content chunks)"
        )
    else:
        logger.info(
            "⏭️  Embedding background worker not available — no embeddings this process "
            "(ingestion never embeds inline, ADR-074)"
        )


async def shutdown_skuel(container: AppContainer) -> None:
    """Handle application shutdown with proper resource cleanup"""
    logger.info("👋 Shutting down SKUEL Application")

    try:
        # Stop embedding background worker if running (January 2026)
        embedding_worker_task = getattr(container.app.state, "embedding_worker_task", None)
        if embedding_worker_task and not embedding_worker_task.done():
            logger.info("🛑 Stopping embedding background worker...")
            embedding_worker_task.cancel()
            try:
                await embedding_worker_task
            except asyncio.CancelledError:
                logger.info("✅ Embedding background worker stopped")
            except Exception as e:
                logger.warning(f"⚠️  Error stopping embedding worker: {e}")

        # Stop schema-change monitoring if it was started (opt-in via NEO4J_SCHEMA_MONITORING).
        # The detector owns its own poll task; stop_schema_monitoring() cancels it cleanly.
        if container.config.database.schema_monitoring_enabled:
            graph_adapter = container.services.graph_adapter
            if graph_adapter is not None:
                logger.info("🛑 Stopping schema-change monitoring...")
                await graph_adapter.stop_schema_monitoring()
                logger.info("✅ Schema-change monitoring stopped")

        # Drain in-flight event bus handlers before services are torn down so
        # handlers can still reach their service dependencies during the drain.
        if container.event_bus is not None and isinstance(
            container.event_bus, DrainableEventBusOperations
        ):
            drainable = container.event_bus
            pending = drainable.get_pending_task_count()
            if pending:
                logger.info(f"⏳ Draining {pending} event bus task(s) (5s timeout)...")
                try:
                    await drainable.wait_for_pending_tasks(timeout_seconds=5.0)
                    logger.info("✅ Event bus drained")
                except TimeoutError:
                    logger.warning("⚠️  Event bus drain timed out — cancelling remaining tasks")
                    drainable.cancel_all_tasks()

        # Single cleanup path through Services.stop()
        await container.services.cleanup()
        logger.info("✅ Application shutdown complete")
    except Exception as e:
        logger.warning(f"⚠️ Error during shutdown: {e}")
        # Re-raise to ensure shutdown failures are visible
        raise


async def skuel_lifespan(app: FastHTMLApp) -> AsyncIterator[None]:
    """
    Lifespan async generator for the SKUEL application.

    FastHTML's ``Lifespan`` wraps this generator itself (``async for state in
    ls(app)``), so it must be a bare async generator — NOT an
    ``@asynccontextmanager``. The ``try/finally`` still guarantees shutdown
    cleanup when the generator is closed, even with the reloader.
    """
    # Get container from app state
    container = app.state.container

    # Startup
    await startup_skuel(container)
    logger.info("🚀 SKUEL lifespan startup complete")

    try:
        yield
    finally:
        # Shutdown (always runs)
        await shutdown_skuel(container)
        logger.info("🛑 SKUEL lifespan shutdown complete")
