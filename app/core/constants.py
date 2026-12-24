"""
SKUEL Constants - Single Source of Truth
=========================================

Centralized numeric constants for graph operations, thresholds, and limits.
This module follows the "Dynamic Enum Pattern" philosophy from shared_enums.py
but for numeric constants rather than enumerations.

Core Principle: "Constants define behavior, services consume them"

All hardcoded magic numbers should live here, organized by concern.
When you need to tune a threshold or limit, edit this file once,
and the entire codebase updates.

Last updated: 2026-01-24
"""

from datetime import date, timedelta
from typing import Final

__version__ = "1.0.0"


# ============================================================================
# GRAPH TRAVERSAL DEPTHS
# ============================================================================


class GraphDepth:
    """
    Standard depth values for Neo4j graph traversal.

    Philosophy: Different traversal patterns require different depths.
    - Shallow (depth=1): Direct relationships only
    - Medium (depth=2): Neighborhood context
    - Default (depth=3): Rich bi-directional context (SKUEL standard)
    - Deep (depth=5): Prerequisite chains
    - Maximum (depth=10): Shortest path queries

    See: CLAUDE.md - "Pattern-Based Queries Over Property Queries"
    """

    # Direct relationships only (fast, use sparingly)
    DIRECT: Final = 1

    # Neighborhood context (moderate depth)
    NEIGHBORHOOD: Final = 2

    # Default depth for semantic queries (SKUEL standard)
    DEFAULT: Final = 3

    # Extended context (richer than default, less than full chains)
    EXTENDED: Final = 4

    # Prerequisite chains and learning paths
    PREREQUISITE_CHAIN: Final = 5

    # Maximum depth for shortest path queries
    MAXIMUM: Final = 10

    @classmethod
    def get_description(cls, depth: int) -> str:
        """Get human-readable description of depth level."""
        descriptions = {
            cls.DIRECT: "Direct relationships only (shallow)",
            cls.NEIGHBORHOOD: "Neighborhood context (moderate)",
            cls.DEFAULT: "Rich bi-directional context (default)",
            cls.EXTENDED: "Extended context (richer than default)",
            cls.PREREQUISITE_CHAIN: "Prerequisite chains (deep)",
            cls.MAXIMUM: "Shortest path (maximum allowed)",
        }
        return descriptions.get(depth, f"Custom depth ({depth} hops)")


# ============================================================================
# CONFIDENCE THRESHOLDS
# ============================================================================


class ConfidenceLevel:
    """
    Relationship confidence thresholds (0.0 - 1.0).

    Confidence indicates the strength of a semantic relationship:
    - 0.95: Very high confidence (expert knowledge)
    - 0.9: High confidence (strong connection)
    - 0.85: Good confidence (validated relationship)
    - 0.8: Standard confidence (default minimum)
    - 0.7: Medium confidence (useful but uncertain)
    - 0.6: Low confidence (exploratory)

    Usage: Filter relationships by minimum confidence level.
    """

    # Very high confidence - expert knowledge
    VERY_HIGH: Final = 0.95

    # High confidence - strong connection
    HIGH: Final = 0.9

    # Good confidence - validated relationship
    GOOD: Final = 0.85

    # Standard confidence - default minimum for most queries
    STANDARD: Final = 0.8

    # Medium confidence - useful but uncertain
    MEDIUM: Final = 0.7

    # Low confidence - exploratory relationships
    LOW: Final = 0.6

    # Minimum acceptable confidence for reliable prerequisites
    MIN_RELIABLE: Final = 0.9

    # Default for general relationship queries
    DEFAULT: Final = 0.8

    @classmethod
    def get_label(cls, confidence: float) -> str:
        """Get human-readable label for confidence value."""
        if confidence >= cls.VERY_HIGH:
            return "Very High"
        if confidence >= cls.HIGH:
            return "High"
        if confidence >= cls.GOOD:
            return "Good"
        if confidence >= cls.STANDARD:
            return "Standard"
        if confidence >= cls.MEDIUM:
            return "Medium"
        if confidence >= cls.LOW:
            return "Low"
        return "Very Low"


class KnowledgeLinkConfidence:
    """The confidence at or above which a knowledge link is read.

    ``FLOOR`` is the rich user context's ``min_confidence``: its readers keep an edge
    when ``coalesce(confidence, 1.0) >= $min_confidence``, so an owner's link (no
    confidence) always passes and an inferred one passes at the floor or above.
    Grounding stores the vector similarity as an inferred link's confidence and
    refuses a threshold below the floor (``GroundingConfig``), so a pass never
    writes a link the rich context does not read.

    Not the floor: the ``min_confidence`` of a domain's graph-context reads
    (``get_domain_context_raw`` and the ``*_with_context`` intelligence methods), a
    per-call lens over every edge on a path.
    """

    FLOOR: Final = 0.7


# ============================================================================
# MASTERY THRESHOLDS
# ============================================================================


class MasteryLevel:
    """
    Knowledge mastery thresholds (0.0 - 1.0).

    Mastery indicates how well a user has learned a knowledge unit:
    - 0.9: Expert level - can teach others
    - 0.8: Proficient - comfortable application
    - 0.7: Competent - basic understanding and application
    - 0.5: Beginner - familiar but not confident

    See: CLAUDE.md - "Knowledge Substance Philosophy"
    """

    # Expert level - can teach others
    EXPERT: Final = 0.9

    # Proficient - comfortable application
    PROFICIENT: Final = 0.8

    # Competent - basic understanding (default threshold)
    COMPETENT: Final = 0.7

    # Beginner - familiar but not confident
    BEGINNER: Final = 0.5

    # Default threshold for "mastered" status
    DEFAULT: Final = 0.7

    @classmethod
    def get_label(cls, mastery: float) -> str:
        """Get human-readable label for mastery value."""
        if mastery >= cls.EXPERT:
            return "Expert"
        if mastery >= cls.PROFICIENT:
            return "Proficient"
        if mastery >= cls.COMPETENT:
            return "Competent"
        if mastery >= cls.BEGINNER:
            return "Beginner"
        return "Novice"


# ============================================================================
# PREREQUISITE READINESS
# ============================================================================


class PrerequisiteReadiness:
    """When a thing with prerequisites counts as ready to start.

    A prerequisite is met or it is not: a required Ku by the learner's ``MASTERED``
    edge, a required task by its completion. Readiness is the share of a thing's
    prerequisites that are met. No score on an edge enters either.

    See: core/services/infrastructure/prerequisite_checker.py
    """

    # The share of its prerequisites met at which a task, a goal or an exercise is ready.
    SHARE_MET_WHEN_READY: Final = 0.7


# ============================================================================
# QUERY LIMITS
# ============================================================================


class QueryLimit:
    """
    Standard result set limits for database queries.

    Philosophy: Different UI contexts need different result limits.
    - PREVIEW: Quick previews (5 items)
    - SMALL: Widget displays (10 items)
    - MEDIUM: List pages (20 items)
    - STANDARD: Default pagination (50 items)
    - LARGE: Comprehensive results (100 items)
    - BULK: Bulk operations (1000 items)

    See: CLAUDE.md - "Unified Query Pattern for Meta-Services"
    """

    # Quick previews (dashboard widgets)
    PREVIEW: Final = 5

    # Small lists (sidebar, dropdowns)
    SMALL: Final = 10

    # Medium lists (search results)
    MEDIUM: Final = 20

    # Large lists (full page listings)
    LARGE: Final = 25

    # Default pagination size
    DEFAULT: Final = 50

    # Comprehensive results
    COMPREHENSIVE: Final = 100

    # Bulk operations (use with caution)
    BULK: Final = 1000

    # Maximum allowed (for admin/debug only)
    MAXIMUM: Final = 10000

    @classmethod
    def get_description(cls, limit: int) -> str:
        """Get human-readable description of limit."""
        descriptions = {
            cls.PREVIEW: "Preview (quick glance)",
            cls.SMALL: "Small list (widgets)",
            cls.MEDIUM: "Medium list (search results)",
            cls.LARGE: "Large list (full page)",
            cls.DEFAULT: "Default pagination",
            cls.COMPREHENSIVE: "Comprehensive results",
            cls.BULK: "Bulk operations",
            cls.MAXIMUM: "Maximum (admin only)",
        }
        return descriptions.get(limit, f"Custom limit ({limit} items)")


