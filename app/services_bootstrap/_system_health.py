"""SystemService health-checker wiring — part of the composition root.

Registers the component health checkers on the ``SystemService`` instance that
``compose_services()`` built. This is bootstrap wiring, not domain logic: it takes
the ``Services`` container itself and reaches the Neo4j driver directly, so it
belongs beside the rest of the composition root rather than in ``core/services/``,
where its raw Cypher probe on a raw session would sit above the ADR-044 boundary.

Called once from ``scripts/dev/bootstrap.py`` during route wiring, after
``compose_services()`` and before ``create_system_routes()``.
"""

from core.services.system_service import SystemService
from core.utils.logging import get_logger
from core.utils.result_simplified import Result
from services_bootstrap._container import Services

logger = get_logger(__name__)


async def initialize_system_service(  # skuel-lint: disable=SKUEL029 -- awaited in the async bootstrap lifecycle (_wire_all_routes -> startup_skuel)
    system_service: SystemService, services: Services
) -> Result[None]:
    """
    Initialize SystemService with its component health checkers.

    A checker returns a plain ``bool`` per the ``register_component_checker``
    contract; ``SystemService.get_health_status`` records any raised exception
    as an error component, so a checker signals failure by returning ``False``.
    A presence checker covers a container field that can be absent; the six
    activity services are required fields and have none.

    Args:
        system_service: The SystemService instance to initialize,
        services: Container with all service instances

    Returns:
        Result[None] indicating success or failure of initialization
    """
    logger.info("Initializing SystemService with component health checkers")

    # ========================================================================
    # DATABASE HEALTH CHECKER
    # ========================================================================

    async def check_database() -> bool:
        """Check if database connection is healthy.

        Returns ``False`` when no driver is configured; a connection error
        propagates and is recorded as an error component by the caller.
        """
        # The composition root owns the driver it just built, so it probes it
        # directly rather than routing a liveness ping through a domain backend.
        if services.neo4j_driver:
            async with services.neo4j_driver.session() as session:
                await session.run("RETURN 1 as ping")
            return True
        return False

    # ========================================================================
    # SERVICE PRESENCE CHECKERS
    # ========================================================================

    async def check_user_service() -> bool:  # skuel-lint: disable=SKUEL029 -- awaited checker
        return services.user is not None

    async def check_knowledge() -> bool:  # skuel-lint: disable=SKUEL029 -- awaited checker
        return services.ku is not None

    async def check_context() -> bool:  # skuel-lint: disable=SKUEL029 -- awaited checker
        return services.context is not None

    # ========================================================================
    # REGISTER ALL CHECKERS
    # ========================================================================

    # Core infrastructure
    system_service.register_component_checker("database", check_database)

    # Core services
    system_service.register_component_checker("user_service", check_user_service)
    system_service.register_component_checker("knowledge", check_knowledge)
    system_service.register_component_checker("context", check_context)

    logger.info(f"Registered {len(system_service.list_registered_components())} health checkers")

    return Result.ok(None)
