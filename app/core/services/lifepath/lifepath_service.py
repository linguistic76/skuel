"""
LifePath Service Facade
========================

Domain #14: The Destination - "Everything flows toward the life path"

This facade orchestrates all LifePath operations:
- Vision capture (user's words)
- Designation management (LP selection)
- Alignment calculation (vision→action measurement)
- Intelligence (recommendations)

Philosophy:
    "The user's vision is understood via the words user uses to communicate,
    the UserContext is determined via user's actions."

Sub-services:
- .vision: Capture and analyze user's vision statement
- .core: Designation CRUD operations
- .alignment: Calculate alignment score
- .intelligence: Generate recommendations
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from core.models.type_hints import UserUID
from core.ports.query_types import (
    LifePathAlignmentResult,
    LifePathComposition,
    LifePathDesignation,
    LifePathRecommendation,
    LifePathRecommendationItem,
    LifePathStatus,
    LpMatches,
    LpMatchResult,
    SavedVision,
    VisionData,
)
from core.services.user.user_activity_service import InvalidationReason
from core.utils.logging import get_logger
from core.utils.result_simplified import Result

from .lifepath_alignment_service import LifePathAlignmentService
from .lifepath_core_service import LifePathCoreService
from .lifepath_intelligence_service import LifePathIntelligenceService
from .lifepath_types import LpRecommendation, WordActionAlignment
from .lifepath_vision_service import LifePathVisionService

if TYPE_CHECKING:
    from core.ports.cross_domain_protocols import CrossDomainBackendOperations
    from core.ports.lifepath_protocols import LifePathBackendOperations
    from core.ports.service_protocols import LifePathAlignmentOperations
    from core.services.llm_service import LLMService
    from core.services.lp_service import LpService
    from core.services.ps_service import PsService
    from core.services.user.unified_user_context import UserContext
    from core.services.user_service import UserService

logger = get_logger(__name__)


def _match_row(recommendation: LpRecommendation) -> LpMatchResult:
    return LpMatchResult(
        lp_uid=recommendation.lp_uid,
        lp_name=recommendation.lp_name,
        match_score=recommendation.match_score,
        matching_themes=list(recommendation.matching_themes),
    )


class LifePathService:
    """
    LifePath Domain Facade - Domain #14: The Destination.

    Answers: "Am I living my life path?"

    This service bridges:
    - User's VISION (expressed in their own words)
    - User's ACTIONS (tracked via UserContext)
    - ALIGNMENT (measured via 5 dimensions)

    Usage:
        # Capture the vision: extract its themes and save both
        vision = (await lifepath.capture_vision(user_uid, "I want to become...")).value

        # Match Learning Paths to the saved themes (no extraction), the
        # designated path scored against them whether they find it or not
        saved = (await lifepath.get_vision(user_uid)).value
        paths = await lifepath.match_learning_paths(saved["themes"], saved["life_path_uid"])

        # Designate a life path and score its alignment
        designation = await lifepath.designate_and_calculate(user_uid, lp_uid)

        # Calculate alignment
        alignment = await lifepath.get_alignment(user_uid)
    """

    def __init__(
        self,
        backend: LifePathBackendOperations | None = None,
        lp_service: LpService | None = None,
        ku_service: PsService | None = None,
        user_service: UserService | None = None,
        llm_service: LLMService | None = None,
        cross_domain_backend: CrossDomainBackendOperations | None = None,
    ) -> None:
        """
        Initialize LifePath service with all sub-services.

        Args:
            backend: LifePathBackendOperations for graph queries
            lp_service: LP service for path operations
            ku_service: KU service for knowledge operations
            user_service: User service for context
            llm_service: LLM service for vision analysis
            cross_domain_backend: the learner's activity→knowledge channels —
                required by the alignment sub-service, which refuses to score
                without them rather than reporting mastery alone as substance
        """
        # Sub-services
        self.vision = LifePathVisionService(
            llm_service=llm_service,
            lp_service=lp_service,
        )

        self.core = LifePathCoreService(
            backend=backend,
            lp_service=lp_service,
        )

        # Declared as the protocol type (mutable attr → invariant) so the facade
        # satisfies LifePathOperations.alignment: LifePathAlignmentOperations.
        self.alignment: LifePathAlignmentOperations = LifePathAlignmentService(
            backend=backend,
            ku_service=ku_service,
            cross_domain_backend=cross_domain_backend,
        )

        self.user_service = user_service

        self.intelligence = LifePathIntelligenceService(
            user_service=user_service,
        )

        logger.info("LifePathService facade initialized with 4 sub-services")

    # =========================================================================
    # CONVENIENCE METHODS (delegate to sub-services)
    # =========================================================================

    async def capture_vision(self, user_uid: UserUID, vision_statement: str) -> Result[VisionData]:
        """Extract the vision's themes and save both, answering what was saved.

        A vision that is not saved is not captured: every later read (the
        recommendations page, the dashboard, word-action alignment) starts from
        the saved vision, so a failed save fails the capture.
        """
        vision_result = await self.vision.capture_vision(user_uid, vision_statement)
        if vision_result.is_error:
            return Result.fail(vision_result)

        saved_result = await self.core.save_vision(
            user_uid=user_uid,
            vision_statement=vision_statement,
            vision_themes=list(vision_result.value.theme_keywords),
        )
        if saved_result.is_error:
            return Result.fail(saved_result)

        saved = saved_result.value
        return Result.ok(
            VisionData(
                statement=saved.vision_statement,
                themes=list(saved.vision_themes),
                captured_at=saved.vision_captured_at.isoformat()
                if saved.vision_captured_at
                else None,
            )
        )

    async def get_vision(self, user_uid: UserUID) -> Result[SavedVision | None]:
        """The learner's saved vision, its themes and the Learning Path they
        designated, or None if they have not expressed a vision (a designated
        path alone is not a vision).

        Carries no capture time: neither vision page shows one.
        """
        designation_result = await self.core.get_designation(user_uid)
        if designation_result.is_error:
            return Result.fail(designation_result)
        designation = designation_result.value
        if designation is None or not designation.has_vision:
            return Result.ok(None)
        return Result.ok(
            SavedVision(
                statement=designation.vision_statement,
                themes=list(designation.vision_themes),
                life_path_uid=designation.life_path_uid,
            )
        )

    async def match_learning_paths(
        self, themes: list[str], current_path_uid: str | None
    ) -> Result[LpMatches]:
        """The learner's designated path scored against the vision's themes,
        found by their search or not, and the other paths they find, best match
        first.

        No themes means no other paths; a failed search, or a failed read of the
        designated path, fails the read.
        """
        matches_result = await self.vision.match_learning_paths(themes, current_path_uid)
        if matches_result.is_error:
            return Result.fail(matches_result)
        matches = matches_result.value
        return Result.ok(
            LpMatches(
                current=_match_row(matches.current) if matches.current else None,
                others=[_match_row(r) for r in matches.others],
            )
        )

    async def capture_and_recommend(
        self,
        user_uid: UserUID,
        vision_statement: str,
    ) -> Result[LifePathRecommendation]:
        """Capture the vision, then match Learning Paths to its themes, the
        learner's designated path scored against them as ``current_path``.

        Every leg propagates: a vision that was not saved, or whose matches
        could not be read, is an error rather than an answer.
        """
        captured_result = await self.capture_vision(user_uid, vision_statement)
        if captured_result.is_error:
            return Result.fail(captured_result)
        vision = captured_result.value

        designation_result = await self.core.get_designation(user_uid)
        if designation_result.is_error:
            return Result.fail(designation_result)
        designation = designation_result.value

        matches_result = await self.match_learning_paths(
            vision.get("themes", []), designation.life_path_uid if designation else None
        )
        if matches_result.is_error:
            return Result.fail(matches_result)
        matches = matches_result.value

        return Result.ok(
            LifePathRecommendation(
                vision=vision,
                current_path=matches["current"],
                recommendations=matches["others"],
                next_step="Select a Learning Path to designate as your life path",
            )
        )

    async def designate_and_calculate(
        self,
        user_uid: UserUID,
        life_path_uid: str,
    ) -> Result[LifePathDesignation]:
        """
        Complete designation flow: designate LP → calculate alignment.

        Args:
            user_uid: User identifier
            life_path_uid: LP to designate

        Returns:
            Result with designation and initial alignment
        """
        # Step 1: Designate the life path
        designation_result = await self.core.designate_life_path(user_uid, life_path_uid)
        if designation_result.is_error:
            return Result.fail(designation_result)

        designation = designation_result.value
        await self._drop_cached_context(user_uid)

        # Step 2: Build UserContext and calculate initial alignment.
        #
        # Every leg PROPAGATES, the write included. This method is named for both
        # halves of what it does, and returning Result.ok with an empty alignment
        # reported "designated and calculated" when nothing was calculated —
        # while a discarded write result reported it when the score never reached
        # the edge.
        #
        # Step 1's write is durable and idempotent: a step-2 failure leaves the
        # learner designated with no alignment on the edge, and a retry
        # re-designates the same path (keeping its designated_at) and scores it.
        ctx_result = await self._build_context(user_uid)
        if ctx_result.is_error:
            return Result.fail(ctx_result)

        alignment_result = await self.alignment.calculate_alignment(ctx_result.value)
        if alignment_result.is_error:
            return Result.fail(alignment_result)

        alignment_data = alignment_result.value

        # Store the score under the path it was computed for: another request may have
        # moved the designation since step 1, or the path may be gone.
        scored_path_uid = alignment_data.get("life_path_uid")
        if scored_path_uid:
            stored = await self.core.update_alignment_score(
                user_uid=user_uid,
                life_path_uid=scored_path_uid,
                alignment_score=alignment_data.get("alignment_score", 0.0),
                dimension_scores=alignment_data.get("dimensions"),
            )
            if stored.is_error:
                return Result.fail(stored)
            await self._drop_cached_context(user_uid)

        # Step 3: Get initial recommendations
        recommendations_result = await self.intelligence.get_recommendations(
            user_uid, alignment_data
        )
        if recommendations_result.is_error:
            return Result.fail(recommendations_result)

        return Result.ok(
            LifePathDesignation(
                designation={
                    "life_path_uid": designation.life_path_uid,
                    "designated_at": designation.designated_at.isoformat()
                    if designation.designated_at
                    else None,
                    "vision_statement": designation.vision_statement,
                },
                alignment=alignment_data or LifePathAlignmentResult(),
                recommendations=recommendations_result.value,
            )
        )

    async def get_full_status(self, user_uid: UserUID) -> Result[LifePathStatus]:
        """
        Get complete life path status for a user.

        Combines designation, alignment, and recommendations.

        Args:
            user_uid: User identifier

        Returns:
            Result with complete life path status
        """
        # Get designation
        designation_result = await self.core.get_designation(user_uid)
        if designation_result.is_error:
            return Result.fail(designation_result)

        designation = designation_result.value

        if not designation:
            return Result.ok(
                LifePathStatus(
                    has_vision=False,
                    has_designation=False,
                    alignment=None,
                    recommendations=self._get_getting_started_recommendations(),
                    next_step="Express your vision to get started",
                )
            )

        # Get alignment. Both legs PROPAGATE: `alignment=None` alongside
        # `has_designation=True` is a contradictory status that renders as "this
        # learner has a life path and no alignment on it" — indistinguishable
        # from the genuine no-designation case handled above, and produced by a
        # database outage rather than by anything the learner did.
        alignment_data: LifePathAlignmentResult | None = None
        if designation.has_designation:
            ctx_result = await self._build_context(user_uid)
            if ctx_result.is_error:
                return Result.fail(ctx_result)

            alignment_result = await self.alignment.calculate_alignment(ctx_result.value)
            if alignment_result.is_error:
                return Result.fail(alignment_result)
            alignment_data = alignment_result.value

        recommendations_result = await self.intelligence.get_recommendations(
            user_uid, alignment_data
        )
        if recommendations_result.is_error:
            return Result.fail(recommendations_result)

        daily_focus_result = await self.intelligence.get_daily_focus(user_uid, alignment_data)
        if daily_focus_result.is_error:
            return Result.fail(daily_focus_result)

        return Result.ok(
            LifePathStatus(
                has_vision=designation.has_vision,
                has_designation=designation.has_designation,
                vision={
                    "statement": designation.vision_statement,
                    "themes": list(designation.vision_themes),
                    "captured_at": designation.vision_captured_at.isoformat()
                    if designation.vision_captured_at
                    else None,
                }
                if designation.has_vision
                else None,
                designation={
                    "life_path_uid": designation.life_path_uid,
                    "designated_at": designation.designated_at.isoformat()
                    if designation.designated_at
                    else None,
                }
                if designation.has_designation
                else None,
                alignment=alignment_data,
                recommendations=recommendations_result.value,
                daily_focus=daily_focus_result.value,
            )
        )

    async def get_alignment(self, user_uid: UserUID) -> Result[LifePathAlignmentResult]:
        """
        Get alignment data for a user.

        Builds UserContext and delegates to alignment sub-service.

        Args:
            user_uid: User identifier

        Returns:
            Result with alignment analysis
        """
        ctx_result = await self._build_context(user_uid)
        if ctx_result.is_error:
            return Result.fail(ctx_result)

        return await self.alignment.calculate_alignment(ctx_result.value)

    async def _drop_cached_context(self, user_uid: UserUID) -> None:
        """Drop the user's cached context, which holds the life path and its score.

        Called after each of the two writes: the designation stands when the step
        after it is refused, and a context built between the two holds no score.
        """
        if self.user_service:
            await self.user_service.invalidate_context(
                user_uid, reason=InvalidationReason.LIFE_PATH_DESIGNATED, immediate=True
            )

    async def _build_context(self, user_uid: UserUID) -> Result[UserContext]:
        """Build UserContext via user_service."""
        if not self.user_service:
            from core.services.user.unified_user_context import UserContext

            return Result.ok(UserContext(user_uid=user_uid, username=""))
        return await self.user_service.get_user_context(user_uid)

    def _get_getting_started_recommendations(self) -> list[LifePathRecommendationItem]:
        """Get recommendations for users without a vision."""
        return [
            LifePathRecommendationItem(
                type="getting_started",
                priority="high",
                title="Express your vision",
                description="Start by expressing your life vision in your own words.",
                action="Go to /lifepath/vision to capture your vision",
            ),
        ]

    async def check_word_action_alignment(
        self,
        user_uid: UserUID,
        user_context: UserContext,
    ) -> Result[WordActionAlignment]:
        """
        Check alignment between user's stated words and actions.

        This is the core bridge that answers:
        "Are you LIVING what you SAID?"

        Args:
            user_uid: User identifier
            user_context: User's current context

        Returns:
            Result[WordActionAlignment] with gap analysis
        """
        # Get user's vision themes
        designation_result = await self.core.get_designation(user_uid)
        if designation_result.is_error:
            return Result.fail(designation_result)

        designation = designation_result.value
        if not designation or not designation.vision_themes:
            return Result.ok(
                WordActionAlignment(
                    user_uid=user_uid,
                    vision_themes=(),
                    action_themes=(),
                    alignment_score=0.0,
                    insights=("No vision captured yet. Express your vision first.",),
                    recommendations=("Go to /lifepath/vision to capture your vision",),
                )
            )

        # Calculate word-action alignment
        return await self.vision.calculate_word_action_alignment(
            list(designation.vision_themes),
            user_context,
        )

    async def get_alignment_trend_data(
        self, user_uid: UserUID, days: int = 31
    ) -> Result[list[dict[str, Any]]]:
        """Get historical alignment snapshots for trend analysis, newest first."""
        return await self.core.get_alignment_trend_data(user_uid=user_uid, days=days)

    async def get_designated_life_path_uid(self, user_uid: UserUID) -> Result[str | None]:
        """The uid of the path this user designated, or None if they have not.

        The designated uid is NOT readable off a standard ``UserContext``:
        ``life_path_uid`` is populated only by ``build_rich``
        (``UserContextBuilder.build_rich_user_context`` is the sole call site of
        ``populate_life_path``), so a caller using ``get_user_context`` reads
        None for every user and concludes nobody has designated a path — a
        silent zero, since an unset field does not raise.

        Returns the uid alone rather than the designation record: the two
        ``LifePathDesignation`` types in this codebase (the ``query_types``
        TypedDict and the ``lifepath_types`` dataclass) make a designation-shaped
        return ambiguous at a glance, and every caller of this wants the uid.
        """
        designation_result = await self.core.get_designation(user_uid)
        if designation_result.is_error:
            return Result.fail(designation_result)
        designation = designation_result.value
        return Result.ok(designation.life_path_uid if designation else None)

    async def get_life_path_composition(
        self, life_path_uid: str
    ) -> Result[LifePathComposition | None]:
        """The designated path's title and the PathSteps it composes, in order."""
        return await self.core.get_life_path_composition(life_path_uid)