# ============================================================================
# INTELLIGENCE THRESHOLDS
# ============================================================================


class IntelligenceThreshold:
    """
    AI/ML confidence thresholds for intelligent features.

    Used by: Intelligence services, recommendations, auto-generation
    - AUTO_PUBLISH: Auto-publish threshold (0.8)
    - HIGH_CONFIDENCE: High confidence insights (0.75-0.87)
    - STYLE_MATCHING: Learning style confidence (0.6)
    - CROSS_DOMAIN: Cross-domain relationship threshold (0.6)
    """

    # Auto-publish generated content
    AUTO_PUBLISH: Final = 0.8

    # High confidence insights
    HIGH_CONFIDENCE_MIN: Final = 0.75
    HIGH_CONFIDENCE_MAX: Final = 0.87

    # Learning style matching
    STYLE_CONFIDENCE: Final = 0.6

    # Cross-domain relationships
    CROSS_DOMAIN: Final = 0.6

    # Askesis query-intent classification: minimum AVERAGE cosine similarity to
    # an intent's exemplar set (IntentClassifier). The MEAN aggregation is kept
    # deliberately — on the ratified 45-query labelled set it mis-routes least
    # of the three candidate aggregations at its zero-wrong-activation frontier
    # (baseline 2026-08-31, `./dev eval-intent-classification`). 0.35 sits
    # deliberately ABOVE that frontier (an observed score that drifts run to
    # run) and clears the highest-scoring mis-route by ~0.03 — two orders of
    # magnitude more than the observed re-embedding drift. At the previous
    # value of 0.65 the gate was unreachable and every query classified
    # SPECIFIC; the history and what would move this again are in
    # docs/roadmap/askesis-intent-classification-activation.md § PR-2.
    # Below this, classification returns SPECIFIC. Re-measure before changing;
    # do not re-derive numbers from this comment.
    INTENT_CLASSIFICATION: Final = 0.35

    # Minimum confidence for recommendations
    MIN_RECOMMENDATION: Final = 0.7


class AskesisTokenBudget:
    """
    Character budgets for Askesis LLM context construction.

    Askesis builds context from multiple sources (UserContext, curriculum content,
    activity reports) before sending to the LLM. Without truncation, a rich
    UserContext or a bundle with many PathSteps can exceed the LLM context window
    or waste tokens on low-value content.

    These budgets use characters (~4 chars ≈ 1 token) as a practical proxy.
    Truncation preserves sentence boundaries where possible.
    """

    # Maximum characters for curriculum content injected from PsBundle.
    # ~2500 tokens — enough for 2-3 PathSteps' worth of learning content.
    MAX_CURRICULUM_CHARS: Final = 10000

    # Maximum characters for the full LLM context built by ResponseGenerator.
    # ~3000 tokens — covers UserContext summary + curriculum + activity report.
    MAX_LLM_CONTEXT_CHARS: Final = 12000

    # Maximum characters for the user prompt (curriculum context + question)
    # sent to the LLM in the guided pipeline.
    # ~2500 tokens — curriculum is reference material, not the focus.
    MAX_USER_PROMPT_CURRICULUM_CHARS: Final = 10000


class PromptInput:
    """
    Character bounds on the user-written text an LLM door puts in a prompt.

    A domain ``*AIService`` builds its prompt from an entity's stored fields.
    A request model's ``max_length`` holds only at the doors that validate
    through it; a field written through another door — vault ingestion, a
    template spawn — has no cap at all. So the bound is applied where the text
    enters the prompt (``BaseAIService._bounded``): each field is cut on its
    own, and the instructions that follow it are never the part that is lost.

    The journal, entry, report and DSL doors put whole documents in their
    prompts — a journal note, an entry's content, a conversation so far — and
    bound each one, where it enters the prompt, at ``DOCUMENT_MAX_CHARS``.
    """

    # The most characters of one field that reach a prompt. No Activity request
    # model caps a text field above it, so a field that passed its request
    # model's cap reaches the prompt whole.
    FIELD_MAX_CHARS: Final = 2000

    # The most characters of an assembled prompt `_generate_insight` sends.
    # Above every prompt the domain AI services build from bounded fields, so
    # only a builder that interpolates an unbounded field can reach it — and
    # that call is refused, not cut.
    PROMPT_MAX_CHARS: Final = 20000

    # The most characters of one document that reach a prompt: a journal note,
    # an entry's content or instructions, a transcript, a conversation so far.
    # ~10 000 tokens.
    DOCUMENT_MAX_CHARS: Final = 40000


class AskesisPipelineTimeout:
    """
    Timeout limits for the Askesis RAG pipeline.

    A warm pipeline (cached UserContext + intent + extraction + bundle + LLM)
    completes in ~3-5 seconds. The budget must also cover the FIRST question
    of a process, which pays the one-time costs inside it: the rich UserContext
    build on a cache miss (MEGA-QUERY + ZPD capstone, ~10s on a cold graph)
    and the intent-exemplar embedding load (a few round-trips at
    `EmbeddingFanOut.MAX_IN_FLIGHT` abreast). The timeout prevents unbounded
    hangs from slow Neo4j queries, unresponsive LLM APIs, or network issues —
    it is not a per-stage SLA.
    """

    # Maximum seconds for the complete answer_user_question() pipeline.
    ANSWER_QUESTION_SECONDS: Final = 30

    # Maximum seconds for the complete process_query_with_context() pipeline.
    PROCESS_QUERY_SECONDS: Final = 30


class LLMQuota:
    """
    Per-user daily quota on money-spending AI requests (MEMBER+).

    Caps runaway LLM/Deepgram spend from a single account. Every per-user
    tier-gated paid route records one unit against a per-user sliding
    24-hour window, checked immediately BEFORE its money-spending service
    call (after all validation — a rejected request never burns a unit):
    the 36 AI routes (``_ai_route``), Askesis ask (API + UI submit), the
    exercises AI reviewer (``/api/exercises/report``), every journals AI
    surface, and folder transcription. Affordance-render gates
    (``_caller_ai_enabled``) and admin-only operational tools spend nothing
    per user and are deliberately unmetered. Coarse by design — a unit is
    one REQUEST, not one token or one file; the goal is a cost ceiling, not
    fair metering. REGISTERED users never reach the quota (the subscription
    gate denies them first), so it only meters MEMBER and above.

    The counter lives in the in-memory rate-limit store
    (``adapters/inbound/rate_limit.py``): single-process deployment, so one
    process sees every request; counts reset on deploy/restart — acceptable
    for a coarse daily cost guard.
    """

    # Money-spending AI requests allowed per user per rolling day.
    DAILY_LIMIT: Final = 200

    # Sliding-window width: a rolling 24 hours, not a midnight reset.
    WINDOW_SECONDS: Final = 86_400


