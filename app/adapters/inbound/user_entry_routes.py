"""
UserEntry Routes (ADR-054)
==========================

Wires the ``user_entry`` domain's API + UI surface via ``DomainRouteConfig``,
then re-registers the cross-cutting extension factories and the three sibling
sub-UIs (entry_reports, activity_reports, revised_exercises) that used to
live under the legacy ``submissions_routes``. This is the single entry point
for the unified submission/journal experience.

See: /docs/patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md
"""

from typing import TYPE_CHECKING

from adapters.inbound.fasthtml_types import RouteDecorator
from adapters.inbound.route_factories import DomainRouteConfig, register_domain_routes
from adapters.inbound.user_entry_api import create_user_entry_api_routes
from adapters.inbound.user_entry_ui import create_user_entry_ui_routes
from core.utils.logging import get_logger

if TYPE_CHECKING:
    from services_bootstrap import Services

logger = get_logger("skuel.routes.user_entry")

USER_ENTRY_CONFIG = DomainRouteConfig(
    domain_name="user_entry",
    primary_service_attr="user_entry",
    api_factory=create_user_entry_api_routes,
    api_related_services={
        "processing_service": "user_entry_processor",
        "grounding_service": "entry_grounding",
        "entry_sharing": "entry_sharing",
    },
    ui_factory=create_user_entry_ui_routes,
    ui_related_services={
        "orchestrator": "user_entry_orchestrator",
        "entry_report_service": "entry_report",
        "groups_service": "groups",
        "entry_sharing": "entry_sharing",
        "journal_batch": "journal_batch",
        "user_service": "user",
        "intelligence_tier": "intelligence_tier",
    },
)


def create_user_entry_routes(rt: RouteDecorator, services: Services) -> None:
    """Register UserEntry API + UI routes, plus cross-cutting extensions."""
    register_domain_routes(rt, services, USER_ENTRY_CONFIG)

    # -------------------------------------------------------------------------
    # Extension: activity review UI (admin-only)
    # -------------------------------------------------------------------------
    activity_review_orch = getattr(services, "activity_review_orchestrator", None)
    if activity_review_orch:
        from adapters.inbound.activity_review_ui import create_activity_review_ui_routes

        create_activity_review_ui_routes(rt, activity_review_orch)
        logger.info("UserEntry: activity review UI routes registered")

    # -------------------------------------------------------------------------
    # Extension: batch transcription API (admin-only, Tier 1 only)
    # -------------------------------------------------------------------------
    batch_transcription_svc = getattr(services, "batch_transcription", None)
    if batch_transcription_svc:
        from adapters.inbound.batch_transcription_api import (
            create_batch_transcription_api_routes,
        )

        assert services.journal_batch is not None, (
            "JournalBatchService must be wired before batch transcription routes"
        )
        assert services.batch_staging_roots is not None, (
            "BatchStagingRoots must be wired before batch transcription routes"
        )
        create_batch_transcription_api_routes(
            rt,
            batch_transcription_service=batch_transcription_svc,
            journal_batch=services.journal_batch,
            staging_roots=services.batch_staging_roots,
            user_service=getattr(services, "user", None),
            intelligence_tier=getattr(services, "intelligence_tier", None),
        )
        logger.info("UserEntry: batch transcription API routes registered (admin-only)")

    # -------------------------------------------------------------------------
    # Sibling UI sub-factories: report-facing pages live in GradeBook sidebar
    # -------------------------------------------------------------------------
    user_entry_orch = getattr(services, "user_entry_orchestrator", None)
    if user_entry_orch:
        from adapters.inbound.activity_reports_ui import create_activity_reports_ui_routes
        from adapters.inbound.entry_reports_ui import create_entry_reports_ui_routes
        from adapters.inbound.exchange_ui import create_exchange_ui_routes
        from adapters.inbound.revised_exercises_ui import create_revised_exercises_ui_routes

        create_entry_reports_ui_routes(rt, orchestrator=user_entry_orch)
        create_activity_reports_ui_routes(
            rt,
            orchestrator=user_entry_orch,
            progress_generator=getattr(services, "progress_report_generator", None),
            review_queue=services.review_queue,
        )
        create_revised_exercises_ui_routes(rt, orchestrator=user_entry_orch)
        create_exchange_ui_routes(rt, orchestrator=user_entry_orch)
        logger.info(
            "UserEntry: exercise/activity/revised-exercise/exchange UI sub-factories registered"
        )


__all__ = ["USER_ENTRY_CONFIG", "create_user_entry_routes"]
