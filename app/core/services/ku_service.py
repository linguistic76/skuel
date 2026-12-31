"""
KuService - Atomic Knowledge Unit Facade
==========================================

Facade for atomic Ku operations. Delegates to 4 sub-services via factory:
- .core: CRUD operations (KuCoreService)
- .search: Search and NOUS-topic queries (KuSearchService)
- .relationships: Graph relationship operations (UnifiedRelationshipService)
- .intelligence: Graph analytics (KuIntelligenceService)

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from core.events import publish_event
from core.events.learning_events import KnowledgeMastered, KnowledgeStudyingStarted
from core.models.type_hints import UserUID
from core.utils.logging import get_logger
from core.utils.neo4j_props import coerce_int
from core.utils.result_simplified import ErrorContext, Errors, Result

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from core.models.enums import MasteryLevel
    from core.models.graph_context import GraphContext
    from core.models.ku.ku import Ku
    from core.models.shared.dual_track import DualTrackResult
    from core.ports.curriculum_protocols import KuOperations
    from core.ports.query_types import (
        CitedResource,
        KuUsageSummary,
        KuUserSubstanceResult,
        NousSubtopicPair,
    )
    from core.services.ku.ku_intelligence_service import KuIntelligenceService
    from core.services.user import UserContext

logger = get_logger(__name__)

_SELF_REPORT_MASTERY_SCORE = 0.7
"""The score a self-reported "understood" earns — below every report-derived score
(``MasteryImpact``), so an approved report always upgrades it."""

KU_STUDYING_CAP: Final = 5
"""Maximum number of Kus a learner may hold in progress simultaneously."""

KU_STUDYING_CAP_RULE: Final = "ku_studying_cap"
KU_ALREADY_MASTERED_RULE: Final = "ku_already_mastered"


def _ku_not_found(ku_uid: str) -> Result[bool]:
    """The one answer a learner write gives for a uid its MATCH admitted no row for."""
    return Result.fail(Errors.not_found("Ku", ku_uid))


def _studying_cap_reached() -> ErrorContext:
    return Errors.business(
        rule=KU_STUDYING_CAP_RULE,
        message=(
            f"You can study at most {KU_STUDYING_CAP} concepts at once — "
            "mark one Understood to start another."
        ),
    )


def _already_mastered(ku_uid: str) -> ErrorContext:
    return Errors.business(
        rule=KU_ALREADY_MASTERED_RULE,
        message="You already marked this concept Understood.",
        ku_uid=ku_uid,
    )


class KuService:
    """Facade for atomic Knowledge Unit operations.

    Ku is a lightweight ontology/reference node — a single definable thing:
    concept, state, principle, substance, practice, or value.

    Uses create_curriculum_sub_services() factory for consistent initialization,
    matching PS and Activity Domain patterns.
    """

    def __init__(
        self,
        backend: KuOperations | None = None,
        graph_intel: Any = None,
        event_bus: Any = None,
    ) -> None:
        if not backend:
            raise ValueError(
                "KuService backend is REQUIRED. "
                "SKUEL follows fail-fast architecture — all required dependencies "
                "must be provided at initialization."
            )
        if not graph_intel:
            raise ValueError(
                "KuService graph_intel is REQUIRED. "
                "SKUEL follows fail-fast architecture — graph intelligence enables "
                "cross-domain queries for curriculum domains."
            )

        from core.services.curriculum_domain_config import (
            CurriculumCommonSubServices,
            create_curriculum_sub_services,
        )

        common: CurriculumCommonSubServices[KuIntelligenceService] = create_curriculum_sub_services(
            backend=backend,
            graph_intel=graph_intel,
            event_bus=event_bus,
        )

        self.event_bus = event_bus
        self.core = common.core
        # Sub-service ATTRIBUTE, not a delegation method — SearchRouter's
        # _get_search_service resolves `.search` to the sub-service only when
        # it is non-callable (same shape as PsService). A facade method here
        # would shadow it with a divergent signature.
        self.search = common.search
        self.relationships = common.relationships
        self.intelligence: KuIntelligenceService = common.intelligence
        self.backend: KuOperations = backend  # For get_path_steps() reverse traversal

        logger.debug("KuService facade initialized with 4 sub-services via factory")

    # =========================================================================
    # Reads (delegated to core)
    # =========================================================================

    async def get_ku(self, uid: str) -> Result[Ku | None]:
        """Get a Knowledge Unit by UID."""
        return await self.core.get_ku(uid)

    async def get_with_content(self, uid: str) -> Result[tuple[Ku, str | None]]:
        """Get a Ku with its lesson body loaded from the :Content subtree.

        Backend: ``UniversalNeo4jBackend.get_content`` via the
        ``ContextOperationsMixin`` inline-first fallback — same recipe as
        PathStep (lesson bodies live on :Content nodes, ADR-074).
        """
        return await self.core.get_with_content(uid)

    async def get_kus_batch(self, uids: list[str]) -> Result[list[Ku | None]]:
        """Get multiple Kus in one batched query.

        Backend: ``UniversalNeo4jBackend.get_many``. Sibling of
        ``PsService.get_steps_batch`` — the batch read a caller with a list of
        UIDs needs, so it never has to reach the backend through ``.core``.

        A missing UID yields ``None`` in place, so the list is positional and
        callers must filter. ``KuCoreService`` is
        ``BaseService[BackendOperations[Ku], Ku]``, so the concrete element type
        survives the delegation and is worth stating.
        """
        return await self.core.backend.get_many(uids)

    async def get_published_titles(self, uids: list[str]) -> Result[dict[str, str]]:
        """The titles of the published Kus among ``uids``, by uid — one batched read.

        Backend: ``KuBackend.get_published_titles``. A uid naming no Ku, a Ku marked
        draft, or a Ku without a title is absent from the answer, so a caller
        keeps its own text for it. An empty ``uids`` is answered without a read.
        """
        if not uids:
            return Result.ok({})
        rows = await self.backend.get_published_titles(uids)
        if rows.is_error:
            return Result.fail(rows)
        return Result.ok(
            {str(row["uid"]): str(row["title"]) for row in rows.value if row.get("title")}
        )

    # =========================================================================
    # SEARCH (sub-service at .search; extra delegations below)
    # =========================================================================

    async def search_by_alias(self, alias: str) -> Result[list[Ku]]:
        """The published Kus holding an alias that contains ``alias``, case ignored, by title."""
        return await self.search.search_by_alias(alias)

    async def list_library(self, limit: int) -> Result[tuple[list[Ku], int]]:
        """The library's first ``limit`` Kus, oldest first, and its size.

        The learner-facing catalogue: a draft is neither listed nor counted.
        """
        return await self.search.list_library(limit)

    async def list_nous_topics(self) -> Result[list[str]]:
        """List the NOUS topic vocabulary — distinct `nous` values across all Kus.

        Derived from the graph, not hardcoded: the 11 anchor Kus self-assign
        their own topic, so the list is complete by construction (a topic
        exists iff its anchor Ku exists).
        """
        return await self.search.list_all_categories()

    async def nous_subtopic_pairs(self) -> Result[list[NousSubtopicPair]]:
        """This Ku label's (nous, nous_subtopic) co-occurrence pairs.

        The Ku contribution to the dependent /search sub-topic dropdown;
        `SearchRouter.nous_subtopic_map` merges it with the PathStep contribution
        (cross-domain aggregation stays in the search service, not a backend).
        Graph-derived (content boundary). Rows carry `nous` + `subtopic`.

        Backend: KuBackend.nous_subtopic_pairs via KuSearchService.
        """
        return await self.search.nous_subtopic_pairs()

    # =========================================================================
    # INTELLIGENCE (delegated to intelligence)
    # =========================================================================

    async def get_with_context(self, uid: str, depth: int = 2) -> Result[tuple[Ku, GraphContext]]:
        """Get Ku with full graph context."""
        return await self.intelligence.get_with_context(uid, depth)

    async def get_usage_summary(self, ku_uid: str) -> Result[KuUsageSummary]:
        """Count path steps and organized children for a Ku."""
        return await self.intelligence.get_usage_summary(ku_uid)

    async def calculate_user_substance(
        self, ku_uid: str, user_context: UserContext
    ) -> Result[KuUserSubstanceResult]:
        """Calculate how much a user has applied this Ku's knowledge in their life.

        See: KuIntelligenceService.calculate_user_substance
        """
        return await self.intelligence.calculate_user_substance(ku_uid, user_context)

    async def assess_mastery_dual_track(
        self,
        user_uid: UserUID,
        ku_uid: str,
        user_level: MasteryLevel,
        user_evidence: str,
        user_context: UserContext,
        user_reflection: str | None = None,
        store_callback: (
            Callable[[str, DualTrackResult[MasteryLevel]], Awaitable[None]] | None
        ) = None,
    ) -> Result[DualTrackResult[MasteryLevel]]:
        """Dual-track mastery assessment for a Ku (ADR-030 — Knowledge dimension).

        See: KuIntelligenceService.assess_mastery_dual_track
        """
        return await self.intelligence.assess_mastery_dual_track(
            user_uid,
            ku_uid,
            user_level,
            user_evidence,
            user_context,
            user_reflection=user_reflection,
            store_callback=store_callback,
        )

    # =========================================================================
    # GRAPH (reverse traversal via backend)
    # =========================================================================

    async def get_path_steps(self, ku_uid: str) -> Result[list[dict[str, Any]]]:
        """Get all PathSteps that use this atomic Ku via USES_KU."""
        if self.backend is None:
            return Result.fail(
                Errors.system("KuService backend not configured for graph operations")
            )
        return await self.backend.get_path_steps_using(ku_uid)

    async def get_cited_resources(self, ku_uid: str) -> Result[list[CitedResource]]:
        """Get the curated Resources this Ku cites via CITES_RESOURCE.

        Surfaces the citation "Resources" section on the Ku detail page,
        mirroring the PathStep side.
        """
        if self.backend is None:
            return Result.fail(
                Errors.system("KuService backend not configured for graph operations")
            )
        return await self.backend.get_cited_resources(ku_uid)

    # =========================================================================
    # LEARNING STATE (Ku-native — two-tier: Studying + Understood)
    # =========================================================================

    async def count_studying_kus(self, user_uid: UserUID) -> Result[int]:
        """Count Kus the user is currently studying (IN_PROGRESS or MARKED_AS_READ)."""
        result = await self.backend.count_studying_kus(user_uid)
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        return Result.ok(coerce_int(records[0]["cnt"]) if records else 0)

    async def mark_as_studying(self, user_uid: UserUID, ku_uid: str) -> Result[bool]:
        """Mark a published Ku as actively being studied (IN_PROGRESS relationship).

        Decided atomically under ``LOCK_LEARNER`` by the backend write:
        - A uid that is not a published Ku writes nothing and returns not_found.
        - A Ku already mastered is refused (mastery is terminal).
        - A new Ku when the learner already studies ``KU_STUDYING_CAP`` active Kus
          is refused; a Ku already held occupies no new slot and succeeds idempotently.
        - Publishes ``KnowledgeStudyingStarted`` on the transition only so the
          cached ``UserContext`` reflects ``in_progress_knowledge_uids`` immediately.
        """
        result = await self.backend.mark_in_progress(user_uid, ku_uid, cap=KU_STUDYING_CAP)
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.fail(_ku_not_found(ku_uid))
        row = result.value[0]
        if row["mastered"]:
            return Result.fail(_already_mastered(ku_uid))
        if row["capped"]:
            return Result.fail(_studying_cap_reached())
        if row["started"]:
            await publish_event(
                self.event_bus,
                KnowledgeStudyingStarted(ku_uid=ku_uid, user_uid=user_uid),
                logger,
            )
        return Result.ok(True)

    async def mark_as_understood(self, user_uid: UserUID, ku_uid: str) -> Result[bool]:
        """Mark a Ku as understood (MASTERED relationship, self-reported).

        The far end is admitted as in ``mark_as_studying``: a published Ku, or the
        Ku is not found. The write that creates the edge publishes
        ``KnowledgeMastered`` with the score the graph stored — every Ku-mastery
        door announces its transition, so the progress chain (path-step and path
        progress, the derived step mastery) runs however the Ku was mastered. A
        second "understood" on a Ku already mastered (by a report, at a higher
        score) is not an event.
        """
        result = await self.backend.mark_mastered(
            user_uid, ku_uid, mastery_score=_SELF_REPORT_MASTERY_SCORE, method="self_report"
        )
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.fail(_ku_not_found(ku_uid))
        if not result.value[0]["was_mastered"]:
            await publish_event(
                self.event_bus,
                KnowledgeMastered(
                    ku_uid=ku_uid, user_uid=user_uid, mastery_score=result.value[0]["mastery_score"]
                ),
                logger,
            )
        return Result.ok(True)

    async def get_ku_learning_state(
        self, user_uid: UserUID, ku_uid: str
    ) -> Result[dict[str, bool]]:
        """Get learning state: {is_studying, is_understood}."""
        result = await self.backend.get_ku_learning_state(user_uid, ku_uid)
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        if not records:
            return Result.ok({"is_studying": False, "is_understood": False})
        rec = records[0]
        is_understood = bool(rec.get("is_understood"))
        # MARKED_AS_READ treated as equivalent to studying; mastery is terminal.
        is_studying = not is_understood and (
            bool(rec.get("is_studying")) or bool(rec.get("is_marked_as_read"))
        )
        return Result.ok({"is_studying": is_studying, "is_understood": is_understood})

    async def get_user_learning_states(self, user_uid: UserUID) -> Result[list[dict[str, Any]]]:
        """Get all Kus with learning state for a user (for sidebar display)."""
        result = await self.backend.get_user_learning_states(user_uid)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value or [])