class EmbeddingGeometry:
    """
    The frozen embedding/vector-index geometry (ADR-068, frozen by ADR-083).

    1024 dims was chosen so the Neo4j vector indexes are shared by the wired
    OpenAI provider (`text-embedding-3-small` truncated via the API
    `dimensions` param) AND the staged BGE end-state — the index migration
    happens once, not per provider swap. Read by both embedding adapters,
    the bootstrap vector-index sync, and `scripts/create_vector_indexes.py`.

    Changing this is an ADR-level decision, never a local edit: every vector
    index must be recreated (`create_vector_indexes.py --recreate` — Neo4j
    silently ignores wrong-dimension vectors) and the whole corpus re-embedded
    (`EMBEDDING_VERSION` bump + `generate_embeddings_batch.py --stale`).
    """

    # Vector dimension shared by all embedding providers and vector indexes.
    DIMENSION: Final = 1024

    # THE labels that carry a vector index — the one list read by the bootstrap
    # sync (services_bootstrap/compose.py) and by
    # scripts/create_vector_indexes.py.
    #
    # Each member and its readers:
    #   Entity          — the whole-corpus index (every domain node, via
    #                     multi-label); no production read names it today
    #   ContentChunk    — RAG chunk retrieval (SearchRouter, Askesis, the vault draw)
    #   ReferenceChunk  — canon reference-book retrieval, own index, deliberately
    #                     invisible to SearchRouter
    #   Ku / PathStep   — node→node "Related concepts" on the explore detail pages,
    #                     the PathStep similar door, the hub's learning source and
    #                     knowledge grounding (Ku), the SearchRouter hybrid rung
    #   LearningPath    — the SearchRouter hybrid rung's vector half, the
    #                     LearningPath similar door
    #   Task / Goal     — the label-generic semantic / learning-aware rung
    #                     (`SearchRouter._semantic_or_learning_search`), whose
    #                     label is `NeoLabel.from_domain(entity_type)` for whatever
    #                     domain the request scopes to. It runs only under
    #                     `advanced_search` with `enable_learning_aware`, or
    #                     `enable_semantic_boost` plus `context_uids`; no route
    #                     sets either flag.
    #
    # Every member has a decided reader audience (`IndexReadAudience.for_label`),
    # and a domain's label the audience its domain declares — held by
    # tests/unit/services/test_vector_read_audience.py.
    #
    # ⚠ That rung can ask for a label NOT in this tuple — Habit, Choice,
    # Principle, Event, Exercise and RevisedExercise have no per-label index, so
    # for them the read errors and the rung falls through to the domain's text
    # search without saying so. This tuple is what EXISTS, not a set anyone
    # chose; closing the gap is a search-design decision, registered in
    # docs/roadmap/deferred-work.md § Label-Generic Vector Rung Has No Index for
    # Most Domains. Until it is taken, do not narrow this tuple: a label removed
    # here is a rung that silently stops working.
    #
    # Index NAMES need no coordination: creation and query both derive
    # `{label.lower()}_embedding_idx`.
    INDEX_LABELS: Final[tuple[str, ...]] = (
        "Entity",
        "ContentChunk",
        "ReferenceChunk",
        "Ku",
        "PathStep",
        "LearningPath",
        "Task",
        "Goal",
    )


class LLMDefaults:
    """
    Centralized default LLM model identifiers.

    Models, protocols, services, adapters and UI reference these constants
    instead of repeating a vendor model name. The ids are spelled out again
    only where a provider owns them: the routing table
    (``core/services/llm_caller.py``), the picker catalog
    (``core/services/chat/model_selection.py``) and a provider adapter's own
    no-model fallback. ``tests/unit/models/test_model_clarity_invariants.py``
    holds that list and fails on a raw id anywhere else.
    """

    EXERCISE_MODEL: Final = "claude-sonnet-4-6"
    LIGHTWEIGHT_MODEL: Final = "gpt-4o-mini"
    # The model a conversation runs on when none is chosen. An OpenAI model: OpenAI is
    # the one provider FULL-tier bootstrap requires, so it is always reachable. A Claude
    # model is chosen per conversation and is never this default, which an environment
    # with no ANTHROPIC_API_KEY could not serve.
    CHAT_MODEL: Final = "gpt-4o"


class RelationshipFanOut:
    """
    Ceiling on simultaneous per-entity relationship fetches from one caller.

    A domain's ``*Relationships.fetch`` reads one entity's edges with one query
    per relationship kind, all at once — twelve for a Task. A caller that
    fetches for a set of entities through ``gather_bounded``
    (``core/utils/bounded_gather.py``) keeps at most this many entities in
    flight, so the request holds a few dozen of the driver's pooled connections
    (``max_connection_pool_size``, 50 by default) and not the whole pool.
    """

    MAX_ENTITIES_IN_FLIGHT: Final = 3


class EmbeddingFanOut:
    """
    Ceiling on simultaneous single-text embedding requests from one caller.

    Both embedding adapters expose a single-text ``embed()`` and retry a rate
    limit with the same fixed backoff, so an unbounded burst that trips the
    provider's concurrency limit retries in lockstep and can trip it again. A
    caller that fans a set out concurrently keeps at most this many requests in
    flight — enough that a set embeds in a few round-trips, few enough that a
    provider with a modest per-account concurrency limit accepts them all.
    """

    # The width the embedding background worker already fans out at — its
    # per-batch gather is `batch_size` (25) single-text requests abreast.
    MAX_IN_FLIGHT: Final = 25


class QueryProcessorConfidence:
    """
    Confidence scoring for QueryProcessor RAG pipeline responses.

    Confidence is calculated dynamically based on:
    - Base confidence (starting point)
    - Context availability (entities found, relevant context)
    - Citation availability (source and evidence)
    - Entity extraction success

    Philosophy: Confidence reflects how much supporting data was available
    to generate the response, not a measure of correctness.

    January 2026: Added to replace hardcoded 0.85 confidence values.
    """

    # Base confidence when minimal context is available
    BASE: Final = 0.70

    # Bonus when relevant context was retrieved
    CONTEXT_BONUS: Final = 0.10

    # Bonus when citations are included
    CITATION_BONUS: Final = 0.05

    # Bonus when entities were extracted from query
    ENTITY_BONUS: Final = 0.05

    # Maximum confidence cap
    MAX: Final = 0.95

    @classmethod
    def calculate(
        cls,
        has_context: bool = False,
        has_citations: bool = False,
        has_entities: bool = False,
    ) -> float:
        """
        Calculate confidence score based on available factors.

        Args:
            has_context: Whether relevant context was retrieved
            has_citations: Whether citations were included
            has_entities: Whether entities were extracted from query

        Returns:
            Confidence score (0.70 - 0.95)
        """
        confidence = cls.BASE
        if has_context:
            confidence += cls.CONTEXT_BONUS
        if has_citations:
            confidence += cls.CITATION_BONUS
        if has_entities:
            confidence += cls.ENTITY_BONUS
        return min(confidence, cls.MAX)


# ============================================================================
# ANALYSIS PERIODS
# ============================================================================


class AnalysisPeriod:
    """
    Standard time periods for analytics and reporting.

    Philosophy: Consistent period definitions across all analytics.
    """

    # Short-term analysis
    DAILY: Final = "daily"
    WEEKLY: Final = "weekly"

    # Medium-term analysis
    MONTHLY: Final = "monthly"
    QUARTERLY: Final = "quarterly"

    # Long-term analysis
    YEARLY: Final = "yearly"
    ALL_TIME: Final = "all_time"

    # Intelligence-specific periods
    DAYS_30: Final = "30_days"
    DAYS_90: Final = "90_days"
    DAYS_180: Final = "180_days"


# ============================================================================
# COMPLETION VELOCITY WINDOW (cross_domain_analytics_service.py)
# ============================================================================


class CompletionVelocityWindow:
    """The fixed trailing window behind ``completion_velocity``.

    Used by: CrossDomainAnalyticsService.get_productivity_metrics()

    ``completion_velocity`` is a **rate over a fixed recent window**, not a
    lifetime average. It answers "how fast is this user completing tasks *now*",
    which is the only question a velocity figure is ever asked. Divided instead
    by the span from the user's first-ever completion to their most recent one,
    the denominator could only grow, so the metric could only decay, and it would
    degenerate at both edges: a span of zero (one completion, or several on one
    day) reads as either 0.0 or a full week's rate extrapolated from no elapsed
    time at all.

    **The window is inclusive of today and exactly :attr:`DAYS` calendar days
    long**, so :attr:`WEEKS` is an exact divisor rather than an approximation.
    :meth:`start_date`, :meth:`end_date` and :attr:`WEEKS` are defined together
    here precisely so the counted span and the divisor cannot drift apart.
    """

    #: Length of the trailing window, in calendar days ending today (inclusive).
    #: 30 days is long enough to survive a quiet week without reading as a
    #: collapse, and short enough that a change in behaviour shows up inside a
    #: month.
    DAYS: Final = 30

    #: The divisor that turns the window's completion count into tasks/week.
    WEEKS: Final = DAYS / 7

    @staticmethod
    def start_date(today: date) -> date:
        """First day **inside** the window, given today's date.

        Inclusive on both ends: with ``DAYS = 30`` the window covers
        ``today - 29 … today``, which is thirty distinct calendar days. A
        completion dated exactly ``DAYS`` days ago falls just outside.
        """
        return today - timedelta(days=CompletionVelocityWindow.DAYS - 1)

    @staticmethod
    def end_date(today: date) -> date:
        """Last day **inside** the window: today.

        A *trailing* window ends where the present does, so a completion stamped
        with a future date is outside it — for as long as that date is still in
        the future, and no longer.

        Trivial today, and defined here anyway, because a window needs both ends
        stated in one place: the divisor is a constant, so a bound that drifts
        from :meth:`start_date` silently changes what :attr:`WEEKS` divides.
        The upper bound is load-bearing rather than decorative: a
        lower-bound-only predicate counts a future-dated stamp in every window
        from now until the date arrives — a permanent inflation, silently. Both
        task doors refuse a future ``completion_date``, so no new row carries
        one; the bound stands anyway, because a reader does not depend on a
        writer-side invariant for the correctness of its own predicate, and any
        such stamp already in the graph is contained here rather than upstream.
        """
        return today


# ============================================================================
# HABIT CONSISTENCY WINDOW (cross_domain_analytics_service.py)
# ============================================================================


class HabitConsistencyWindow:
    """The fixed trailing window behind ``consistency_score``.

    Used by: CrossDomainAnalyticsService.get_habit_consistency()

    Same shape, same reasoning, and the same repair as
    :class:`CompletionVelocityWindow`. ``consistency_score`` is a **rate over a
    fixed recent window**, not a lifetime average: it answers "how consistently
    is this user keeping their habits *now*". Divided instead by the span between
    the user's first-ever habit completion and their most recent one, it would
    degenerate at three edges: a single completion is a span of zero, which reads
    as no rate at all; several completions on one day extrapolate a full week's
    rate from a zero-length span; and a user who stopped keeps a plausible
    non-zero score forever, because a denominator that can only grow makes a
    metric that can only decay.

    **The window is inclusive of today and exactly :attr:`DAYS` calendar days
    long**, so :attr:`WEEKS` is an exact divisor rather than an approximation.
    :meth:`start_date`, :meth:`end_date` and :attr:`WEEKS` are defined together
    here precisely so the counted span and the divisor cannot drift apart.

    Deliberately its own class rather than a reuse of
    :class:`CompletionVelocityWindow`: the two measure different behaviour on
    different cadences (habits are daily by construction, tasks are lumpy), so
    either window must be retunable without silently moving the other. They
    agree on 30 days today; that agreement is a coincidence of two judgements,
    not a shared constant.

    Thirty days is also the horizon
    ``HabitsProgressService._calculate_consistency_from_completions`` already
    reads habit consistency over, so the app measures one behaviour against one
    span. The two are not the same number and must not be conflated: that one
    is **per habit**, an adherence *ratio* against the habit's own expected
    frequency clamped to 1.0, while this one is **per user**, a *rate* in
    completions per week across every habit they keep.
    """

    #: Length of the trailing window, in calendar days ending today (inclusive).
    #: 30 days spans enough of a habit's cadence to distinguish "kept" from
    #: "lapsed" without letting a single missed week read as a collapse.
    DAYS: Final = 30

    #: The divisor that turns the window's completion count into completions/week.
    WEEKS: Final = DAYS / 7

    @staticmethod
    def start_date(today: date) -> date:
        """First day **inside** the window, given today's date.

        Inclusive on both ends: with ``DAYS = 30`` the window covers
        ``today - 29 … today``, which is thirty distinct calendar days. A
        completion dated exactly ``DAYS`` days ago falls just outside.
        """
        return today - timedelta(days=HabitConsistencyWindow.DAYS - 1)

    @staticmethod
    def end_date(today: date) -> date:
        """Last day **inside** the window: today.

        A *trailing* window ends where the present does, so a completion stamped
        with a future date is outside it — for as long as that date is still in
        the future, and no longer.

        Trivial today, and defined here anyway, for the reason given on
        :meth:`CompletionVelocityWindow.end_date`. It is load-bearing here too:
        ``TrackHabitRequest`` accepts any ISO date with no upper bound, and the
        calendar's day-scoped complete door bounds ``on_date`` to genuine
        occurrence days without bounding it at today, so a future-stamped
        ``:HabitCompletion`` is reachable and would otherwise inflate the score
        every day until its date arrived.
        """
        return today


class HabitAtRisk:
    """When an active habit is at risk — the thresholds of ``habit_at_risk``.

    Used by: ``core.models.habit.adherence.habit_at_risk`` — the one definition
    every at-risk reader calls (the user context, ``/api/habits/analytics``, the
    ZPD knowledge signals).
    """

    #: A measured adherence below this is at risk.
    RATE_THRESHOLD: Final = 0.5

    #: The rate is evidence only once the measured span has asked for at least
    #: this many completions: a daily habit created today reads 0 of 1 and is
    #: not at risk on its first day.
    MIN_EXPECTED: Final = 3


# ============================================================================
# FEEDBACK TIME PERIODS
# ============================================================================


class ReportTimePeriod:
    """
    The TRAILING report windows — tokens and their day counts.

    Half of the report-period vocabulary: ``core/utils/report_periods.py``
    resolves these beside the calendar tokens (``2026-W37``, ``2026-09``), and
    every consumer (UserContextBuilder, ProgressReportGenerator,
    ActivityReportService) goes through that resolver. A token outside the
    vocabulary is a validation failure there — there is no default day count.
    """

    WEEK: Final = "7d"
    TWO_WEEKS: Final = "14d"
    MONTH: Final = "30d"
    QUARTER: Final = "90d"
    DEFAULT: Final = "7d"

    DAYS: Final[dict[str, int]] = {
        "7d": 7,
        "14d": 14,
        "30d": 30,
        "90d": 90,
    }

    # Minimum cooldown between on-demand (user-triggered) report generations.
    # Prevents rapid-fire LLM calls from the /api/reports/progress/generate endpoint.
    MIN_REPORT_COOLDOWN_MINUTES: Final = 60


# ============================================================================
# USAGE EXAMPLES
# ============================================================================

if __name__ == "__main__":
    # Example: Graph traversal depth
    print(f"Default depth: {GraphDepth.DEFAULT}")
    print(f"Description: {GraphDepth.get_description(GraphDepth.DEFAULT)}")

    # Example: Confidence filtering
    print(f"\nStandard confidence: {ConfidenceLevel.STANDARD}")
    print(f"Label: {ConfidenceLevel.get_label(0.85)}")

    # Example: Mastery levels
    print(f"\nDefault mastery: {MasteryLevel.DEFAULT}")
    print(f"Label: {MasteryLevel.get_label(0.75)}")

    # Example: Query limits
    print(f"\nPreview limit: {QueryLimit.PREVIEW}")
    print(f"Description: {QueryLimit.get_description(QueryLimit.PREVIEW)}")


# ============================================================================
# KU NAMESPACES — Controlled vocabulary for atomic Knowledge Unit grouping
# ============================================================================

# ============================================================================
# LEARNING LOOP CONSTANTS (ADR-048)
# ============================================================================


class LearningLoop:
    """
    Constants for the adaptive learning loop (ADR-048).

    Controls exponential moving average (EMA) rates, cold-start thresholds,
    and clamping bounds for per-user learning state persisted on Neo4j nodes.
    """

    # Task duration calibration
    MIN_SAMPLES_TASK_DURATION: Final = 5
    EMA_ALPHA_TASK_DURATION: Final = 0.3
    MAX_DURATION_RATIO: Final = 3.0
    MIN_DURATION_RATIO: Final = 0.2
    DEFAULT_DURATION_RATIO: Final = 1.0
    DEFAULT_COMPLETION_RATE: Final = 0.5

    # Habit scheduling learning
    MIN_SAMPLES_HABIT_SCHEDULING: Final = 7
    EMA_ALPHA_HABIT_TIMING: Final = 0.2

    # Feedback turnaround calibration
    MIN_SAMPLES_FEEDBACK: Final = 3
    EMA_ALPHA_FEEDBACK: Final = 0.3
    FEEDBACK_FAST_RATIO: Final = 0.5  # <50% of EMA = unusually fast
    FEEDBACK_SLOW_RATIO: Final = 2.0  # >200% of EMA = unusually slow
    DEFAULT_FEEDBACK_HOURS: Final = 48.0

    # Submission iteration thresholds
    PERSISTENT_ITERATION_THRESHOLD: Final = 3
    EXTENDED_EFFORT_THRESHOLD: Final = 5


# ============================================================================
# ZPD WEIGHTS (zpd_service.py)
# ============================================================================


class ZPDWeights:
    """
    Weights and thresholds for the Zone of Proximal Development model.

    Organised by computation stage so the model can be tuned in one place
    as SKUEL accumulates real learning-outcome data.

    See: core/services/zpd/zpd_service.py
    See: docs/roadmap/done/zpd-service-architecture.md
    """

    # Minimum KUs in the curriculum graph before ZPD runs. Below this the
    # proximal zone is too sparse to produce meaningful recommendations.
    MIN_KU_THRESHOLD: Final = 3

    # Blocking-gap KUs are always high-priority — they unlock territory.
    UNBLOCK_PRIORITY: Final = 0.9

    # Possible signal types per KU (task / habit / entry / submission).
    # Normalises signal_count -> signal_strength (0.0-1.0).
    SIGNAL_TYPE_COUNT: Final = 4

    # Behavioral readiness when both intelligence services are unavailable.
    BEHAVIORAL_NEUTRAL_DEFAULT: Final = 0.5

    # Learn action: readiness * W + alignment * W + behavioral * W
    LEARN_READINESS: Final = 0.5
    LEARN_ALIGNMENT: Final = 0.3
    LEARN_BEHAVIORAL: Final = 0.2

    # Reinforce action: gap * W + alignment * W + behavioral * W
    REINFORCE_GAP: Final = 0.4
    REINFORCE_ALIGNMENT: Final = 0.3
    REINFORCE_BEHAVIORAL: Final = 0.3

    # ── Behavioral readiness — top-level combine ───────────────────────────
    BEHAVIORAL_CHOICES_WEIGHT: Final = 0.65
    BEHAVIORAL_HABITS_WEIGHT: Final = 0.35

    # ── Behavioral readiness — choices sub-weights ─────────────────────────
    CHOICES_ADHERENCE: Final = 0.35
    CHOICES_CONSISTENCY: Final = 0.35
    CHOICES_QUALITY: Final = 0.20
    CHOICES_CONFLICT_PENALTY_PER: Final = 0.05
    CHOICES_CONFLICT_PENALTY_CAP: Final = 0.25

    # ── Behavioral readiness — habits sub-weights ──────────────────────────
    HABITS_AT_RISK_PENALTY_PER: Final = 0.05
    HABITS_AT_RISK_PENALTY_CAP: Final = 0.20


# ============================================================================
# TASK LEARNING RELEVANCE (LpPosition.assess_task_relevance)
# ============================================================================


class TaskLearningRelevance:
    """How strongly a task serves the learner's learning-path position, 0.0-1.0.

    A task reaches a path only through the knowledge it applies. Its score is
    the strongest match across the active paths, so matching more never scores
    less.

    See: core/models/pathways/lp_position.py
    """

    # The task applies a Ku of a path's current step.
    CURRENT_STEP: Final = 0.5

    # The task applies a Ku of a path's next step to complete.
    NEXT_STEP: Final = 0.4

    # The task applies no Ku of a current or next step, or applies none.
    NO_MATCH: Final = 0.1


# ============================================================================
# NEXT-STEP RANKING (UserContextIntelligence.get_optimal_next_path_steps)
# ============================================================================


class NextStepRanking:
    """What goal alignment adds to a recommended step's ``priority_score``.

    One weight for every candidate source, applied when the caller asks for
    ``consider_goals``.

    See: core/services/user/intelligence/learning_intelligence.py
    """

    # Added per goal the step serves.
    GOAL_WEIGHT_PER_GOAL: Final = 0.1

    # The most goal alignment can add, however many goals the step serves. The
    # weighted score itself stops at 1.0.
    GOAL_WEIGHT_MAX: Final = 0.3


# ============================================================================
# GOAL PROGRESS DASHBOARD (GoalsIntelligenceService.get_goal_progress_dashboard)
# ============================================================================


class GoalDashboard:
    """The thresholds and weights behind the goal progress dashboard's figures.

    See: core/services/goals/dashboard_figures.py
    """

    # A goal with fewer counting contributions than this in its tally reads
    # ``needs_more_tasks``.
    MIN_COUNTING_CONTRIBUTIONS: Final = 3


class HabitEssentialityWeight:
    """How much each ``HabitEssentiality`` tier of a goal's supporting habit weighs.

    The weights of the essentiality-weighted mean adherence the dashboard reports
    as ``habit_contribution``: an essential habit's adherence counts four times an
    optional one's. Read through ``HabitEssentiality.get_weight()``.

    See: core/models/enums/goal_enums.py
    """

    ESSENTIAL: Final = 1.0
    CRITICAL: Final = 0.75
    SUPPORTING: Final = 0.5
    OPTIONAL: Final = 0.25


# ============================================================================
# EXERCISE TIME ESTIMATES (daily planning)
# ============================================================================


class ExerciseTimeEstimate:
    """Default per-exercise time budgets used by DailyPlanningMixin via
    ExerciseService.get_actionable_exercises_for_user /
    get_pending_revisions_for_user.

    Revisions are tighter than fresh submissions because the teacher has
    already narrowed the gap — the student responds to specific feedback
    rather than constructing a full answer from scratch.
    """

    FRESH_SUBMISSION_MINUTES: Final = 60
    REVISION_MINUTES: Final = 45


class LearningTimeEstimate:
    """How long a learning candidate is budgeted when it carries no estimate.

    A path step the user has in progress answers with its own
    ``estimated_time_minutes`` (``UserContext.estimated_minutes``); a Ku has no
    time estimate, so these defaults stand in for it. A next step is a whole
    sitting; a daily-plan learning slot is one session inside a fuller day.
    """

    NEXT_STEP_MINUTES: Final = 60
    DAILY_PLAN_MINUTES: Final = 30


# ============================================================================
# HABIT BLOCK (habit-rhythm arc M3)
# ============================================================================


class HabitBlock:
    """How long a habit's block is DRAWN when the habit itself doesn't say.

    A habit is a fuzzy block — a ``TimeOfDay`` slot plus a duration, never a
    clock appointment (habit-rhythm arc M3). The slot half needs no constant:
    ``TimeOfDay.ANYTIME.get_representative_time()`` is the one fallback hour.
    The duration half does, because ``Habit.duration_minutes`` is optional and
    a chip still has to have an extent.

    Scoped to the calendar's habit chips (``CalendarService._habit_to_calendar_item``).
    Several other habit-duration defaults exist (``EventSchedulingConfig``'s 30 for
    habit→event scheduling, 15 in ``habits_scheduling_service`` and the DSL
    converters); unifying them is a scheduling question, not a rendering one, and
    the habit-rhythm arc's DECLINE list fences the scheduler's knobs off.
    """

    DEFAULT_DURATION_MINUTES: Final = 30


# ============================================================================
# EVENT SPAN (core/models/validation_rules.py — event_span_error)
# ============================================================================


class EventSpan:
    """The bounds on an event's span — ``end_time - start_time`` on its one day.

    Under five minutes is a data-entry slip; over twelve hours belongs in a
    multi-day event or several sessions.
    """

    MIN_MINUTES: Final = 5
    MAX_MINUTES: Final = 720


# ============================================================================
# KNOWLEDGE INTENSITY WEIGHTS (core/ports/knowledge_pattern_protocol.py)
# ============================================================================


class KnowledgeIntensityWeight:
    """
    Per-edge weights for the 0-1 ``knowledge_intensity()`` score.

    Used by: ``compute_knowledge_intensity()`` — the single implementation
    behind every ``KnowledgeLinkedRelationships.knowledge_intensity()``.

    The score saturates at 1.0, so PRIMARY alone tops out at 7 edges.
    """

    PRIMARY: Final = 0.15
    SECONDARY: Final = 0.05


# ============================================================================
# PRIORITY SCORING WEIGHTS (analytics_engine.py)
# ============================================================================


class PriorityScoringWeight:
    """
    Component weights for knowledge-aware task priority scoring.

    Used by: KnowledgeAnalyticsEngine.calculate_knowledge_aware_priority()

    The five component weights must sum to 1.0:
    BASE + KNOWLEDGE + LEARNING + MASTERY + CROSS_DOMAIN = 1.0
    """

    # Component weights (sum to 1.0)
    BASE: Final = 0.3
    KNOWLEDGE: Final = 0.25
    LEARNING: Final = 0.2
    MASTERY: Final = 0.15
    CROSS_DOMAIN: Final = 0.1

    # Priority label → numeric score
    PRIORITY_LEVEL: Final[dict[str, float]] = {
        "LOW": 0.2,
        "MEDIUM": 0.5,
        "HIGH": 1.0,
    }
    DEFAULT_PRIORITY: Final = 0.5


# ============================================================================
# KNOWLEDGE ENHANCEMENT SCORES (analytics_engine.py)
# ============================================================================


class KnowledgeEnhancementScore:
    """
    Scoring constants for knowledge enhancement, mastery progression,
    and urgency calculations.

    Used by: KnowledgeAnalyticsEngine priority sub-calculators
    """

    # Knowledge enhancement potential
    NEW_KNOWLEDGE_POTENTIAL: Final = 0.8
    DEFAULT_ENHANCEMENT: Final = 0.5
    NO_KNOWLEDGE_BASELINE: Final = 0.1

    # Priority boost for knowledge enhancement
    HIGH_PRIORITY_BOOST: Final = 0.2

    # Mastery progression weights
    VELOCITY_WEIGHT: Final = 0.6
    MASTERY_ROOM_WEIGHT: Final = 0.4
    NEW_AREA_PROGRESSION: Final = 0.6
    NO_PROGRESSION_FALLBACK: Final = 0.3

    # Urgency boosts (due date proximity)
    VERY_URGENT_BOOST: Final = 0.15
    URGENT_BOOST: Final = 0.10

    # Next difficulty calculation
    DIFFICULTY_STEP: Final = 0.2
    INITIAL_DIFFICULTY: Final = 0.3


# ============================================================================
# CROSS-DOMAIN IMPACT SCORES (analytics_engine.py)
# ============================================================================


class CrossDomainImpactScore:
    """
    Scoring constants for cross-domain knowledge impact assessment.

    Used by: KnowledgeAnalyticsEngine._calculate_cross_domain_impact_score(),
             learning pattern detection methods,
             CrossDomainQueryService principle-alignment scoring
    """

    # Number of aligned connections (goals + habits) that represents full
    # principle alignment — the divisor in CrossDomainQueryService's
    # alignment score: min(1.0, connection_count / FULL_ALIGNMENT_CONNECTION_COUNT).
    FULL_ALIGNMENT_CONNECTION_COUNT: Final = 5.0

    # Domain count scoring
    SINGLE_DOMAIN_SCORE: Final = 0.2
    PER_DOMAIN_SCORE: Final = 0.2
    MAX_DOMAIN_SCORE: Final = 0.8

    # Pattern alignment
    ALIGNMENT_PER_OVERLAP: Final = 0.2

    # Cross-domain priority and tag boosts
    CROSS_DOMAIN_PRIORITY_BOOST: Final = 0.15
    CROSS_DOMAIN_TAG_BOOST: Final = 0.1

    # Growth indicators for learning patterns
    NEUTRAL_GROWTH: Final = 0.5
    REINFORCEMENT_GROWTH: Final = 0.3
    SPECIALIZATION_GROWTH: Final = 0.7
    BRIDGING_GROWTH: Final = 0.6

    # Specialization detection
    SPECIALIZATION_RATIO_THRESHOLD: Final = 0.3


# ============================================================================
# INSIGHT THRESHOLDS (analytics_engine.py)
# ============================================================================


class InsightThreshold:
    """
    Threshold constants for generating learning insights and rationale.

    Used by: KnowledgeAnalyticsEngine insight generators and priority rationale
    """

    # Learning velocity thresholds
    STRONG_GROWTH: Final = 0.5
    NEGATIVE_GROWTH: Final = -0.2

    # Application effectiveness thresholds
    HIGH_COMPLETION_RATE: Final = 0.8
    HIGH_COMPLEXITY: Final = 0.6

    # Mastery validation thresholds
    STRONG_VALIDATION_RATE: Final = 0.8
    WEAK_VALIDATION_RATE: Final = 0.5

    # Priority rationale thresholds
    HIGH_SCORE: Final = 0.7
    LOW_SCORE: Final = 0.3

    # Learning gap detection
    LEARNING_GAP_DAYS: Final = 7


class DecisionComplexity:
    """
    Cuts on ``Choice.calculate_decision_complexity``, a 0.0-1.0 score (options,
    criteria, stakeholders and constraints each add a capped share).

    Used by: ChoiceEventHandlerService.handle_choice_made — a complex decision made
    with no principle informing it earns the missing-alignment insight — and
    ``metrics_calculators.calculate_decision_metrics`` (the decision-readiness lens).
    """

    COMPLEX: Final = 0.5
    # The decision-readiness lens: how much confidence a decision this complex needs,
    # and whether a complex one with knowledge to consult should gather more first.
    NEEDS_HIGH_CONFIDENCE: Final = 0.7
    NEEDS_LOW_CONFIDENCE: Final = 0.3
    GATHER_MORE_INFO: Final = 0.6


class SatisfactionScale:
    """
    The scale a learner rates how a decided choice turned out on
    (``Choice.satisfaction_score``): whole numbers, lowest to highest.

    ``GOOD`` is the lowest rating that counts as a good outcome. ``SATISFYING_MEAN`` is
    the mean rating at or above which a learner's choices read as satisfying overall,
    halfway between the middle level (3) and ``GOOD``.

    Two rescalings read the scale: ``core.models.choice.choice.outcome_quality`` maps
    ``LOWEST`` to 0.0 and ``HIGHEST`` to 1.0; an average shown as a share of the top
    divides by ``HIGHEST``, so ``LOWEST`` is ``1/HIGHEST``.

    Used by: ``ChoiceEvaluationRequest`` (its bounds), the choice page's outcome form
    (one level per option), the choice card and stats bar, ``outcome_quality``,
    ``PrincipleChoiceOutcomes``, the choices analytics and decision-quality reads.
    ``tests/unit/test_satisfaction_scale_census.py`` fails on a scale number written
    beside a satisfaction reader anywhere else.
    """

    LOWEST: Final = 1
    GOOD: Final = 4
    HIGHEST: Final = 5
    SATISFYING_MEAN: Final = 3.5


class ChoiceReviewLimits:
    """
    What a choice's review log holds (``Choice.reviews``).

    ``NOTE_MAX_LENGTH`` is the longest note a review keeps, in characters after
    trimming: the length the choice page's other free-text fields allow.
    ``MAX_PER_CHOICE`` is the most reviews one choice keeps: the log is one node
    property, written whole on each add and read with every read of the choice.

    Used by: ``ChoiceReviewRequest`` (the note's bounds),
    ``ChoicesCoreService.add_review`` (the count) and the choice page's review
    form (the textarea's ``maxlength``).
    """

    NOTE_MAX_LENGTH: Final = 1000
    MAX_PER_CHOICE: Final = 100


class PrincipleGuidanceThresholds:
    """
    Where ``PrincipleChoiceOutcomes.recommendation`` changes its advice, over the
    choices a principle guided whose outcome is rated.

    ``GOOD_RATE_FLOOR``: below this share of good outcomes, review how the principle is
    applied. ``SATISFACTION_FLOOR``: below this mean satisfaction (a share of the
    scale's top), refine how it is interpreted. ``EXCELLENT``: at or above it on both,
    the guidance is excellent.
    """

    GOOD_RATE_FLOOR: Final = 0.5
    SATISFACTION_FLOOR: Final = 0.6
    EXCELLENT: Final = 0.7


class DualTrackCheckin:
    """
    Constants for dual-track perception-gap check-in persistence (ADR-030).

    Check-ins are an append-only log on the entity's ``dual_track_checkins``
    field. HISTORY_LIMIT caps the retained snapshots so the JSON property does
    not grow unbounded; TREND_WINDOW is how many recent snapshots the per-entity
    card and aggregator inspect when reporting direction-of-travel.
    """

    # Max snapshots retained per entity (oldest dropped on overflow)
    HISTORY_LIMIT: Final = 20

    # Recent snapshots inspected for the simple trend signal
    TREND_WINDOW: Final = 5


# ============================================================================
# INGESTION MASS-DELETION VALVE (ingestion_tracker.py)
# ============================================================================

# Floor for the threshold mass-deletion valve: below this many pending entity/
# edge deletions the valve never fires, so small vaults and small cleanups
# (deleting a handful of files) always propagate without friction.
MASS_DELETION_MIN_COUNT: Final = 10

# Fraction ceiling for the threshold mass-deletion valve: refusing when MORE
# than this share of ALL tracked files under the directory would be deleted in
# one sync — a majority wipe looks like accidental data loss (bulk vault
# deletion, misconfigured root), not authoring. Escape hatch: delete explicitly
# via the ingestion dashboard, or sync in smaller batches.
MASS_DELETION_MAX_FRACTION: Final = 0.5


# ============================================================================
# CANON RETRIEVAL (canon_retrieval_service.py — Phase 3 journaling companion)
# ============================================================================

# How many canon :ReferenceChunk passages to draw into a summoned journal stage.
# Small by design: the passages voice-infuse the LLM's reasoning as system-prompt
# context, they are not a search result set — a handful of the most resonant
# passages is enough to color the response without drowning the entry.
CANON_RETRIEVAL_LIMIT: Final = 4

# Cosine-similarity floor for a passage to count as "resonant" with the entry.
# Deliberately permissive (the journal is associative, not a precision search) —
# below this the passage is noise and is dropped. Tunable once we measure.
CANON_RETRIEVAL_MIN_SCORE: Final = 0.3


# ============================================================================
# LP KNOWLEDGE-SCOPE COMPLEXITY (lp_intelligence_service.analyze_path_knowledge_scope)
# ============================================================================


class LpKnowledgeScopeComplexity:
    """Weights and saturation caps for a learning path's structural complexity.

    Complexity is a v1 STRUCTURAL score — derived only from graph facts we know
    exist (how many KUs the path covers, how deep their prerequisite chains run),
    not from authored difficulty fields (sparsely populated) or an importance
    weighting (deferred to a later arc). It is a blend of two saturating axes:

    - **Breadth** — the count of unique KUs the path teaches. A path covering
      many concepts is broader, hence more complex.
    - **Depth** — the longest REQUIRES_KNOWLEDGE prerequisite chain among those
      KUs. Deeply-dependent knowledge is harder than the same number of
      independent facts.

    Each axis saturates (``min(value / cap, 1.0)``) so a very large path does not
    push the score past 1.0, then the two are combined by the weights below
    (which sum to 1.0). All five numbers are deliberately tunable — measure real
    paths before treating them as anything but a reasonable first cut.
    """

    # A path covering this many unique KUs is treated as maximally broad.
    KU_BREADTH_SATURATION: Final = 30

    # A prerequisite chain this many hops deep is treated as maximally deep.
    PREREQUISITE_DEPTH_SATURATION: Final = 5

    # Blend weights (sum to 1.0) — breadth leads, depth refines.
    BREADTH_WEIGHT: Final = 0.6
    DEPTH_WEIGHT: Final = 0.4


class KnowledgeHealth:
    """Thresholds and weights for the knowledge-subgraph structural-health gauge.

    The Horizon-1 GDS-readiness instrument (ADR-080). Five structural signals are
    each normalized to 0.0-1.0 and blended by the weights below (which sum to 1.0)
    into a composite ``gds_readiness_score``. A graph is deemed GDS-ready once the
    score crosses ``GDS_READY_THRESHOLD`` — the point at which centrality /
    shortest-path / community detection would compute something meaningful.

    Every number here is a deliberate first cut against the 2026-07-22 dev graph
    (121 Kus, avg degree 2.17, 17 orphans, a 9-edge prerequisite DAG, no ORGANIZES
    → score well below the threshold, as intended). Measure a denser corpus before
    treating any of them as settled — the gauge exists precisely to tell us when
    that day arrives.
    """

    # A knowledge subgraph at or above this composite score is treated as dense
    # enough for GDS to say something (the Horizon-2 activation gate, ADR-080).
    GDS_READY_THRESHOLD: Final = 0.6

    # Saturation targets — the value of each raw signal that counts as "fully
    # healthy" (normalized contribution saturates at 1.0 there).
    TARGET_AVG_DEGREE: Final = 6.0  # mean incident edges per Ku
    TARGET_LATERAL_DENSITY: Final = 1.0  # lateral edges per Ku

    # Composite blend weights (sum to 1.0). Connectivity and a real prerequisite
    # DAG lead; ORGANIZES/MOC and lateral refine; orphans penalize.
    WEIGHT_CONNECTIVITY: Final = 0.25  # avg degree vs TARGET_AVG_DEGREE
    WEIGHT_NON_ORPHAN: Final = 0.20  # 1 - orphan_fraction
    WEIGHT_DAG_COVERAGE: Final = 0.25  # fraction of Kus in the prerequisite DAG
    WEIGHT_ORGANIZES_COVERAGE: Final = 0.15  # fraction of Kus under an ORGANIZES edge
    WEIGHT_LATERAL_DENSITY: Final = 0.15  # lateral edges/Ku vs TARGET_LATERAL_DENSITY

    # Authoring-flag trigger thresholds (surface a content-gap flag below these).
    ORPHAN_FLAG_FRACTION: Final = 0.05  # flag when >5% of Kus are orphaned
    MIN_HEALTHY_DAG_COVERAGE: Final = 0.25  # flag a near-empty prerequisite DAG below this
    MIN_HEALTHY_COMPOSITION_COVERAGE: Final = 0.5  # flag under-composed Kus below this
    MIN_HEALTHY_PRACTICE_COVERAGE: Final = 0.5  # flag PathSteps missing exercises below this

    # Safety bound on the prerequisite-DAG depth walk (matches the LP mixin cap).
    PREREQUISITE_DEPTH_CAP: Final = 15


# ============================================================================
# TELEMETRY RETENTION (ADR-080 Horizon 0 — AuraDB Free node-cap safety)
# ============================================================================


class TelemetryRetention:
    """Age windows and batch size for the one-shot telemetry-retention prune.

    AuraDB Free is node-capped, and the unbounded-growth telemetry types dwarf
    the curriculum (AuthEvent/Session run into the thousands while the whole
    knowledge subgraph is ~150 nodes — ADR-080 Horizon 0). ``./dev
    telemetry-retention`` age-prunes them so the graph stays cap-safe. It is a
    deliberate, human-run one-shot (no background loop — the CORE "no background
    workers" guarantee holds).

    Only auto-accreting SYSTEM telemetry is in scope. Saved discussions
    (:ConversationSession) are deliberately NOT pruned — they are explicitly-kept
    user content (ADR-078), and retention must never delete something a user chose
    to keep. ``--days N`` on the CLI overrides every window uniformly; expired
    sessions/reset-tokens are pruned on their own stored ``expires_at`` (not
    age-based, so ``--days`` does not apply to them).
    """

    # Per-type default age windows, in days. A row older than its window is a
    # prune candidate; ``--days N`` overrides all of these to N.
    AUTH_EVENT_DAYS: Final = 90  # security audit trail — 90d covers lockout forensics
    SEARCH_EVENT_DAYS: Final = 90  # discovery-analytics log (matches the 90d gap window)
    INTERACTION_DAYS: Final = 365  # situated learning-loop events feed ZPD/analytics
    VIEWED_DAYS: Final = 365  # stale learner VIEWED edges (last_viewed_at)

    # Batch size for the delete loop. Each batch is its own transaction (the
    # executor auto-commits per query), so a large prune never holds one giant
    # transaction open — safe on a managed instance with a per-tx ceiling.
    BATCH_SIZE: Final = 500


# ============================================================================
# AURADB GRAPH-SIZE CAPS (ADR-080 — production cap evaluation, ruled 2026-07-25)
# ============================================================================


class AuraDBCaps:
    """AuraDB Free graph-size caps and the in-app cap-approach thresholds.

    AuraDB Free rejects writes AT the cap: 200k nodes / 400k relationships
    (Aura FAQ, verified 2026-07-24 — the 50k/175k figures still on the product
    page are the stale 2021 launch limits). Production runs no Prometheus
    (PR #803 posture), so the ``AuraNodeCapApproaching`` /
    ``AuraRelationshipCapApproaching`` alert rules never observe AuraDB — the
    in-app check fed by the 5-min graph-health poller
    (``check_aura_cap_headroom``, ``core/infrastructure/monitoring/``) is the
    evaluator that guards the caps where they bind. Dev keeps the alert rules;
    ``tests/unit/test_metric_reference_drift.py`` pins the WARNING thresholds
    to the alert expressions so the two evaluators never drift.

    Remediation at threshold: ``./dev telemetry-retention``, review growth
    with ``./dev knowledge-health``, consider the invite gate / paid tier.
    """

    NODE_CAP: Final = 200_000
    RELATIONSHIP_CAP: Final = 400_000

    # 80% of cap is the act-now line (same thresholds as the Prometheus alert
    # rules); 95% escalates to ERROR — writes may start failing before the
    # next weekly check. Integer arithmetic: float ratios truncate wrong
    # (int(200_000 * 0.95) == 189_999).
    WARNING_NODES: Final = NODE_CAP * 80 // 100
    WARNING_RELATIONSHIPS: Final = RELATIONSHIP_CAP * 80 // 100
    ERROR_NODES: Final = NODE_CAP * 95 // 100
    ERROR_RELATIONSHIPS: Final = RELATIONSHIP_CAP * 95 // 100


# ============================================================================
# NEO4J STARTUP CONNECT-RETRY (ADR-080 Horizon 0 — paused/waking AuraDB Free)
# ============================================================================


class Neo4jConnectRetry:
    """Bounded exponential-backoff bounds for the initial Neo4j connectivity probe.

    AuraDB Free auto-pauses on inactivity and takes a few seconds to resume on
    the next connection. Without retry, bootstrap would crash with a bare
    ``ServiceUnavailable`` stacktrace the moment it hits a paused instance. The
    startup probe (``Neo4jAdapter.connect``) retries the ``RETURN 1`` check with
    exponential backoff so a waking instance is tolerated; after the bound it
    fails with one clear, actionable error. This is startup-only — deep
    live-request reconnect/circuit-breaker across query sites is deliberately
    deferred (ADR-080 "When to Revisit").

    Defaults: 6 attempts → 5 backoffs of 1+2+4+8+16 = ~31s total patience
    (plus per-attempt probe time) — comfortably longer than a Free-tier resume,
    short enough to fail fast on a genuine misconfiguration. ``MAX_DELAY_SECONDS``
    caps the growth (only reached if ``MAX_ATTEMPTS`` is raised well past 6).
    """

    MAX_ATTEMPTS: Final = 6
    BASE_DELAY_SECONDS: Final = 1.0
    MAX_DELAY_SECONDS: Final = 30.0
