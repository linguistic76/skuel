"""
Query Types - TypedDicts for the rows and results that cross a port
====================================================================

The shapes a ``core/ports`` protocol returns: domain stats, system health, intelligence
outputs, chart configs, and the rows a backend read answers with. A service or route
that reads one gets a checked key set where it would otherwise hold ``dict[str, Any]``.

What is not here
----------------
- **An update value.** An Activity Domain takes its frozen ``*UpdateIntent``; a
  ``BaseService`` that names no intent takes a ``RawChanges`` patch
  (``core/models/update_contracts.py``, ADR-066).
- **A filter.** ``FilterParams`` (``core/models/type_hints.py``) is the filter type.
  ``find_by`` and ``count`` read each key as a field of the model they filter, with an
  optional operator suffix (``due_date__gte``), and skip a key the model lacks;
  ``get_user_entities`` matches each key by equality.

A TypedDict is assignable to neither ``dict[str, Any]`` nor ``FilterParams``, so one
that spells an update or a filter has no signature to be passed to.
``tests/unit/test_ports_declare_no_patch_or_filter_typeddict.py`` holds that.

See Also
--------
    /docs/decisions/ADR-066-typed-update-intents.md - Why an update is an intent
    /docs/patterns/query_architecture.md - The filter grammar
    /core/ports/base_protocols.py - Related TypedDicts
    /adapters/persistence/neo4j/query/cypher/_types.py - Cypher query types
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, NotRequired, Required, TypedDict

# Entity is a runtime import (not TYPE_CHECKING) so reflection on
# SharedWithMeItem — typing.get_type_hints() and PEP 649 lazy evaluation —
# resolves the annotation instead of raising NameError.
from core.models.entity import Entity
from core.models.enums.askesis_enums import RelevanceRing
from core.models.enums.entity_enums import Domain, EntityType
from core.models.enums.learning_enums import (
    AssessmentOutcome,
    KuComplexity,
    RevisionBasis,
    SubstanceBand,
    TurnInRefusal,
)
from core.models.type_hints import Neo4jProperties, UserUID

if TYPE_CHECKING:
    from datetime import date, datetime

    from core.models.choice.choice import Choice
    from core.models.enums import ContextHealthScore
    from core.models.event.event import Event
    from core.models.forms.form_submission import FormSubmission
    from core.models.goal.goal import Goal
    from core.models.habit.habit import Habit
    from core.models.ku.ku import Ku
    from core.models.pathways.learning_path import LearningPath
    from core.models.pathways.path_step import PathStep
    from core.models.principle.principle import Principle
    from core.models.report.entry_report import EntryReport
    from core.models.resource.resource import Resource
    from core.models.task.task import Task

# ============================================================================
# CYPHER QUERY PARAMETERS
# ============================================================================


class CypherParams(TypedDict, total=False):
    """
    Common Cypher query parameters covering ~80% of queries.

    These are the most frequently used parameters across SKUEL's Cypher queries.
    Using this TypedDict provides IDE autocomplete and catches typos at dev time.

    Core Identity Parameters:
        uid: Entity UID (e.g., "task_3f9a0c41d2e87b65", "goal_5d7e1a9c3b2f8064")
        user_uid: User UID (e.g., "user_5f2c8e1a9b3d7046")

    Pagination:
        limit: Maximum results to return
        offset: Skip first N results

    Common Filters:
        title: Entity title (text search target)
        status: Status string (e.g., "active", "completed")
        start_date: ISO date string for range start
        end_date: ISO date string for range end

    Usage:
        params: CypherParams = {"uid": "task_3f9a0c41d2e87b65", "user_uid": "user_5f2c8e1a9b3d7046"}
        await backend.execute_query(cypher, params)
    """

    uid: str
    user_uid: UserUID
    limit: int
    offset: int
    title: str
    status: str
    start_date: str
    end_date: str
    # Additional common parameters
    category: str
    domain: str
    priority: str
    query_text: str


# ============================================================================
# CYPHER QUERY BUILDING TYPES
# ============================================================================


class WhereClauseSpec(TypedDict, total=False):
    """
    Specification for building WHERE clause conditions.

    Used by the cypher/ build_* functions and query builders to construct type-safe
    WHERE clauses.

    Fields:
        property_name: Neo4j property to filter on
        operator: Comparison operator
        value: Value to compare against
        param_name: Override parameter name (default: property_name)

    Usage:
        clause: WhereClauseSpec = {
            "property_name": "status",
            "operator": "=",
            "value": "active",
        }
    """

    property_name: str
    operator: Literal["=", "!=", ">", "<", ">=", "<=", "IN", "CONTAINS", "STARTS WITH", "ENDS WITH"]
    value: str | int | float | bool | list[str] | list[int]
    param_name: str


class OrderBySpec(TypedDict, total=False):
    """
    Specification for ORDER BY clauses.

    Fields:
        field: Property to sort by
        direction: ASC or DESC (default ASC)

    Usage:
        order: OrderBySpec = {
            "field": "created_at",
            "direction": "DESC",
        }
    """

    field: str
    direction: Literal["ASC", "DESC"]


class PaginationSpec(TypedDict, total=False):
    """
    Pagination specification.

    Fields:
        limit: Maximum results (default varies)
        offset: Skip first N results (default 0)
        cursor: Cursor-based pagination token (alternative to offset)

    Usage:
        pagination: PaginationSpec = {"limit": 50, "offset": 100}
    """

    limit: int
    offset: int
    cursor: str


# ============================================================================
# RESPONSE/CONTEXT TYPES
# ============================================================================


class GraphContextResult(TypedDict, total=False):
    """
    Result structure for cross-domain graph context queries.

    Used by `*_cross_domain_context` methods to return type-safe results.

    Entity Data:
        uid: Entity UID
        entity_type: Domain type (task, goal, etc.)
        title: Entity title
        status: Current status

    Related Entities (UIDs or summary objects):
        goals: Related goal UIDs
        tasks: Related task UIDs
        knowledge: Related KU UIDs
        habits: Related habit UIDs
        principles: Related principle UIDs

    Metadata:
        traversal_depth: How deep the graph was traversed
        total_relationships: Count of all relationships found

    Usage:
        context: GraphContextResult = await service.get_cross_domain_context(uid)
        goals = context.get("goals", [])
    """

    uid: str
    entity_type: str
    title: str
    status: str
    goals: list[str]
    tasks: list[str]
    knowledge: list[str]
    habits: list[str]
    principles: list[str]
    events: list[str]
    choices: list[str]
    traversal_depth: int
    total_relationships: int


class WorkloadWarning(TypedDict):
    """Workload capacity warning entry.

    Producer: ``UserContext.get_capacity_warnings`` (reads the
    builder-computed ``current_workload_score``). ``items_left_today`` is the
    count the score was derived from (``UserContext.items_left_today``).
    """

    level: Literal["high", "at_capacity"]
    score: float
    items_left_today: int
    message: str


class OverdueTasksWarning(TypedDict):
    """Overdue-backlog warning entry.

    Producer: ``UserContext.get_capacity_warnings`` (from ``overdue_task_uids``).
    """

    count: int
    message: str


class CapacityWarnings(TypedDict, total=False):
    """Advisory capacity warnings for surfaces that offer NEW work.

    Empty dict = no concerns. Producer: ``UserContext.get_capacity_warnings``;
    consumers: ``SearchResponse.capacity_warnings`` (wire field) and the
    /search advisory banner (``_render_capacity_banner``).
    """

    workload: WorkloadWarning
    overdue_tasks: OverdueTasksWarning


class TagFrequency(TypedDict):
    """One tag of a search surface's vocabulary with its usage count.

    The typed record `SearchRouter.tag_frequencies` emits after merging the
    per-domain `tag_frequencies` counts across the scope it was ASKED for,
    ordered most-used first. Powers the frequency-ranked /explore/library tag
    chips (the merged curriculum pair, corpus-wide); the alphabetical /search
    dropdown derives from the same list via `SearchRouter.list_tags`, at that
    page's full result scope and per-user scoped for its OWNER_ONLY domains.

    ⚠ A PUBLIC domain's count is corpus-wide while an OWNER_ONLY domain's is
    one user's, so a mixed-scope merge ranks two populations together — see
    `SearchRouter.tag_frequencies`.
    """

    tag: str
    count: int


class NousSubtopicPair(TypedDict):
    """A single (NOUS topic, sub-topic) co-occurrence pair.

    The typed record each curriculum domain contributes from its own label
    (`KuSearchService`/`PsSearchService.nous_subtopic_pairs`), which
    `SearchRouter.nous_subtopic_map` merges into the dependent /search dropdown's
    vocabulary. Both fields are always present strings (narrowed from the raw
    Neo4j property union at the domain boundary).
    """

    nous: str
    subtopic: str


def to_nous_subtopic_pairs(records: list[Neo4jProperties]) -> list[NousSubtopicPair]:
    """Narrow raw Neo4j `(nous, subtopic)` rows to typed `NousSubtopicPair`s.

    The domain-boundary converter for both `KuSearchService` and
    `PsSearchService.nous_subtopic_pairs`: it drops any row whose `nous` or
    `subtopic` is missing or non-string, so only well-formed pairs reach the
    router merge (no arbitrary record shapes flow into the UI vocabulary).
    """
    pairs: list[NousSubtopicPair] = []
    for record in records:
        nous = record.get("nous")
        subtopic = record.get("subtopic")
        if isinstance(nous, str) and isinstance(subtopic, str):
            pairs.append(NousSubtopicPair(nous=nous, subtopic=subtopic))
    return pairs


class SearchEventProps(TypedDict):
    """Write-side properties for one :SearchEvent node.

    Built by ``SearchEventRecorder`` from a ``search.executed`` event and
    persisted verbatim by ``SearchEventBackend.record_search_event``.
    ``created_at`` is an isoformat string — the backend stores it as a native
    Neo4j datetime via ``datetime($created_at)`` (the writer decides storage
    type; the gap reader returns it back as ``toString(...)``).
    """

    uid: str
    query_text: str
    query_normalized: str
    user_uid: str | None
    entry_point: str
    domains: list[str]
    filters_json: str
    result_count: int
    zero_results: bool
    semantic_boost: bool
    created_at: str


class SearchGapRow(TypedDict):
    """One aggregated content-gap row from ``SearchEventBackend.get_search_gaps``.

    Groups :SearchEvent nodes by ``query_normalized`` over the low/zero-result
    window — the content-authoring queue ("what did people search and not find").
    """

    query: str
    searches: int
    zero_count: int
    avg_results: float
    last_seen: str
    entry_points: list[str]


# ---------------------------------------------------------------------------
# /admin/analytics — accounts, presence, and the page's payload
# ---------------------------------------------------------------------------


class RoleCounts(TypedDict):
    """Accounts by role, from ``AdminStatsService.get_user_role_counts``."""

    total: int
    admins: int
    teachers: int
    members: int
    registered: int


class ActivityTotals(TypedDict):
    """Every task, habit and goal on the graph, in any status, of any age."""

    tasks: int
    habits: int
    goals: int


@dataclass(frozen=True, slots=True)
class AccountMonthRow:
    """Accounts created in one UTC month; ``month`` is None for an account with no creation stamp."""

    month: str | None
    new_accounts: int
    deactivated: int


@dataclass(frozen=True, slots=True)
class PresenceMonthRow:
    """Users present in one UTC month, and how many of them were present the month after.

    ``days_active`` is the month's days active summed over its present users.
    """

    month: str
    present: int
    returned: int
    days_active: int


@dataclass(frozen=True, slots=True)
class GrowthMonth:
    """One month of the growth table.

    ``change`` is this month's new accounts less the month before's; ``total``
    is every account created up to the month's end, deactivated ones included.
    """

    month: str
    new_accounts: int
    change: int
    total: int


@dataclass(frozen=True, slots=True)
class GrowthReport:
    """Accounts over the trailing months, oldest month first; the last is the current one.

    A deactivated account stays counted in the month it signed up in and in
    every total; an erased one is on the graph no longer and is in none.
    """

    total_accounts: int
    deactivated_accounts: int
    months: tuple[GrowthMonth, ...]

    @property
    def accounts_not_deactivated(self) -> int:
        return self.total_accounts - self.deactivated_accounts

    @property
    def new_this_month(self) -> int:
        return self.months[-1].new_accounts if self.months else 0

    @property
    def change_this_month(self) -> int:
        return self.months[-1].change if self.months else 0


@dataclass(frozen=True, slots=True)
class RetentionMonth:
    """One month of the retention table.

    ``returned`` is how many of the month's present users were present the
    month after: None while that month has not begun, and a count so far while
    it is the current month (``next_month_in_progress``).

    ``days_active`` is the month's days active summed over its present users:
    the UTC days each signed in or had a session make a request. In a month
    marked ``days_active_is_floor`` only some of those days were counted, so
    the figure is a lower bound.
    """

    month: str
    present: int
    returned: int | None
    next_month_in_progress: bool
    days_active: int
    days_active_is_floor: bool

    @property
    def mean_days_active(self) -> float | None:
        """Days active per present user; None with no one present."""
        if self.present == 0:
            return None
        return self.days_active / self.present

    @property
    def rate(self) -> float | None:
        """The share that returned, 0.0 to 1.0; None with no one present or no month after yet."""
        if self.returned is None or self.present == 0:
            return None
        return self.returned / self.present


@dataclass(frozen=True, slots=True)
class RetentionReport:
    """Presence over the trailing months, oldest month first; the last is the current one."""

    months: tuple[RetentionMonth, ...]

    @property
    def present_this_month(self) -> int:
        return self.months[-1].present if self.months else 0


@dataclass(frozen=True, slots=True)
class AdminAnalyticsData:
    """What ``/admin/analytics`` renders. A field is None when its read failed.

    None is not zero: each card shows its own error for a failed read.
    """

    growth: GrowthReport | None
    retention: RetentionReport | None
    roles: RoleCounts | None
    activity: ActivityTotals | None
    search_gaps: tuple[SearchGapRow, ...] | None
    search_event_total: int | None


def _numeric_or_zero(value: object) -> float:
    """Narrow a raw Neo4j property to a number, defaulting non-numerics to 0."""
    return float(value) if isinstance(value, (int, float)) else 0.0


def to_search_gap_rows(records: list[Neo4jProperties]) -> list[SearchGapRow]:
    """Narrow raw Neo4j gap-aggregation rows to typed ``SearchGapRow``s.

    The domain-boundary converter for ``SearchEventBackend.get_search_gaps`` —
    numeric properties are isinstance-narrowed before casting and rows missing
    a query key are dropped, so only well-formed gap rows reach the admin
    surface.
    """
    rows: list[SearchGapRow] = []
    for record in records:
        query = record.get("query")
        if not isinstance(query, str):
            continue
        raw_entry_points = record.get("entry_points") or []
        entry_points = (
            [str(ep) for ep in raw_entry_points] if isinstance(raw_entry_points, list) else []
        )
        rows.append(
            SearchGapRow(
                query=query,
                searches=int(_numeric_or_zero(record.get("searches"))),
                zero_count=int(_numeric_or_zero(record.get("zero_count"))),
                avg_results=_numeric_or_zero(record.get("avg_results")),
                last_seen=str(record.get("last_seen") or ""),
                entry_points=entry_points,
            )
        )
    return rows


class KuEmbeddingRow(TypedDict):
    """One Ku with its stored entity embedding, for in-process pair scoring.

    Read by ``PrereqCandidateBackend.get_kus_with_embeddings`` — the candidate
    stage of prerequisite-edge suggestions computes pairwise cosine over these
    rows in Python (121 Kus ⇒ trivial), so no vector index round-trips are
    needed. ``summary`` coalesces ``summary``/``description`` for LLM-judge
    context.
    """

    uid: str
    title: str
    summary: str
    embedding: list[float]


class KuEdgeRow(TypedDict):
    """One directed Ku→Ku relationship (any type), as stored in the graph.

    Read by ``PrereqCandidateBackend.get_ku_ku_edges`` — candidate generation
    excludes pairs already connected by ANY authored Ku↔Ku edge (checked both
    directions) and pairs transitively covered by a directed path.
    """

    from_uid: str
    to_uid: str
    rel_type: str


def to_ku_embedding_rows(records: list[Neo4jProperties]) -> list[KuEmbeddingRow]:
    """Narrow raw Neo4j Ku rows to typed ``KuEmbeddingRow``s (malformed rows dropped)."""
    rows: list[KuEmbeddingRow] = []
    for record in records:
        uid = record.get("uid")
        embedding = record.get("embedding")
        if not isinstance(uid, str) or not isinstance(embedding, list) or not embedding:
            continue
        rows.append(
            KuEmbeddingRow(
                uid=uid,
                title=str(record.get("title") or uid),
                summary=str(record.get("summary") or ""),
                embedding=[float(v) for v in embedding],
            )
        )
    return rows


def to_ku_edge_rows(records: list[Neo4jProperties]) -> list[KuEdgeRow]:
    """Narrow raw Neo4j Ku→Ku edge rows to typed ``KuEdgeRow``s (malformed rows dropped)."""
    rows: list[KuEdgeRow] = []
    for record in records:
        from_uid = record.get("from_uid")
        to_uid = record.get("to_uid")
        if not isinstance(from_uid, str) or not isinstance(to_uid, str):
            continue
        rows.append(
            KuEdgeRow(from_uid=from_uid, to_uid=to_uid, rel_type=str(record.get("rel_type") or ""))
        )
    return rows


class GroundingSourceRow(TypedDict):
    """One entity awaiting a Ku-grounding pass: a UserEntry on a grounded pipeline, or a Task.

    Read by a grounding backend's ``get_pending`` (``KnowledgeGroundingBackend``) —
    the candidate stage queries the Ku vector index with the entity's stored
    embedding. ``content`` is the text the judge reads: an entry's body, a task's
    description. ``applied_ku_uids`` (existing APPLIES_KNOWLEDGE targets) and
    ``rejected_ku_uids`` (user-removed inferred links) are carried so the service
    never re-writes an existing edge, never re-publishes its substance event, and
    never re-infers a link the user deliberately removed.
    """

    uid: str
    user_uid: str
    title: str
    content: str
    embedding: list[float]
    embedding_text_hash: str
    applied_ku_uids: list[str]
    rejected_ku_uids: list[str]


class GroundingRemovedPayload(TypedDict):
    """What a grounding removal door answers once it removed an inferred link.

    The body of ``POST /api/user-entries/grounding/remove`` and
    ``POST /api/tasks/grounding/remove``: the entity, the Ku, and ``removed``.
    """

    uid: str
    ku_uid: str
    removed: bool


class FocusState(TypedDict):
    """Where one of a user's own tasks or goals stands with their focus.

    The read behind the focus section of a task's and a goal's page, and the body
    the focus doors answer (``POST /api/tasks/{uid}/focus`` and its siblings).

    ``status``: the stored status, ``None`` when the node holds none (a vault file
    whose ``status:`` line is empty). ``eligible``: the status is one a focus may
    hold (an open task, an active goal). ``is_focus``: it is eligible and the
    user's focus of its kind.
    ``other_uid`` / ``other_title``: the user's focus of that kind when it is a
    different, eligible thing; both ``None`` otherwise.
    """

    uid: str
    status: str | None
    eligible: bool
    is_focus: bool
    other_uid: str | None
    other_title: str | None


class GroundingRemovalRow(TypedDict):
    """Provenance of one removed inferred ``APPLIES_KNOWLEDGE`` edge, from an entry or a task.

    Returned by a grounding backend's ``remove_grounded_edge`` so removals can
    be logged as threshold-calibration data (Mike's ruling 2026-07-11: the
    user is editor, not approver — removals teach us where the knob is wrong).
    """

    ku_uid: str
    confidence: float | None


class AppliedKnowledgeWriteRow(TypedDict):
    """What one explicit ``(entry)-[:APPLIES_KNOWLEDGE]->(knowledge)`` write found.

    Returned by ``UserEntryBackend.write_applied_knowledge``. ``created`` is
    decided by the write itself, under the entry's write-lock, so a concurrent
    writer of the same pair cannot make both report a new edge. ``was_removed``
    says the owner once removed a link to this knowledge from this entry
    (``grounding_rejected_ku_uids``) — the pair was linked, and credited, before.
    """

    created: bool
    was_removed: bool


class KnowledgeChip(TypedDict):
    """One ``(entry)-[:APPLIES_KNOWLEDGE]->(knowledge)`` link, shown as a chip.

    The far end is a published Ku or PathStep (``entity_type`` says which).
    ``inferred``/``confidence`` are set on a link the grounding pass inferred;
    a link the owner named with ``@ku`` carries neither (None).
    """

    uid: str
    title: str | None
    entity_type: EntityType
    confidence: float | None
    inferred: bool | None


class KnowledgeEntryGroundingRow(TypedDict):
    """One ``/submissions/knowledge`` row: a knowledge entry + its chips.

    Read by ``_UserEntryContentMixin.get_knowledge_entries_with_grounding``;
    ``created_at`` is stringified at the persistence boundary (the renderer's
    date formatter accepts isoformat text).
    """

    uid: str
    title: str | None
    created_at: str | None
    chips: list[KnowledgeChip]


def to_knowledge_chips(
    raw_chips: object,
) -> list[KnowledgeChip]:
    """Narrow a collected chip list (``uid``/``title``/``entity_type``/``confidence``/
    ``inferred`` maps) to typed chips; a chip without a uid or a known type is dropped."""
    chips: list[KnowledgeChip] = []
    if not isinstance(raw_chips, list):
        return chips
    for chip in raw_chips:
        if not isinstance(chip, dict):
            continue
        uid = chip.get("uid")
        entity_type = EntityType.from_string(str(chip.get("entity_type") or ""))
        if not isinstance(uid, str) or not uid or entity_type is None:
            continue
        title = chip.get("title")
        confidence = chip.get("confidence")
        inferred = chip.get("inferred")
        chips.append(
            KnowledgeChip(
                uid=uid,
                title=str(title) if title is not None else None,
                entity_type=entity_type,
                confidence=float(confidence) if isinstance(confidence, (int, float)) else None,
                inferred=bool(inferred) if inferred is not None else None,
            )
        )
    return chips


def to_knowledge_entry_grounding_rows(
    records: list[
        dict[str, Any]
    ],  # boundary: neo4j-projection — nested collect() map exceeds Neo4jProperties
) -> list[KnowledgeEntryGroundingRow]:
    """Narrow raw grounding-list rows to typed rows (uid-less rows dropped)."""
    rows: list[KnowledgeEntryGroundingRow] = []
    for record in records:
        uid = record.get("uid")
        if not isinstance(uid, str) or not uid:
            continue
        title = record.get("title")
        created_at = record.get("created_at")
        rows.append(
            KnowledgeEntryGroundingRow(
                uid=uid,
                title=str(title) if title is not None else None,
                created_at=str(created_at) if created_at is not None else None,
                chips=to_knowledge_chips(record.get("chips")),
            )
        )
    return rows


def to_grounding_source_rows(records: list[Neo4jProperties]) -> list[GroundingSourceRow]:
    """Narrow raw pending rows to typed ``GroundingSourceRow``s (malformed rows dropped)."""
    rows: list[GroundingSourceRow] = []
    for record in records:
        uid = record.get("uid")
        user_uid = record.get("user_uid")
        embedding = record.get("embedding")
        if (
            not isinstance(uid, str)
            or not isinstance(user_uid, str)
            or not isinstance(embedding, list)
            or not embedding
        ):
            continue
        applied = record.get("applied_ku_uids")
        rejected = record.get("rejected_ku_uids")
        rows.append(
            GroundingSourceRow(
                uid=uid,
                user_uid=user_uid,
                title=str(record.get("title") or uid),
                content=str(record.get("content") or ""),
                embedding=[float(v) for v in embedding],
                embedding_text_hash=str(record.get("embedding_text_hash") or ""),
                applied_ku_uids=[str(k) for k in applied] if isinstance(applied, list) else [],
                rejected_ku_uids=[str(k) for k in rejected] if isinstance(rejected, list) else [],
            )
        )
    return rows


class PrerequisiteChainRow(TypedDict):
    """Backend projection for one node in the prerequisite chain.

    Projected fields (not a full domain model), so heterogeneous prerequisite
    types — Ku and PathStep alike — return uniformly. Emitted by
    ``UniversalNeo4jBackend.prerequisite_chain_with_distance``.

    Fields:
        uid: Prerequisite entity UID
        title: Display title
        domain: Stored domain value (empty string if unset)
        entity_type: Stored entity_type value (e.g. "ku", "path_step")
        distance: Minimum hop distance from the target (≥1; nearest-first)
    """

    uid: str
    title: str
    domain: str
    entity_type: str
    distance: int


class PrerequisiteChainNode(TypedDict):
    """One prerequisite in a flat, distance-annotated chain (API response).

    Emitted by the ``/api/path-steps/prerequisites`` chain read: a
    :class:`PrerequisiteChainRow` plus the caller's mastery annotation.

    Fields:
        uid: Prerequisite entity UID
        title: Display title
        domain: Domain/category label (empty string if unset)
        entity_type: Stored entity_type value ("ku" vs "path_step" lets a
            consumer distinguish a knowledge prerequisite from a step one)
        distance: Minimum hop distance from the target (≥1; nearest-first)
        is_mastered: Whether the requesting user has mastered this node
    """

    uid: str
    title: str
    domain: str
    entity_type: str
    distance: int
    is_mastered: bool


class PrerequisiteChainData(TypedDict):
    """Flat, distance-annotated prerequisite chain for a path step.

    The transitive rebuild of the former GraphQL ``prerequisite_chain`` tree:
    one variable-length traversal (spanning REQUIRES_STEP + REQUIRES_KNOWLEDGE),
    min-distance deduped so totals never double-count a diamond dependency.
    Mastery is annotated for the requesting user only.

    Fields:
        step_uid: The target path step
        depth: Traversal depth actually used (clamped 1-10)
        prerequisites: Chain nodes, nearest-first
        total_prerequisites: Count of distinct published prerequisites; a draft, and
            anything reached only through one, is not counted
        prerequisites_mastered: How many the user has mastered
        unmet_count: total_prerequisites - prerequisites_mastered. Unmet means not
            mastered: a prerequisite the reader only marked as read is still unmet,
            and the PathStep page shows it as Blocked
        has_prerequisites: Whether any prerequisites exist
    """

    step_uid: str
    depth: int
    prerequisites: list[PrerequisiteChainNode]
    total_prerequisites: int
    prerequisites_mastered: int
    unmet_count: int
    has_prerequisites: bool


class IntelligenceResult(TypedDict, total=False):
    """
    Result structure for intelligence/analytics operations.

    Used by `*IntelligenceService` methods for comprehensive analytics.

    Scores:
        alignment_score: How well aligned (0.0-1.0)
        readiness_score: How ready to proceed (0.0-1.0)
        priority_score: Computed priority (0.0-1.0)
        confidence: Confidence in the analysis (0.0-1.0)

    Recommendations:
        recommended_actions: List of suggested next actions
        blocking_factors: What's preventing progress
        opportunities: Identified opportunities

    Analysis:
        insights: Key insights from analysis
        trends: Trend data over time
        comparisons: Comparisons to benchmarks/averages

    Usage:
        intel: IntelligenceResult = await service.analyze(uid)
        if intel.get("readiness_score", 0) > 0.8:
            # Ready to proceed
    """

    alignment_score: float
    readiness_score: float
    priority_score: float
    confidence: float
    recommended_actions: list[str]
    blocking_factors: list[str]
    opportunities: list[str]
    insights: list[str]
    trends: dict[str, list[float]]
    comparisons: dict[str, float]


# ============================================================================
# USER CONTEXT SERVICE RESPONSE TYPES
# ============================================================================


class DashboardTasksOverview(TypedDict, total=False):
    """
    Task statistics for context dashboard.

    Fields:
        active_count: Number of active tasks
        overdue_count: Number of overdue tasks
        today_count: Tasks due today
        current_focus: Current task focus UID
        blocked_count: Number of blocked tasks
    """

    active_count: int
    overdue_count: int
    today_count: int
    current_focus: str
    blocked_count: int


class DashboardGoalsOverview(TypedDict, total=False):
    """
    Goal categorization for context dashboard.

    Fields:
        active_count: Number of active goals
        primary_focus: Primary goal focus UID
        learning_goals: Count of learning-oriented goals
        outcome_goals: Count of outcome-oriented goals
        process_goals: Count of process-oriented goals
    """

    active_count: int
    primary_focus: str
    learning_goals: int
    outcome_goals: int
    process_goals: int


class DashboardHabitsOverview(TypedDict, total=False):
    """
    Habit health metrics for context dashboard.

    Fields:
        active_count: Number of active habits
        at_risk_count: Habits needing attention
        keystone_count: Keystone habits count
        daily_count: Daily habits count
        weekly_count: Weekly habits count
    """

    active_count: int
    at_risk_count: int
    keystone_count: int
    daily_count: int
    weekly_count: int


class DashboardEventsOverview(TypedDict, total=False):
    """
    Event counts for context dashboard.

    Fields:
        today_count: Events happening today
        upcoming_count: Upcoming events
        recurring_count: Recurring events
        missed_count: Missed events
    """

    today_count: int
    upcoming_count: int
    recurring_count: int
    missed_count: int


class DashboardLearningOverview(TypedDict, total=False):
    """
    Learning path info for context dashboard.

    Fields:
        current_path: Current learning path UID
        life_path: Life path UID
        life_path_alignment: Alignment score (0.0-1.0)
        mastered_knowledge_count: Number of mastered KUs
        ready_to_learn_count: Number of ready-to-learn KUs
    """

    current_path: str
    life_path: str
    life_path_alignment: float
    mastered_knowledge_count: int
    ready_to_learn_count: int


class DashboardCapacityInfo(TypedDict, total=False):
    """
    Workload data for context dashboard.

    Fields:
        available_minutes_daily: Available time in minutes per day
        current_workload: Workload score
        preferred_time: Preferred time string
    """

    available_minutes_daily: int
    current_workload: float
    preferred_time: str


class PathStepPrediction(TypedDict, total=False):
    """
    Single prediction item for path steps.

    Fields:
        ku_uid: Knowledge unit UID
        title: KU title
        priority_score: Priority score (0.0-1.0)
        estimated_time_minutes: Estimated completion time
    """

    ku_uid: str
    title: str
    priority_score: float
    estimated_time_minutes: int


class PredictionsData(TypedDict, total=False):
    """
    Wrapper for predictions list.

    Fields:
        next_path_steps: List of predicted path steps
    """

    next_path_steps: list[PathStepPrediction]


class ContextAlert(TypedDict, total=False):
    """
    Alert/warning structure for context summary.

    Fields:
        type: Alert type (e.g., "overdue_tasks", "at_risk_habits")
        severity: Severity level ("high", "medium", "low")
        message: Human-readable alert message
        item_count: Number of items involved
    """

    type: str
    severity: str
    message: str
    item_count: int


class TopPriorities(TypedDict, total=False):
    """
    Top focus items for context summary.

    Fields:
        task_focus: Current task focus UID
        goal_focus: Primary goal focus UID
        overdue_tasks: List of overdue task UIDs (top 3)
        at_risk_habits: List of at-risk habit UIDs (top 3)
    """

    task_focus: str
    goal_focus: str
    overdue_tasks: list[str]
    at_risk_habits: list[str]


class KeyMetrics(TypedDict, total=False):
    """
    Performance metrics for context summary.

    Fields:
        active_items: Total active items count
        completion_rate: Completion rate (0.0-1.0)
        learning_progress: Learning progress score
    """

    active_items: int
    completion_rate: float
    learning_progress: float


class ContextInsights(TypedDict, total=False):
    """
    Intelligence insights for context summary.

    Fields:
        ready_to_learn_count: Number of ready-to-learn KUs
        blocked_items_count: Number of blocked items
        capacity_utilization: Capacity utilization score (0.0-1.0)
    """

    ready_to_learn_count: int
    blocked_items_count: int
    capacity_utilization: float


class ContextDashboard(TypedDict, total=False):
    """
    Dashboard response from UserContextService.get_context_dashboard().

    Comprehensive dashboard with current state across all domains,
    learning recommendations, task priorities, habit health, goal progress,
    and optional predictions.

    Core Fields:
        user_uid: User identifier
        context_version: Context version label (semver string, e.g. "3.0")
        last_refresh: ISO timestamp of last refresh
        time_window: Time window for analytics (e.g., "7d", "30d")

    Domain Overviews:
        tasks: Task statistics overview
        goals: Goal categorization overview
        habits: Habit health metrics
        events: Event counts
        learning: Learning path info

    Capacity:
        capacity: Workload data

    Optional:
        predictions: Predictive insights (when include_predictions=True)

    Usage:
        dashboard: ContextDashboard = await service.get_context_dashboard(user_uid)
        tasks_info = dashboard.get("tasks", {})
        active_count = tasks_info.get("active_count", 0)
    """

    user_uid: UserUID
    context_version: str
    last_refresh: str
    time_window: str
    tasks: DashboardTasksOverview
    goals: DashboardGoalsOverview
    habits: DashboardHabitsOverview
    events: DashboardEventsOverview
    learning: DashboardLearningOverview
    capacity: DashboardCapacityInfo
    predictions: PredictionsData


class BaseStats(TypedDict):
    """Guaranteed keys every domain's stats dict MUST include.

    All ``_compute_*_stats`` functions return at least ``total`` and ``active``.
    Domain-specific keys (``overdue``, ``streaks``, ``pending``, etc.) are added
    alongside these two. Intelligence consumers can rely on ``active`` for
    generic health checks without knowing domain-specific keys.
    """

    total: int
    active: int


class ListContext(TypedDict, total=False):
    """
    Typed context returned by service.get_filtered_context() methods.

    A facade that implements FilteredContextProvider fetches, computes stats,
    filters, and sorts its entities in one get_filtered_context() call.

    Fields:
        entities: Filtered and sorted entity list
        stats: Aggregate stats computed BEFORE filtering. Every domain includes
            at least ``total`` and ``active`` (see BaseStats). Domain-specific
            keys are added alongside these two guaranteed keys.
        metadata: Domain-specific extras (e.g., tasks' project/assignee lists for
            UI dropdowns, principle/goal/habit category lists).

    Usage:
        ctx = result.value
        render_list(ctx["entities"], ctx["stats"])

    See: core/ports/filtered_context_protocols.py
    """

    entities: list[Any]
    stats: dict[str, int | float]
    metadata: dict[str, Any]


class ContextSummary(TypedDict, total=False):
    """
    Summary response from UserContextService.get_context_summary().

    High-level summary suitable for quick overview with top priorities,
    key metrics, and alerts/warnings.

    Core Fields:
        user_uid: User identifier
        generated_at: ISO timestamp of generation

    Summary Data:
        top_priorities: Top focus items
        key_metrics: Performance metrics
        alerts: List of alerts/warnings

    Optional:
        insights: Intelligence insights (when include_insights=True)

    Usage:
        summary: ContextSummary = await service.get_context_summary(user_uid)
        priorities = summary.get("top_priorities", {})
        task_focus = priorities.get("task_focus", "")
    """

    user_uid: UserUID
    generated_at: str
    top_priorities: TopPriorities
    key_metrics: KeyMetrics
    alerts: list[ContextAlert]
    insights: ContextInsights


# ============================================================================
# CONTEXT INTELLIGENCE RESULT TYPES
# ============================================================================


class NextActionResult(TypedDict, total=False):
    """Return shape for UserContextService.get_next_action().

    AI-recommended next action based on current priorities, overdue items,
    and at-risk habits. ``awaiting_report`` carries the plan's
    ``DailyWorkPlan.awaiting_report`` — the turn-ins out of the user's hands.
    """

    user_uid: str
    recommended_action: TopPriorities
    awaiting_report: list[str]
    insights: ContextInsights
    alerts: list[ContextAlert]
    rationale: str


class PerceptionDomainRollup(TypedDict):
    """One domain or dimension in the cross-domain perception analysis.

    ``direction_counts`` buckets the latest check-in per entity by its
    ``gap_direction`` (``user_higher`` / ``system_higher`` / ``aligned``);
    ``dominant_direction`` is the fullest bucket, or ``None`` when nothing was assessed.
    """

    label: str
    assessed_count: int
    direction_counts: dict[str, int]
    avg_gap: float
    dominant_direction: str | None


class PerceptionAnalysis(TypedDict):
    """Return shape for ``UserContextIntelligence.get_cross_domain_perception_analysis()``.

    Keys of ``per_domain`` are the per-entity domains (goals / habits / principles),
    the ``DualTrackDimension`` values and ``"knowledge"``. The three ``*_domains``
    lists carry labels, not keys. ``has_data`` is False when no check-in exists yet.
    """

    per_domain: dict[str, PerceptionDomainRollup]
    over_rated_domains: list[str]
    under_rated_domains: list[str]
    accurate_domains: list[str]
    total_assessed_entities: int
    insights: list[str]
    has_data: bool


class AtRiskHabitsResult(TypedDict, total=False):
    """Return shape for UserContextService.get_at_risk_habits().

    Habits at risk of breaking streaks, with streak counts and completion rates
    filtered to only the at-risk subset.
    """

    user_uid: str
    at_risk_habits: list[str]
    habit_streaks: dict[str, int]
    completion_rates: dict[str, float]
    count: int


class AdaptiveLearningPathResult(TypedDict, total=False):
    """Return shape for UserContextService.get_adaptive_learning_path().

    Personalized learning recommendations based on current context: enrolled path,
    life path alignment, ready-to-learn KUs, and mastery state.
    """

    user_uid: str
    current_path: str | None
    life_path: str | None
    life_path_alignment: float
    ready_to_learn: list[str]
    next_recommended: list[str]
    mastered_knowledge: list[str]
    mastered_count: int


class FutureContextStateResult(TypedDict, total=False):
    """Return shape for UserContextService.predict_future_context_state().

    Predicted user state based on current patterns, extracted from the dashboard
    with predictions enabled.
    """

    user_uid: str
    horizon: str
    generated_at: str
    predictions: PredictionsData
    current_state: dict[str, Any]  # boundary: nested dashboard domain slices


class ContextHealthResult(TypedDict, total=False):
    """Return shape for UserContextService.get_context_health().

    Overall context system health: composite health score, key metrics,
    alerts, insights, and generated recommendations.

    ``overall_health`` is a ``ContextHealthScore`` StrEnum (e.g. ``"good"``);
    it serializes to its string value over ``/api/context/health``.
    """

    user_uid: str
    overall_health: ContextHealthScore
    metrics: KeyMetrics
    alerts: list[ContextAlert]
    insights: ContextInsights
    recommendations: list[str]


class HabitAdherenceRow(TypedDict):
    """One active habit's adherence and at-risk inputs, as both user-context statements project them.

    The populator turns each row into the habit's rate with
    ``core.models.habit.adherence.habit_adherence``; the statements carry the
    completions, never a rate, because the rate is derived at read time. It sorts
    the habit into the context's ``daily_habits`` / ``weekly_habits`` /
    ``keystone_habits`` from the same row, and a daily habit into
    ``pending_daily_habits`` when it recurs today and none of the row's completions
    fell on today.

    Fields:
        uid: The habit
        completion_stamps: The ``completed_at`` of each of its owner's
            ``:HabitCompletion`` nodes for it inside the trailing adherence
            window, in whatever shape the node holds it
        recurrence_pattern: The stored ``RecurrencePattern`` value, or None
        target_days_per_week: The custom-frequency target, or None
        created_at: The habit's stored creation stamp, in whatever shape the
            node holds it (``inception_day`` reads every one), or None
        started_at: The habit's stored start, any shape, or None — its
            inception when present (``inception_day``)
        status: The habit's stored status (``habit_at_risk`` judges active ones)
        last_completed: The habit's stored last completion, any shape, or None
        recurrence_end_date: The last day of its schedule, any shape, or None
            (open-ended)
        is_identity_habit: The habit's stored identity mark, or None when the
            node holds none
    """

    uid: str
    completion_stamps: list[object]
    recurrence_pattern: str | None
    target_days_per_week: int | None
    created_at: object
    started_at: object
    status: str | None
    last_completed: object
    recurrence_end_date: object
    is_identity_habit: bool | None


class GoalPaceRow(TypedDict):
    """One goal's pace inputs, as both user-context statements project them.

    The populator writes ``goal_deadlines`` and ``at_risk_goals`` from the rows of the
    active goals (``core.models.goal.pace.goal_at_risk``); the statements carry the
    dates and the progress, never a verdict, because the verdict changes with the day
    it is asked on.

    Fields:
        uid: The goal
        progress: Its progress as a fraction, 0.0-1.0 (0.0 when the node holds none)
        start_date: The stored start day, in whatever shape the node holds it, or None
        target_date: The stored target day, any shape, or None (no deadline)
    """

    uid: str
    progress: float
    start_date: object
    target_date: object


class EventStandingRow(TypedDict):
    """One event's standing inputs, as both user-context statements project them.

    The populator writes ``completed_event_uids``, ``missed_event_uids`` and
    ``recurring_event_uids`` from the rows of every event the user owns
    (``core.models.event.standing``); the statements carry the day, the status and
    the pattern, never a verdict, because "missed" changes with the day it is asked on.

    Fields:
        uid: The event
        event_date: The stored day as its first ten characters (``YYYY-MM-DD``), the
            reading the statements' own date comparisons use, or None
        status: The stored status, or None (read as scheduled)
        recurrence_pattern: The stored pattern, or None
    """

    uid: str
    event_date: str | None
    status: str | None
    recurrence_pattern: str | None


class MomentumSignals(TypedDict):
    """Return shape for TemporalMomentumMixin.compute_momentum_signals().

    Fields:
        velocities: Activity domain -> share of its window items that are completed
        neglected: Activity domains with no items in the window
        habit_consistency: Mean adherence over the user's active habits that
            have a rate (``UserContext.habit_completion_rates``); None when none
            does — a user with no habits has no consistency to report
        phase: "accelerating" | "steady" | "decelerating" | "unknown"
    """

    velocities: dict[str, float]
    neglected: list[str]
    habit_consistency: float | None
    phase: str


# ============================================================================
# AUTH RESULT TYPES
# ============================================================================


class SignUpResult(TypedDict, total=False):
    """Return shape for graph_auth.sign_up()."""

    user_uid: UserUID
    email: str
    username: str
    display_name: str | None
    is_verified: bool


class SignInResult(TypedDict, total=False):
    """Return shape for graph_auth.sign_in()."""

    user_uid: UserUID
    email: str
    session_token: str
    session_uid: str
    expires_at: str  # ISO format
    user: Any  # User model (TYPE_CHECKING boundary)


class SessionIdentity(TypedDict):
    """Return shape for graph_auth.validate_session_identity() — a live session's user.

    ``timezone`` is the user's stored zone choice (``UserPreferences.timezone``,
    as stored, not yet resolved); None when they have not chosen one.
    ``display_name`` is the name the user is shown by, as stored; None when the
    node holds none.
    """

    user_uid: UserUID
    timezone: str | None
    display_name: str | None


class DisplayNameSaved(TypedDict):
    """What ``POST /api/user/display-name`` answers a JSON caller: the name as stored."""

    display_name: str


# ============================================================================
# TEACHER REVIEW RESULT TYPES
# ============================================================================


class ReviewQueueItem(TypedDict, total=False):
    """One entry in this teacher's review queue (the needs-review view or the
    waiting-for-resubmit view) — listed once, however many of the teacher's
    groups it was submitted to."""

    submission_uid: str
    title: str
    status: str
    entity_type: str
    submitted_at: str  # ISO format
    student_uid: str
    student_name: str
    exercise_uid: str
    exercise_name: str
    revision: int | None  # the turn-in's version (the edge revision, else the snapshot)
    due_date: str | None
    original_filename: str | None
    feedback_count: int


class SubmissionDetailResult(TypedDict, total=False):
    """Full submission detail for teacher review."""

    uid: str
    title: str
    content: str
    processed_content: str
    original_filename: str
    entity_type: str
    status: str
    created_at: str  # ISO format
    student_uid: str
    student_name: str
    exercise_uid: str
    exercise_title: str
    revision: int | None  # the turn-in snapshot's version
    exercise_instructions: str
    file_path: str | None
    superseded: bool  # a newer copy in its lineage is visible to this teacher — history
    revision_refusal: str | None  # why this teacher may not request a revision; None when they may


class TeacherDashboardStats(TypedDict, total=False):
    """At-a-glance stats for teacher dashboard."""

    pending_count: int
    total_students: int
    total_exercises: int
    total_groups: int


# ============================================================================
# SHARING RESULT TYPES
# ============================================================================


#: The ``via`` filter value for "shared with me directly" (a ``SHARES_WITH``
#: from the viewer) on the *Shared with you* read; every other ``via`` value
#: is a group uid.
VIA_DIRECT = "direct"


class SharedWithMeGroupRef(TypedDict):
    """One group a shared item reached the viewer through (the via-list)."""

    uid: str
    name: str | None


class ReviewStanding(TypedDict):
    """An entry's derived review standing — the "reviewed" badges (ADR-088 §1, R2).

    Derived by the graph read through ``build_review_standing_subquery``,
    never stored. ``reviewed_by`` is the ``ReportSource`` value of the newest
    outcome-bearing report on the entry (``None`` when it was never
    reviewed); ``revised_after_feedback`` is true when an earlier entry of
    the same owner in the same exchange (``turn_in_exercise_uid``) was
    reviewed before this entry was written.
    """

    reviewed_by: str | None
    revised_after_feedback: bool


class SharedWithMeItem(TypedDict):
    """One *Shared with you* item: the shared entity, who shared it and how.

    ``shared_by`` is the owner's display name and ``sharer_uid`` the owner —
    the sharer is always the owner (ADR-088 §3). ``via_direct`` is a person
    share to the viewer; ``via_groups`` the active groups the item is
    shared with that the viewer belongs to or owns. ``shared_at`` is the
    newest of those shares. The recipient card is R6: title, description,
    from, date, badge, file link — no feedback and no exchange context.
    ``review`` is the derived standing behind the card's "reviewed" badges.
    ``entity`` is the model its stored ``entity_type`` names.
    """

    entity: Entity
    shared_at: str | None
    shared_by: str | None
    sharer_uid: str | None
    via_direct: bool
    via_groups: list[SharedWithMeGroupRef]
    review: ReviewStanding


class WallRecipient(TypedDict):
    """One person an entry on *Your wall* is shared with."""

    uid: str
    username: str | None
    display_name: str | None
    shared_at: str | None


class WallGroup(TypedDict):
    """One group an entry on *Your wall* is shared with."""

    uid: str
    name: str | None
    shared_at: str | None


class SharedByMeItem(TypedDict):
    """One *Your wall* row: an owned entry and everyone it is shared with (ADR-088 §6).

    ``users`` and ``groups`` are the audience the share links record — the
    owner's access list, each chip a Stop-sharing target. ``last_shared_at``
    orders the wall; ``review`` is the entry's derived standing (its badges).
    """

    entity: Entity
    users: list[WallRecipient]
    groups: list[WallGroup]
    last_shared_at: str | None
    review: ReviewStanding


class ShareCandidatePerson(TypedDict):
    """One person the Share panel may offer: an R8 co-member of the owner."""

    uid: str
    username: str | None
    display_name: str | None


class ShareCandidateGroup(TypedDict):
    """One group the Share panel may offer: active, joined as a student or owned."""

    uid: str
    name: str


class ShareTargets(TypedDict):
    """Whom an owner may share with: their active student and owned groups, and their R8 co-members.

    Entry-independent — the Submit page's "Share with" section and the Share
    panel's candidates are one read of it.
    """

    groups: list[ShareCandidateGroup]
    people: list[ShareCandidatePerson]


class ShareCandidates(TypedDict):
    """What the Share panel offers an owner, and what the entry already reaches.

    ``groups`` and ``people`` are the offerable targets; ``shared_group_uids``
    / ``shared_user_uids`` are the entry's current audience (the wall's read
    for this one entry), so the panel can mark them. ``reviewer_group_uids``
    are the groups the entry was submitted to for feedback
    (``SUBMITTED_TO_GROUP``) — what the GradeBook nudge preselects, among
    the candidates only.
    """

    groups: list[ShareCandidateGroup]
    people: list[ShareCandidatePerson]
    shared_group_uids: list[str]
    shared_user_uids: list[str]
    reviewer_group_uids: list[str]


# ============================================================================
# KNOWLEDGE INTELLIGENCE RESULT TYPES
# ============================================================================


class KnowledgeSuggestionsResult(TypedDict, total=False):
    """Return shape for get_knowledge_suggestions()."""

    entity_patterns: list[dict[str, Any]]
    learning_opportunities: list[str]
    knowledge_gaps: list[str]
    metadata: dict[str, Any]


class KnowledgeGenerationResult(TypedDict, total=False):
    """Return shape for generate_knowledge_from_entities()."""

    knowledge_units: list[dict[str, Any]]
    patterns_discovered: list[str]
    documentation_suggestions: list[str]
    metadata: dict[str, Any]


class LearningOpportunitiesResult(TypedDict, total=False):
    """Return shape for get_learning_opportunities()."""

    opportunities: list[dict[str, Any]]
    recommended_focus: list[str]
    estimated_impact: dict[str, Any]
    metadata: dict[str, Any]


# ============================================================================
# LIFE PATH RESULT TYPES
# ============================================================================


class VisionData(TypedDict, total=False):
    """Nested shape for life path vision capture."""

    statement: str
    themes: list[str]
    captured_at: str | None  # ISO format


class SavedVision(TypedDict):
    """Return shape for lifepath_service.get_vision(): the learner's saved vision,
    its themes, and their designated Learning Path (None until they choose one)."""

    statement: str
    themes: list[str]
    life_path_uid: str | None


class DesignationData(TypedDict, total=False):
    """Nested shape for life path designation."""

    life_path_uid: str | None
    designated_at: str | None  # ISO format
    vision_statement: str


class LifePathDesignationRow(TypedDict):
    """A user's vision and life-path designation, as the designation read and writer read them.

    The vision is node state on the User (``LifePathBackend.save_vision``); the designated
    path, its ``designated_at`` and its ``alignment_score`` are on the ``ULTIMATE_PATH``
    edge, ``None`` while the user has none. Each stamp is read as a ``datetime`` from the
    ISO text its writer stores (a driver ``DateTime`` reads the same).
    """

    vision_statement: str | None
    vision_themes: list[str]
    vision_captured_at: datetime | None
    life_path_uid: str | None
    designated_at: datetime | None
    alignment_score: float | None


class AlignmentDimensions(TypedDict):
    """Nested shape for alignment dimension scores."""

    knowledge: float
    activity: float
    goal: float
    principle: float
    momentum: float


class LpMatchResult(TypedDict):
    """LP match result from vision-based recommendation."""

    lp_uid: str
    lp_name: str
    match_score: float
    matching_themes: list[str]


class LpMatches(TypedDict):
    """The vision's Learning Paths: the learner's designated path scored
    against the themes (None while no path is designated), and the other paths
    the themes find, best match first, the designated one never among them."""

    current: LpMatchResult | None
    others: list[LpMatchResult]


class LifePathRecommendationItem(TypedDict, total=False):
    """Single life path recommendation item."""

    type: str
    priority: str
    title: str
    description: str
    action: str  # single action (getting_started, knowledge_gap, momentum, maintenance)
    actions: list[str]  # multiple actions (dimension recommendations)
    dimension: str  # present on dimension recommendations
    score: float  # present on dimension recommendations


class DailyFocusResult(TypedDict, total=False):
    """Return shape for lifepath intelligence get_daily_focus()."""

    focus: str
    reason: str
    action: str
    dimension: str | None
    current_score: float


class LifePathAlignmentResult(TypedDict, total=False):
    """Return shape for lifepath alignment calculation."""

    life_path_uid: str | None
    life_path_title: str
    alignment_score: float
    alignment_level: str
    dimensions: AlignmentDimensions
    knowledge_stats: dict[str, int]
    recommendations: list[str]
    calculated_at: str  # ISO format
    message: str  # Present when no designation exists


class LifePathStatus(TypedDict, total=False):
    """Return shape for lifepath_service.get_full_status()."""

    has_vision: bool
    has_designation: bool
    vision: VisionData | None
    designation: DesignationData | None
    alignment: LifePathAlignmentResult | None
    recommendations: list[LifePathRecommendationItem]
    daily_focus: DailyFocusResult | None
    next_step: str


class LifePathRecommendation(TypedDict, total=False):
    """Return shape for lifepath_service.capture_and_recommend()."""

    vision: VisionData
    current_path: LpMatchResult | None
    recommendations: list[LpMatchResult]
    next_step: str


class LifePathDesignation(TypedDict, total=False):
    """Return shape for lifepath_service.designate_and_calculate()."""

    designation: DesignationData
    alignment: LifePathAlignmentResult
    recommendations: list[LifePathRecommendationItem]


# ============================================================================
# GRAPH ENTITY RESULT TYPES
# ============================================================================


class GraphInfluenceItem(TypedDict, total=False):
    """Single upstream influence or downstream impact in the reasoning graph.

    Used by GraphEntity.get_upstream_influences() and get_downstream_impacts().
    Each item represents an entity that shaped (upstream) or is shaped by
    (downstream) the current entity.
    """

    uid: str
    entity_type: str
    relationship_type: str
    reasoning: str
    strength: float
    confidence: float
    manifestation: str


class RelationshipSummaryResult(TypedDict, total=False):
    """Return shape for GraphEntity.get_relationship_summary().

    Combines explain_existence(), upstream influences, and downstream impacts
    into a complete picture of an entity's place in the reasoning graph.
    The GraphEntityBase ABC adds domain-specific metrics via _get_domain_metrics().
    """

    explanation: str
    upstream: list[GraphInfluenceItem]
    downstream: list[GraphInfluenceItem]
    upstream_count: int
    downstream_count: int
    metrics: dict[str, Any]  # boundary: domain-specific, varies per entity type


# ============================================================================
# CURRICULUM STRUCTURE RESULT TYPES
# ============================================================================


# NOTE: SubstantiationSummaryResult (+ its two nested TypedDicts) deleted
# 2026-08-21 — return shape for a protocol method no backend ever implemented
# (get_substantiation_summary, removed the same day). The lived-substance
# breakdown itself is PathStep.get_substantiation_summary(), staged model-side.


class PsKnowledgeSummaryResult(TypedDict):
    """Return shape for PathStepOperations.get_knowledge_summary().

    Aggregated count and UIDs of knowledge in a step.
    """

    count: int
    uids: list[str]


class PsPracticeSummaryResult(TypedDict):
    """Return shape for PsIntelligenceService.get_practice_summary().

    Counts of the Activity Templates this path step names, per domain.
    """

    habits: int
    tasks: int
    events: int
    goals: int
    principles: int
    choices: int
    total: int


# ============================================================================
# PS INTELLIGENCE RESULT TYPES
# ============================================================================


class PsDomainInsights(TypedDict, total=False):
    """Return shape for PsIntelligenceService.get_domain_insights()."""

    ps_uid: str
    ps_title: str
    ps_intent: str | None
    practice_summary: PsPracticeSummaryResult
    practice_completeness: float
    has_prerequisites: bool


class PsKuSubstanceRow(TypedDict):
    """One taught Ku in PsUserSubstanceResult, scored for one learner."""

    ku_uid: str
    ku_title: str
    substance_score: float
    mastery_score: float
    is_ready_to_learn: bool


class PsUserSubstanceResult(TypedDict):
    """Return shape for PsIntelligenceService.calculate_user_substance().

    How much one learner has applied what a PathStep teaches: the means over its
    Kus and each Ku's own reading. ``underlying_kus`` is empty for a step teaching
    no Ku, and the scores are then 0.0.

    See: /docs/architecture/knowledge_substance_philosophy.md
    """

    ps_uid: str
    user_uid: str
    overall_substance_score: float
    overall_mastery_score: float
    is_ready_to_learn: bool
    taught_kus_count: int
    underlying_kus: list[PsKuSubstanceRow]
    status_message: str


# ----------------------------------------------------------------------------
# PsIntelligenceBackendOperations raw Cypher rows
# ----------------------------------------------------------------------------
# One TypedDict per query, keyed to its RETURN clause. The `*Row` types are the
# raw reads; the `*Result`/`*Analytics` types above are what the service returns
# after scoring.
#
# These types are only as true as the adapter's construction of them: nothing
# statically links a Cypher RETURN alias to a TypedDict key, so the guarantee
# comes from the `_to_*_rows` processors in ps_intelligence_backend.py, which
# index each row by alias and raise KeyError on drift. What the TypedDict buys
# statically is every *consumer* site — a wrong key or a wrong value-type
# assumption in Python is a MyPy error.


class PsPrerequisiteStepUidsRow(TypedDict):
    """Row shape for fetch_prerequisite_step_uids().

    ``RETURN collect(prereq.uid) as prereq_uids`` — a single row, always
    present, whose list is empty when the PathStep declares no REQUIRES_STEP.
    """

    prereq_uids: list[str]


class PsPracticeCountsRow(TypedDict):
    """Row shape for fetch_practice_counts() — one count per activity domain.

    One count per domain of the templates the step names (``HAS_HABIT_TEMPLATE``,
    ``HAS_TASK_TEMPLATE``, … — the six template channels).
    """

    habits: int
    tasks: int
    events: int
    goals: int
    principles: int
    choices: int


class PsGuidanceCountsRow(TypedDict):
    """Row shape for fetch_guidance_counts().

    The step's principle and choice templates, counted.
    """

    principle_count: int
    choice_count: int


class PsEngagementCountsRow(TypedDict):
    """Row shape for count_engaged_knowledge() — one row, two counts.

    ``RETURN count(n) AS total, sum(...) AS mastered`` over the learner's
    engagement edges (IN_PROGRESS / MASTERED / MARKED_AS_READ). Both counts are
    keyed on the NODE after the edges are collapsed, so an entity the learner
    holds by more than one edge counts once. ``mastered`` is a subset of
    ``total``.

    Covers both knowledge types (``EntityType.is_knowledge()`` — Ku and
    PathStep). Ku is not optional here: report-driven mastery attaches to ``:Ku``
    nodes, so a PathStep-only count reports zero for it.
    """

    total: int
    mastered: int


class PsPrerequisiteStatusRow(TypedDict):
    """Row shape for fetch_prerequisite_statuses() — one published prerequisite in a step's chain.

    The chain is every prerequisite the step requires, directly (``distance`` 1) or
    through another (``distance`` ≥ 2, its nearest route); a draft is withheld, and so
    is a prerequisite reached only through one. ``completed`` is the reader's MASTERED
    edge, the one edge the PathStep page's hero card reads as Completed; marking a
    prerequisite as read does not meet it. With no reader it is False.
    """

    uid: str
    title: str
    domain: str
    entity_type: str
    distance: int
    completed: bool


class PsTaughtKuRow(TypedDict):
    """Row shape for fetch_taught_kus() — one row per taught KU.

    The Ku's uid and title over the canonical composition triple
    USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU. A Ku with no title carries its uid.
    """

    ku_uid: str
    ku_title: str


class JournalEntryMetadata(TypedDict):
    """The metadata map projected by get_journal_entries_in_range().

    Built by the query as a Cypher map literal, so the three keys always exist
    on the row even when the underlying UserEntry left them null.
    """

    title: str | None
    summary: str | None
    themes: list[str] | None


class JournalEntryRow(TypedDict):
    """Row shape for get_journal_entries_in_range() — one row per source entry.

    The audio SOURCE of the journal flow: `:UserEntry` with
    `pipeline='transcribe_and_structure'`. The LLM-structured child is
    deliberately excluded, so `processed_content` is the transcript
    (coalesced with `content`), not the structured output.

    Projected by a processor that indexes each alias, so a renamed RETURN alias
    raises at the boundary rather than reaching the analytics consumer as a
    missing key — which reads as "this learner wrote nothing", the same silent
    zero this area keeps producing.
    """

    uid: str
    processed_content: str
    metadata: JournalEntryMetadata
    created_at: str


class UserKnowledgeChannelRow(TypedDict):
    """Row shape for get_user_knowledge_channels() — one row per activity.

    The learner's own activity→knowledge channels, read unwindowed as the
    cumulative source for per-user substance. ``entity_type`` is an
    ``EntityType`` value and selects which of the six substance channels the row
    belongs to — three of them (tasks, events, entries) share one edge and are
    distinguishable only by this. ``ku_uids`` is already bridged: PathStep
    targets are expanded to the Kus they compose.

    Constructed by a processor that indexes each alias, so a renamed RETURN
    alias raises at the boundary. The failure it prevents is the one this whole
    area keeps producing: a consumer reading a missing key as "no activity" and
    reporting a confident zero.
    """

    entity_type: str
    activity_uid: str
    ku_uids: list[str]


class PsStepTaughtKuUidsRow(TypedDict):
    """Row shape for fetch_taught_ku_uids_for_steps() — one row per PathStep.

    The batched counterpart of PsTaughtKuRow: same composition triple, but
    grouped per step so a caller scoring a whole engagement window makes one
    round trip instead of one per step. ``ku_uids`` is empty for a step that
    teaches no Ku — that step still has a row, and still scores 0.0.
    """

    ps_uid: str
    ku_uids: list[str]


class StepSubstance(TypedDict):
    """One PathStep's personal substance: the total and its per-channel parts.

    ``score`` is the capped 0.0-1.0 figure; ``breakdown`` is the same reading
    decomposed over the six channels of
    ``core.services.knowledge.user_substance``, keyed by channel name.

    The two are computed together rather than derived from one another because
    ``sum(breakdown.values())`` can EXCEED ``score``: the six channels
    contribute up to 1.30 raw and the total is capped at 1.0. A caller wanting
    proportions must normalise the breakdown against its own sum, never against
    ``score``.
    """

    score: float
    breakdown: dict[str, float]


class LifePathStepRow(TypedDict):
    """Row shape for get_life_path_composition() — one row per composed step.

    The designated life path's own composition, over ``HAS_STEP``. Steps arrive
    in ``sequence`` order; ``sequence`` is None for a step whose edge carries no
    ordering, which sorts last rather than being dropped.
    """

    ps_uid: str
    title: str
    sequence: int | None


class LifePathComposition(TypedDict):
    """What a life path is made of — its title and its ordered path steps.

    Read in one pass so the alignment metric does not fetch the path and then
    its steps. ``steps`` is empty for a designated path that composes nothing,
    which is a real state (a path with no steps yet), not an error.
    """

    life_path_uid: str
    life_path_title: str
    steps: list[LifePathStepRow]


class LifePathStepSubstanceRow(TypedDict):
    """One step of the designated path, scored for THIS learner.

    ``ku_uid`` carries the PathStep's uid (the key's historical spelling).
    ``substance`` is rounded for display; ``band`` is banded from the RAW score,
    so a step's label agrees with the band counts it is tallied in.
    """

    ku_uid: str
    title: str
    substance: float
    band: SubstanceBand


class LifePathSubstanceAlignment(TypedDict):
    """Return shape for ``AnalyticsService.calculate_life_path_alignment()``.

    The learner's PERSONAL substance over every step of the designated path —
    not the five-dimension alignment (``LifePathAlignmentResult``), whose score is
    the one /lifepath/alignment names as alignment. ``alignment_score`` here is
    the steps' mean; ``knowledge_count`` and the four ``*_knowledge`` counts are
    PathSteps (historical key spelling), banded by ``SubstanceBand``.
    ``domain_contributions`` is each of the six channels' share, all six keys
    present once there are steps, ROUNDED for display: a share of 0.0 does not
    mean unused. ``unused_channels`` does — the channels whose raw total is zero.
    ``gaps`` holds the steps under the 0.5 review threshold, least-substantiated
    first, at most ten.

    ``message`` is present only on the nothing-to-score payloads (no designation,
    or a designated path with no steps); ``user_uid`` and ``calculated_at`` only
    on a scored one.
    """

    life_path_uid: str | None
    life_path_title: str | None
    alignment_score: float
    knowledge_count: int
    embodied_knowledge: int
    practiced_knowledge: int
    applied_knowledge: int
    theoretical_knowledge: int
    domain_contributions: dict[str, float]
    unused_channels: list[str]
    gaps: list[LifePathStepSubstanceRow]
    recommendations: list[str]
    message: NotRequired[str]
    user_uid: NotRequired[UserUID]
    calculated_at: NotRequired[str]


class LifePathKuMasteryRow(TypedDict):
    """Row shape for get_life_path_ku_mastery() — one row per Ku the path teaches.

    Carries the learner's MASTERED signal ONLY. The substance half of the
    knowledge dimension is not in this row and must not be added to it: it comes
    from ``get_user_knowledge_channels`` and is weighted by the one table in
    ``core/services/knowledge/user_substance.py``. The two halves used to be
    summed inside Cypher with hand-copied per-instance weights, which is how the
    habit channel came to be read over the wrong edge and worth zero.

    ``mastery`` is 0.0 for a Ku the learner has never mastered — a real reading,
    not a missing one, since the query LEFT-joins MASTERED over the whole path.
    """

    ku_uid: str
    mastery: float


class LifePathActivityCounts(TypedDict):
    """Counts behind the activity dimension — aligned vs owned, per channel.

    Raw counts, deliberately: the ratio and the task/habit blend are scoring
    policy and live in ``LifePathAlignmentService``, so the no-data rule has one
    home rather than one copy per dimension query.
    """

    total_tasks: int
    aligned_tasks: int
    total_habits: int
    aligned_habits: int


class LifePathServingCounts(TypedDict):
    """How many of the learner's goals — or principles — serve the life path.

    One shape for both dimensions: they ask the same question over
    ``SERVES_LIFE_PATH`` and differ only in which entity_type they count.
    """

    total: int
    serving: int


class LifePathMomentumCounts(TypedDict):
    """Path-aligned commitments created in the recent vs the previous week.

    Counts CREATIONS, tasks and habits alike — momentum is the rate at which the
    learner commits to new path-aligned work. Banding these two numbers into a
    score is scoring policy and lives in the service.
    """

    recent: int
    previous: int


# ============================================================================
# LP INTELLIGENCE RESULT TYPES
# ============================================================================


class LpDomainInsights(TypedDict, total=False):
    """Return shape for LpIntelligenceService.get_domain_insights()."""

    lp_uid: str
    lp_title: str
    lp_domain: str | None
    total_steps: int


class LpPathOverview(TypedDict, total=False):
    """Return shape for LpAIService.generate_path_overview()."""

    lp_uid: str
    lp_name: str
    hook: str
    target_audience: str
    key_learnings: str
    commitment: str
    success_outcome: str


class LpCompletionStrategy(TypedDict, total=False):
    """Return shape for LpAIService.suggest_completion_strategy()."""

    lp_uid: str
    lp_name: str
    recommended_pace: str
    schedule_pattern: str
    focus_tip: str
    likely_challenge: str
    mid_point_milestone: str


class LpPrerequisiteValidation(TypedDict, total=False):
    """Return shape for LpIntelligenceService.validate_path_prerequisites()."""

    path_uid: str
    is_valid: bool
    total_steps: int
    steps_with_issues: int
    issues: list[dict[str, Any]]  # boundary: raw Cypher validation records
    recommendations: list[str]
    validated_at: str


class LpBlockerAnalysis(TypedDict, total=False):
    """Return shape for LpIntelligenceService.identify_path_blockers()."""

    recommendations: list[str]
    status: str
    blocker_count: int
    analyzed_at: str
    total_steps: int
    blocked_steps: list[dict[str, Any]]  # boundary: raw Cypher blocker records
    first_blocker: dict[str, Any] | None  # boundary: raw Cypher record
    can_progress: bool


class LpKnowledgeScopeSummary(TypedDict):
    """Return shape for LpOperations.get_knowledge_scope_summary().

    Structural facts a learning path's KU coverage yields — measured entirely
    from the graph (the ``HAS_STEP`` → ``USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU``
    fan-out plus ``REQUIRES_KNOWLEDGE`` prerequisite chains). This is the raw
    measurement; the interpreted ``complexity_score`` is derived from these
    fields at the service layer (analyze_path_knowledge_scope), not here.

    - ``total_steps`` — path steps (a multi-KU step counts once).
    - ``total_unique_kus`` — distinct KUs across all steps (deduped).
    - ``kus_per_step`` — mean distinct KUs per step (breadth density); 0.0 for a
      stepless path.
    - ``max_prerequisite_depth`` — longest REQUIRES_KNOWLEDGE chain from any of
      the path's KUs (0 when no KU has prerequisites).
    """

    total_steps: int
    total_unique_kus: int
    kus_per_step: float
    max_prerequisite_depth: int


class LpPracticeGap(TypedDict):
    """One step's practice shortfall in LpIntelligenceService.identify_practice_gaps().

    - ``step_uid`` / ``step_title`` — the PathStep with incomplete practice.
    - ``practice_completeness`` — fraction of the six Activity domains the step
      names a template in (0.0-1.0); a gap is any step below 1.0.
    - ``missing_types`` — the practice domains absent on the step, in canonical
      ``PRACTICE_DOMAINS`` order (habits, tasks, events, goals, principles, choices).
    """

    step_uid: str
    step_title: str
    practice_completeness: float
    missing_types: list[str]


class LpPracticeGapAnalysis(TypedDict):
    """Return shape for LpIntelligenceService.identify_practice_gaps().

    Path-level rollup of per-step practice completeness. Each step is scored by
    the canonical PS measure (``practice_completeness_from_summary`` — fraction of
    the six Activity domains the step names a template in), so LP never forks a competing
    "what counts as practice" definition. ``overall_practice_coverage`` is the
    mean per-step completeness and is folded into analyze_path_knowledge_scope as
    ``practice_coverage``.

    - ``steps_with_gaps`` — steps scoring below 1.0 (== len(``gaps``)).
    - ``overall_practice_coverage`` — mean per-step completeness; 0.0 for a
      stepless path.
    - ``recommendations`` — human-facing summary lines (same family as the
      validation/blocker analyses).
    """

    path_uid: str
    total_steps: int
    steps_with_gaps: int
    overall_practice_coverage: float
    gaps: list[LpPracticeGap]
    recommendations: list[str]
    analysis_timestamp: str


class LpPathRecommendation(TypedDict, total=False):
    """Return shape for LpIntelligenceService.get_optimal_path_recommendation()."""

    recommended_path_uid: str | None
    path_name: str
    readiness_score: float
    estimated_hours: float | None
    reason: str
    alternatives: list[dict[str, Any]]  # boundary: raw Cypher path records
    recommended_at: str


class LpRecommendedStep(TypedDict):
    """Return shape for items in LpIntelligenceService.get_recommended_path_steps()."""

    uid: str
    title: str
    domain: str | None
    confidence: float
    strength: float
    difficulty_gap: float
    semantic_distance: float
    prerequisite_readiness: float


class LpActivePathProgress(TypedDict):
    """Per-path mastery progress for the pathways dashboard.

    Domain values only — no display strings. ``ui/`` turns these into
    ``ActivePathData`` (``ui/pathways/components.py``): it picks the difficulty
    label, formats the hours, and resolves the current-step text.

    ``is_complete`` and ``next_step_title`` are BOTH needed: a path with no
    unmastered step reads "Complete", while an unmastered step whose own title is
    empty reads "Next step". One nullable field would conflate the two.
    """

    uid: str
    title: str
    difficulty_rating: float
    estimated_hours: float
    progress_percent: float
    is_complete: bool
    next_step_title: str | None


class LpDashboardSummary(TypedDict):
    """Return shape for LpService.get_dashboard_summary().

    ``completion_rate`` is a 0.0-1.0 ratio; ``progress_percent`` on each path is
    0-100. Deliberately carries no ``active_streak``: nothing computes one, so
    ``ui/`` supplies the placeholder it already renders.
    """

    paths: list[LpActivePathProgress]
    total_hours: float
    concepts_mastered: int
    completion_rate: float


class CurriculumFocus(TypedDict):
    """The learner's active path furthest along, in the weekly summary's curriculum section.

    ``progress`` is the 0.0-1.0 fraction of the path's steps the learner has
    mastered, rounded to two places.
    """

    lp_uid: str
    lp_title: str
    progress: float


class CurriculumProgressMetrics(TypedDict):
    """Return shape for AnalyticsMetricsService.calculate_curriculum_metrics().

    The weekly life summary's curriculum section (``layer_0_knowledge.curriculum_progress``),
    derived from the learner's paths — enrolled or authored, with their steps —
    and the set of entities the learner has mastered.

    - ``completed_learning_paths``: paths with steps, every one mastered;
      ``active_learning_paths``: the learner's other paths (an empty path is active).
    - ``completed_path_steps`` / ``in_progress_path_steps``: the distinct steps on
      the learner's paths, mastered / not yet mastered — a step two paths share
      counts once.
    - ``total_knowledge_units`` / ``mastered_knowledge_units``: the learner's
      engaged knowledge (``PsEngagementCountsRow``).
    - ``current_focus``: the active path furthest along, or None with no active path.
    """

    active_learning_paths: int
    completed_learning_paths: int
    in_progress_path_steps: int
    completed_path_steps: int
    total_knowledge_units: int
    mastered_knowledge_units: int
    current_focus: CurriculumFocus | None


class UserProgressResult(TypedDict, total=False):
    """Return shape for CurriculumOperations.get_user_progress().

    User's learning progress on a specific curriculum entity (KU, PS, LP).
    """

    mastery_level: float
    is_mastered: bool
    last_accessed: str | None
    time_spent: int
    attempts: int
    relationship_type: str | None
    started_at: str | None
    completed_at: str | None


# ============================================================================
# LATERAL RELATIONSHIP RESULT TYPES
# ============================================================================


class LateralRelationshipItem(TypedDict, total=False):
    """Single lateral relationship in get_lateral_relationships() result."""

    type: str
    target_uid: str
    target_title: str
    metadata: dict[str, Any]
    direction: str


class DerivedSiblingItem(TypedDict):
    """A sibling derived from the hierarchy (same parent) — ``get_siblings()``'s default rows."""

    uid: str
    title: str
    hierarchy_type: str
    order: int | None
    relationship: Literal["derived_sibling"]


class TaskDependencyNeighbor(TypedDict):
    """A single direct ``DEPENDS_ON`` neighbour of a task.

    Lightweight row for the task-detail Dependencies fragment — the immediate
    (non-transitive) neighbour on either end of a ``(Task)-[:DEPENDS_ON]->(Task)``
    edge, hydrated with just the fields the fragment renders.
    """

    uid: str
    title: str
    status: str


class TaskDependencyNeighbors(TypedDict):
    """Both directions of a task's direct ``DEPENDS_ON`` neighbours.

    ``depends_on`` are the tasks this one must wait on (outgoing edge);
    ``required_by`` are the tasks waiting on this one (incoming edge).
    Populated by ``TasksService.get_task_dependency_neighbors``.
    """

    depends_on: list[TaskDependencyNeighbor]
    required_by: list[TaskDependencyNeighbor]


class RelationshipRow(TypedDict):
    """Single relationship row from ``get_relationships()``.

    Runtime shape produced by ``_TraversalMixin.get_relationships`` and
    surfaced by ``RelationshipOperationsMixin.get_relationships`` — a raw
    edge row, not a domain model. Edge properties are scalar-valued in
    Neo4j, so ``Neo4jProperties`` is exact.
    """

    type: str
    target_uid: str
    direction: str
    properties: Neo4jProperties


class SemanticLinkRow(TypedDict):
    """The link a semantic write left, as ``merge_semantic_edge`` reads it back.

    One link per pair and edge type; ``semantic_types`` its readings (each predicate written
    onto it, once, in write order), ``confidence`` the latest write's. ``source`` and
    ``notes`` are the write that created the link's — ``None`` on a link another writer made.
    """

    semantic_types: list[str]
    confidence: float
    source: str | None
    notes: str | None


class SemanticReadingRow(TypedDict):
    """One link of a path step's that holds a given reading, as its relationships door names it.

    ``subject_uid`` → ``object_uid`` is the link; ``predicate`` the reading asked for;
    ``target_title`` the far end's title. ``confidence`` and ``strength`` are the link's
    (1.0 where the link stores none); ``notes`` the write that created it, when it gave any.
    """

    subject_uid: str
    predicate: str
    object_uid: str
    target_title: str | None
    confidence: float
    strength: float
    notes: str | None


class LinkOfTypeRow(TypedDict):
    """One link of a curriculum node of one edge type, as ``query_relationships_by_type`` reads it.

    ``subject_uid`` → ``object_uid`` is the link; ``target_title`` the far end's title.
    ``confidence`` and ``strength`` are the link's (1.0 where the link stores none);
    ``notes`` the write that created it, when it gave any.
    """

    subject_uid: str
    object_uid: str
    target_title: str | None
    confidence: float
    strength: float
    notes: str | None


class SemanticBridgeRow(TypedDict):
    """A node in another domain that meets the source at a shared concept by the same edge type.

    ``target_uid`` / ``target_title`` / ``target_domain`` are the far node's, as stored;
    ``bridge_type`` the edge type both links have; ``shared_concept`` the uid of the node
    they meet at (any label, so ``None`` for a node with no uid); ``combined_confidence``
    the two links' confidences summed, 1.0 when either has none.
    """

    target_uid: str
    target_title: str | None
    target_domain: str | None
    bridge_type: str
    shared_concept: str | None
    combined_confidence: float


class TransitiveInferenceRow(TypedDict):
    """A node two links of one edge type from the source, with no link from the source to it.

    ``target_uid`` / ``target_title`` are the far node's; ``inferred_type`` the edge type of
    both links; ``via_uid`` the uid of the node between (any label, so ``None`` for a node
    with no uid); ``confidence`` the two links' confidences multiplied, 0.0 when either
    has none.
    """

    target_uid: str
    target_title: str | None
    inferred_type: str
    via_uid: str | None
    confidence: float


class AttachedTemplateRow(TypedDict):
    """An Activity Template a PathStep attaches, as the teacher's templates panel names it."""

    uid: str
    title: str | None


class TraversalNodeRow(TypedDict):
    """Single node row from ``traverse()``.

    Runtime shape produced by ``_TraversalMixin.traverse`` and surfaced by
    ``RelationshipOperationsMixin.traverse`` — flat nodes reached from the
    start node, NOT paths. The Cypher RETURNs ``node.uid as uid,
    node_labels as labels, min(depth) as depth``.
    """

    uid: str
    labels: list[str]
    depth: int


class ExtractionTwinRow(TypedDict):
    """Single owned-entity row from ``get_user_active_extraction_twins()``.

    Input to extraction dedup Guard 4 (cross-entry, F4) — ordered
    oldest-first by the backend query.
    """

    entity_uid: str
    title: str
    labels: list[str]


class VaultIdTaskRow(TypedDict):
    """One owned Task a 🆔 names, from ``find_task_by_vault_id()`` (ADR-070, R4).

    Two shapes share the row. A LIVE row is an ``EXTRACTED_FROM {vault_id}``
    edge into one of the user's entries: ``tracked_entry_uid`` is that entry,
    ``source_line_hash`` / ``source_line`` the edge's digest and base. A
    STAMPED row is a task carrying ``retired_vault_id = vault_id`` (its line
    vanished within the grace): ``tracked_entry_uid`` is ``None``,
    ``source_line`` is the base the stamp kept, ``source_line_hash`` ``None``.
    """

    entity_uid: str
    tracked_entry_uid: str | None
    source_line_hash: str | None
    source_line: str | None


class VaultRetiredTaskRow(TypedDict):
    """One owned Task whose retirement stamp predates the sweep's cutoff.

    ``still_tracked`` — the task holds a live 🆔-bearing ``EXTRACTED_FROM``
    edge (tracked from another note); ``status`` is the raw stored value, for
    the reconciler to judge through ``EntityStatus``.
    """

    entity_uid: str
    retired_vault_id: str
    status: str | None
    still_tracked: bool


class AlternativeComparisonItem(TypedDict, total=False):
    """Single alternative in get_alternatives_with_comparison() result.

    A wrapper around an entity's summary fields plus a ``comparison_data``
    payload (built from the ALTERNATIVE_TO edge properties) and a ``metadata``
    block, consumed by the comparison-grid UI. Distinct from
    ``LateralRelationshipItem`` — this is an entity-with-comparison row, not a
    raw relationship row.
    """

    uid: str
    title: str
    entity_type: str
    status: str | None
    priority: str | None
    description: str | None
    # boundary: edge-properties — comparison_data carries the three comparison
    # criteria off the ALTERNATIVE_TO edge (timeframe/difficulty/resources), each
    # present only when the edge sets it, and metadata holds free-form
    # tradeoffs/criteria; both are genuinely heterogeneous per edge.
    comparison_data: dict[str, Any]
    metadata: dict[str, Any]


class BlockingChainResult(TypedDict, total=False):
    """Return shape for get_blocking_chain()."""

    root_uid: str
    total_blockers: int
    chain_depth: int
    levels: list[dict[str, Any]]
    critical_path: list[str]


class RelationshipGraphData(TypedDict, total=False):
    """Vis.js network format for get_relationship_graph()."""

    nodes: list[dict[str, Any]]  # boundary: consumed by the Vis.js Network library
    edges: list[dict[str, Any]]  # boundary: consumed by the Vis.js Network library


# ============================================================================
# ACTIVITY REPORT RESULT TYPES
# ============================================================================


class AnnotationResult(TypedDict, total=False):
    """Return shape for activity report annotate()."""

    uid: str
    annotation_mode: str
    user_annotation: str | None
    user_revision: str | None


class AnnotationState(TypedDict, total=False):
    """Return shape for activity report get_annotation()."""

    uid: str
    annotation_mode: str | None
    user_annotation: str | None
    user_revision: str | None
    annotation_updated_at: str | None  # ISO format


class PrivacySummary(TypedDict, total=False):
    """Return shape for activity report get_privacy_summary().

    ``shares_granted`` is the wall's read (``UnifiedSharingService.get_shared_by_me``)
    flattened to one row per (entry, recipient) — a person row carries
    ``accessor_uid``, a group row ``group_uid``.
    """

    user_uid: UserUID
    admin_snapshots: list[dict[str, Any]]
    admin_snapshot_count: int
    shares_granted: list[dict[str, Any]]
    shares_granted_count: int


# ============================================================================
# USER CONTEXT FIELD TYPES — typed shapes for UserContext dict fields
# ============================================================================


class CurrentPathStepItem(TypedDict):
    """A ``UserContext.current_path_steps`` item: a step the learner holds in progress.

    Fields:
        uid: The step
        title: Its title
        started_at: When the learner put it in progress, in whatever shape the edge
            holds it, or None
        path_uids: The learning paths that hold the step, whoever is enrolled in them
    """

    uid: str
    title: str
    started_at: object
    path_uids: list[str]


class EnrollmentRow(TypedDict):
    """One learning path the user is enrolled in, as both user-context statements project it.

    The populator writes ``completed_path_uids`` and ``current_learning_path_uid`` from
    the rows (``core.models.pathways.enrollment``). A path the user owns without being
    enrolled in it has no row.

    Fields:
        uid: The learning path
        status: The enrollment's stored status, or None (read as active)
        enrolled_at: When the learner enrolled, in whatever shape the edge holds it, or None
    """

    uid: str
    status: str | None
    enrolled_at: object


class KnowledgeEdgeRow(TypedDict):
    """One ``MASTERED`` or ``IN_PROGRESS`` edge the user holds to a Ku, as the rich
    knowledge statement projects it.

    The populator writes the context's two knowledge sets and its score, date and
    confidence maps from the rows (``core.models.pathways.knowledge_standing``). A Ku
    holding both edges has two rows.

    Fields:
        uid: The Ku
        edge: The edge's name, ``MASTERED`` or ``IN_PROGRESS``
        score: How well: the edge's mastery score or progress, or the statement's default
        mastered_at: When the edge says the Ku was mastered, in whatever shape it holds
            it, or None
        confidence: The edge's confidence, or the statement's default
    """

    uid: str
    edge: str
    score: float
    mastered_at: Any  # boundary: the edge's stamp as stored, a string or a driver temporal
    confidence: float


class MasteredPathStepItem(TypedDict):
    """Shape for UserContext.mastered_path_steps items — a step the learner has
    mastered (``(User)-[:MASTERED]->(PathStep)``, derived when its last Ku was
    mastered). ``entity_type`` rides along so a reader that pools these with Ku
    rows tells them apart by the label-derived field, never the uid (ADR-013)."""

    uid: str
    title: str
    entity_type: str


class EntryKnowledgeAppliedRow(TypedDict):
    """One UserEntry and the Ku uids it APPLIES_KNOWLEDGE to (ADR-069), PathStep→Ku rollup applied.

    Row of ``ENTRY_KNOWLEDGE_APPLIED_QUERY``; the source of
    ``UserContext.entry_knowledge_applied``.
    """

    uid: str
    ku_uids: list[str]


class UnsubmittedExerciseItem(TypedDict):
    """Shape for UserContext.unsubmitted_exercises items."""

    uid: str
    title: str
    due_date: str | None


class PendingRevisedExerciseItem(TypedDict, total=False):
    """Shape for UserContext.pending_revised_exercises items."""

    uid: str
    title: str
    instructions: str | None
    original_exercise_uid: str | None
    report_uid: str | None
    revision_number: int
    created_at: str | None


class RichEntityItem[T](TypedDict):
    """One item of a ``UserContext.entities_rich`` list: the node, read as its model, and
    its neighbourhood.

    ``entity`` is the model the persistence mapper read the node as (the rich-context
    executor reads every node once); ``graph_context`` holds the neighbourhood columns
    the statement chose for it (``{uid, title, …}`` rows), not a node.
    """

    entity: T
    graph_context: dict[str, Any]


class EntitiesRich(TypedDict, total=False):
    """``UserContext.entities_rich``: each kind's items, typed by its model.

    A literal key names the model class, so ``entities_rich.get("tasks", [])`` is a
    list of ``RichEntityItem[Task]``. Every item holds a model; a node the mapper
    refused is in ``UserContext.unread_rich_nodes`` instead.
    """

    tasks: list[RichEntityItem[Task]]
    goals: list[RichEntityItem[Goal]]
    habits: list[RichEntityItem[Habit]]
    events: list[RichEntityItem[Event]]
    choices: list[RichEntityItem[Choice]]
    principles: list[RichEntityItem[Principle]]
    learning_paths: list[RichEntityItem[LearningPath]]
    path_steps: list[RichEntityItem[PathStep]]
    ku: list[RichEntityItem[Ku]]


@dataclass(frozen=True)
class UnreadRichNode:
    """A node the rich context holds no model for: the mapper refused one of its stored values.

    The refusal was logged at ERROR when it was read. ``position`` is the node's place
    in its kind's list as the statement returned it, so a reader that walks the list
    in order (the Askesis step choice) can put it back where it stood. ``title`` is the
    stored title when it is a string.
    """

    kind: EntityType
    uid: str
    title: str | None
    reason: str
    position: int


class RichKnowledgeUnitItem(TypedDict):
    """A ``UserContext.knowledge_units_rich`` value: the Ku, read as its model, and its
    neighbourhood (``{uid, title, …}`` rows)."""

    ku: Ku
    graph_context: dict[str, Any]


class RichLearningPathItem(TypedDict):
    """A ``UserContext.enrolled_paths_rich`` item: the path, read as its model, and its
    neighbourhood (``{uid, title, …}`` rows)."""

    path: LearningPath
    graph_context: dict[str, Any]


class RichPathStepItem(TypedDict):
    """A ``UserContext.active_path_steps_rich`` item: the step, read as its model, and
    its neighbourhood (``{uid, title, …}`` rows)."""

    step: PathStep
    graph_context: dict[str, Any]


class GroupSummary(TypedDict, total=False):
    """Shape for UserContext.user_groups and teacher_groups items.

    Populated from (user)-[:MEMBER_OF]->(g:Group) and
    (user)-[:OWNS]->(g:Group) Cypher patterns.
    """

    uid: str
    name: str
    role: str  # "owner" | "student" | "teacher" | other edge role
    member_count: int
    is_active: bool


class CrossDomainInsightItem(TypedDict):
    """Single insight in UserContext.cross_domain_insights."""

    uid: str
    type: str
    title: str
    impact: str
    confidence: float


class CrossDomainInsightsData(TypedDict, total=False):
    """Shape for UserContext.cross_domain_insights."""

    active_count: int
    top_insights: list[CrossDomainInsightItem]


# ============================================================================
# INTELLIGENCE PROTOCOL RESULT TYPES — remaining untyped protocol returns
# ============================================================================


class KnowledgePrerequisiteItem(TypedDict):
    """Single prerequisite in KnowledgePrerequisitesResult."""

    uid: str
    title: str
    importance: str
    domain: str


class KnowledgePrerequisitesResult(TypedDict, total=False):
    """Return shape for get_knowledge_prerequisites()."""

    required_knowledge: list[KnowledgePrerequisiteItem]
    learning_path: list[dict[str, Any]]
    estimated_prep_time: str


# ============================================================================
# VISUALIZATION RESULT TYPES
# ============================================================================
# Return shapes for the Chart.js / Frappe-Gantt payloads produced by
# VisualizationService (5 formatters), VisualizationAggregationService (6),
# InsightStore's 4 hand-built chart configs and the life-path alignment radar
# (adapters/inbound/lifepath_ui.py).
#
# NOT the whole vendor surface — Vis.js *Network* is a separate family with its
# own wire type in this same file: see RelationshipGraphData above, produced by
# LateralRelationshipService.get_relationship_graph and (untyped) by
# ExploreOrchestrator.generate_learning_graph, both consumed by `new vis.Network`.
#
# These are WIRE contracts, not domain rows. skuel.js's `chartVis` component
# hands the deserialized payload straight to `new Chart(ctx, config)`, so a
# renamed key is a breaking change no Python test observes — construct these
# literals, never `cast()` a dict into them.
#
# Inner structures (options, item details) remain dict[str, Any] because
# they're consumed by the Chart.js/Gantt JavaScript libraries.


class ChartJsDataset(TypedDict, total=False):
    """Single dataset in a Chart.js chart configuration.

    Named nowhere outside this module — it is reached only through
    ChartJsConfig["data"]["datasets"], which is what makes it the checker for
    every dataset key a chart route puts on the wire.
    """

    label: str
    data: list[int] | list[float]
    backgroundColor: str | list[str]
    borderColor: str | list[str]
    borderWidth: int
    fill: bool
    tension: float
    pointBackgroundColor: str | list[str]
    pointBorderColor: str | list[str]


class ChartJsData(TypedDict, total=False):
    """Data section of a Chart.js chart configuration."""

    labels: list[str]
    datasets: list[ChartJsDataset]


class ChartJsConfig(TypedDict, total=False):
    """Return shape for Chart.js chart methods (format_*_chart, get_*_chart_data).

    ``type`` is required: ``chartVis`` takes nothing but the URL, so the
    config's own type is the only thing that names the chart kind.
    """

    type: Required[str]
    data: ChartJsData
    options: dict[str, Any]  # boundary: consumed by the Chart.js library


class GanttConfig(TypedDict, total=False):
    """Return shape for Gantt chart methods (format_for_gantt, get_*_gantt_data)."""

    tasks: list[dict[str, Any]]
    options: dict[str, Any]


# ============================================================================
# TEACHER REVIEW RESULT TYPES
# ============================================================================
# Return shapes for TeacherReviewService methods.


class ReportSubmitResult(TypedDict, total=False):
    """Return shape for TeacherReviewService.submit_report()."""

    submission_uid: str
    status: str
    report_uid: str
    feedback_submitted: bool


class RevisionRequestResult(TypedDict):
    """Return shape for TeacherReviewService.request_revision().

    The EntryReport and the RevisedExercise it files in one Neo4j transaction.
    """

    submission_uid: str
    status: str
    report_uid: str
    revised_exercise_uid: str
    student_uid: str
    revision_number: int


class ReportApprovalResult(TypedDict, total=False):
    """Return shape for TeacherReviewService.approve_report()."""

    submission_uid: str
    status: str
    approved: bool
    mastered_ku_count: int


class ExerciseWithSubmissionCounts(TypedDict, total=False):
    """Item in TeacherReviewService.get_exercises_with_submission_counts()."""

    uid: str
    title: str
    created_at: str
    total_count: int
    reviewed_count: int
    pending_count: int


class SubmissionForExercise(TypedDict, total=False):
    """Item in TeacherReviewService.get_submissions_for_exercise()."""

    uid: str
    title: str
    original_filename: str
    status: str
    created_at: str
    student_uid: str
    student_name: str
    feedback_count: int
    revision: int | None


class StudentSummaryItem(TypedDict, total=False):
    """Item in TeacherReviewService.get_students_summary()."""

    student_uid: str
    student_name: str
    submission_count: int
    reviewed_count: int
    pending_count: int


class StudentSubmissionItem(TypedDict, total=False):
    """Item in TeacherReviewService.get_student_submissions()."""

    uid: str
    title: str
    original_filename: str
    status: str
    created_at: str
    feedback_count: int
    exercise_uid: str
    exercise_title: str
    revision: int | None


class TeacherGroupStats(TypedDict, total=False):
    """Item in TeacherReviewService.get_teacher_groups_with_stats()."""

    uid: str
    name: str
    description: str
    is_active: bool
    member_count: int
    exercise_count: int
    pending_count: int


class GroupMemberProgress(TypedDict, total=False):
    """Item in TeacherReviewService.get_group_detail()."""

    user_uid: str
    user_name: str
    role: str
    joined_at: str
    submission_count: int
    reviewed_count: int
    pending_count: int


class ReviewRequestResult(TypedDict, total=False):
    """A learner's review request: what ``request_review`` answers, and their open one.

    ``created`` is False when the learner already held a pending request and this
    is that one (one pending request per learner).
    """

    uid: str
    status: str
    user_uid: str
    time_period: str
    domains: list[str]
    message: str
    created_at: str
    created: bool


class PendingReviewItem(TypedDict, total=False):
    """Item in ReviewQueueService.get_pending_reviews()."""

    uid: str
    user_uid: str
    time_period: str
    domains: list[str]
    message: str
    created_at: str
    username: str


# ============================================================================
# SUBMISSION/REPORT RESULT TYPES
# ============================================================================
# Return shapes for submission and report service methods.


class ReportSummary(TypedDict, total=False):
    """Return shape for ReportRelationshipService.get_report_summary()."""

    total_submissions: int
    with_report: int
    without_report: int
    total_reports: int


class LearningLoopChain(TypedDict, total=False):
    """Return shape for ReportRelationshipService.get_learning_loop_chain()."""

    exercise: dict[str, Any]
    submissions: list[dict[str, Any]]
    feedback: list[dict[str, Any]]
    revised_exercises: list[dict[str, Any]]


class SubmissionChain(TypedDict, total=False):
    """Return shape for ReportRelationshipService.get_submission_chain()."""

    submission: dict[str, Any]
    exercise: dict[str, Any] | None
    feedback: list[dict[str, Any]]
    revised_exercises: list[dict[str, Any]]


class ExchangeThreadEntry(TypedDict):
    """One submission in an exchange thread (C5, feedback-loop UX arc).

    ``revision`` carries the ``FULFILLS_EXERCISE`` edge revision (``None``
    once the exercise, and with it the edge, is deleted); ``via_revised_uid``
    names the RevisedExercise for an entry submitted against a revision.
    """

    uid: str
    title: str | None
    status: str | None
    created_at: str | None
    revision: int | None
    via_revised_uid: str | None


class ExchangeThreadReport(TypedDict):
    """One feedback report in an exchange thread.

    Body lives in ``processed_content`` (teacher-review/AI writers) or
    ``content`` (assessment writer) — renderers must fall back across both.
    """

    uid: str
    title: str | None
    content: str | None
    processed_content: str | None
    processor_type: str | None
    report_file_path: str | None
    created_at: str | None
    entry_uid: str | None


class ExchangeThreadRevision(TypedDict):
    """One revision request (RevisedExercise) in an exchange thread."""

    uid: str
    title: str | None
    instructions: str | None
    revision_number: int | None
    created_at: str | None
    report_uid: str | None


class ExchangeThread(TypedDict):
    """Return shape for ReportRelationshipService.get_exchange_thread().

    One (student, root exercise) exchange: every entry, report, and revision
    request in the chain, each ``created_at`` an ISO-8601 string. The UI
    interleaves the three lists chronologically into the thread view.

    The exchange is keyed by the entries' turn-in snapshot, so it outlives
    its exercise: ``exercise_removed`` is True when no Exercise node carries
    ``exercise_uid`` any more, and ``exercise_title`` then comes from the
    snapshot (Submit & Share arc R12). ``student_name`` is the student's
    display name, else username — empty when the student has neither.
    """

    exercise_uid: str
    exercise_title: str
    exercise_removed: bool
    student_uid: str
    student_name: str
    entries: list[ExchangeThreadEntry]
    reports: list[ExchangeThreadReport]
    revisions: list[ExchangeThreadRevision]


class StudentExchangeSummary(TypedDict):
    """One GradeBook exercise line (C1, feedback-loop UX arc 2).

    Summarizes one (student, root exercise) exchange: the latest lineage
    entry, the latest report on that entry, lineage counts, and the derived
    line state. ``exchange_status`` is an ``ExchangeStatus`` value;
    ``latest_report_source`` a ``ReportSource`` value (the Source filter's
    substrate). ``latest_activity_at`` is the newer of the two timestamps —
    the page's newest-first sort key. ``exercise_removed`` is True when the
    exercise has been deleted — the line stays, titled from the turn-in
    snapshot (Submit & Share arc R12). ``latest_entry_revised_after_feedback``
    is the latest entry's derived standing (an earlier entry in the exchange
    was reviewed before it was written) and ``latest_entry_shared`` whether
    it carries a share link yet — together they decide the "Share your
    revised work" nudge (R2).
    """

    exercise_uid: str
    exercise_title: str
    exercise_removed: bool
    latest_entry_uid: str
    latest_entry_status: str | None
    latest_entry_created_at: str | None
    latest_report_uid: str | None
    latest_report_source: str | None
    latest_report_created_at: str | None
    entry_count: int
    report_count: int
    exchange_status: str
    latest_activity_at: str | None
    latest_entry_revised_after_feedback: bool
    latest_entry_shared: bool


class GradebookOtherReport(TypedDict):
    """One received report outside any exchange (GradeBook "Other feedback").

    A report on an entry that is not a turn-in (no turn-in snapshot), or on
    no entry at all — feedback on work that isn't tied to an exercise
    (Submit & Share arc R13).
    """

    uid: str
    title: str | None
    source: str | None
    created_at: str | None


class StudentExchangeSummaries(TypedDict):
    """Return shape for ReportRelationshipService.get_student_exchange_summaries().

    ``exercises`` newest-activity-first; ``other_feedback`` newest-first.
    Both empty for a student with no exchanges and no received reports.
    """

    exercises: list[StudentExchangeSummary]
    other_feedback: list[GradebookOtherReport]


# ============================================================================
# SYSTEM HEALTH RESULT TYPES
# ============================================================================
# Return shapes for SystemService health monitoring methods.


class SystemInfoResult(TypedDict, total=False):
    """Return shape for SystemService.get_system_info()."""

    service: str
    version: str
    timestamp: str
    components_registered: int


class HealthSummaryResult(TypedDict, total=False):
    """Return shape for SystemService.get_health_summary()."""

    healthy: bool
    status: str
    components_total: int
    components_healthy: int
    components_unhealthy: int
    unhealthy_components: list[str]
    timestamp: str


class AlertCheckResult(TypedDict, total=False):
    """Return shape for SystemService.check_alerts()."""

    timestamp: str
    alerts_triggered: list[dict[str, Any]]
    alert_count: int
    system_healthy: bool
    has_alerts: bool


class ComponentHealthStatus(TypedDict, total=False):
    """Health status for a single system component."""

    status: str  # "healthy" or "error"
    healthy: bool
    error: str  # Only present if status is "error"


class SystemHealthStatus(TypedDict):
    """Return shape for SystemService.get_health_status()."""

    status: str  # "healthy" or "unhealthy"
    timestamp: str  # ISO format
    components: dict[str, ComponentHealthStatus]
    healthy: bool


class HealthCheckerValidationResult(TypedDict, total=False):
    """Validation result for a single health checker."""

    valid: bool
    response_time_ms: int  # Only present if valid
    returned_type: str  # Only present if valid
    returned_value: Any  # Only present if valid
    error: str  # Only present if not valid
    error_type: str  # Only present if not valid


class HealthCheckValidation(TypedDict):
    """Return shape for SystemService.validate_health_checkers()."""

    timestamp: str  # ISO format
    total_checkers: int
    valid_checkers: int
    invalid_checkers: int
    results: dict[str, HealthCheckerValidationResult]
    all_valid: bool


# ============================================================================
# FINANCE STATS RESULT TYPES
# ============================================================================


class InvoiceStats(TypedDict, total=False):
    """Return shape for FinanceInvoiceService.get_invoice_stats()."""

    total_count: int
    outgoing_total: float
    incoming_total: float
    overdue_count: int
    outstanding_total: float


# ============================================================================
# DOMAIN STATS RESULT TYPES
# ============================================================================
# Return shapes for get_stats_for_user() across all 6 Activity Domains.
# Each backend returns a small fixed dict of int counts via Cypher COUNT.


class TaskStats(TypedDict, total=False):
    """Return shape for TasksBackend.get_stats_for_user()."""

    total: int
    completed: int
    overdue: int


class GoalStats(TypedDict, total=False):
    """Return shape for GoalsBackend.get_stats_for_user()."""

    total: int
    active: int
    completed: int


class GoalRiskAssessment(TypedDict):
    """Return shape for GoalsIntelligenceService.assess_goal_risk().

    The risk half of a goal's success prediction: the level its success
    probability falls in, with the prediction's own factors, actions and trend.
    """

    goal_uid: str
    risk_level: str  # "high", "medium", "low"
    risk_factors: list[str]
    recommended_actions: list[str]
    trend: str  # "improving", "stable", "declining"


class GoalsAchievedCount(TypedDict):
    """Return shape for GoalsBackend.count_goals_achieved().

    Carries the APPLIED bounds with the count, not a bare total: the Askesis
    aggregation answer must state the scope it actually filtered on, which is
    impossible if the resolved since/until do not survive the call. Bounds are
    ISO date strings exactly as bound into the query (``None`` = unbounded).
    """

    total: int
    since: str | None
    until: str | None


class ContributionTally(TypedDict):
    """A goal's contribution tally.

    Counts the user's tasks and events that contribute to the goal and are not left
    out (``core.models.goal.goal_contribution``: CANCELLED is out, and a task with
    ``completion_updates_goal`` false does not count), and how many of those are done.
    Handed to the planner of ``GoalsBackend.recompute_progress_from_contributions`` (read
    under the goal's lock) and returned by ``GoalsBackend.get_contribution_tally`` (a
    plain read) — one membership rule for the figure a goal is written with and the one
    it is reported with.
    """

    total_contributions: int
    completed_contributions: int


class LinkedHabitTally(TypedDict):
    """A goal's supporting-habit tally, read under the goal's lock.

    Shape handed to the planner of ``GoalsBackend.recompute_progress_from_linked_habits``.
    """

    total_habits: int
    avg_streak: float


class SupportingHabitWindow(TypedDict):
    """One habit that supports a goal, with what its adherence is counted from.

    A row of ``GoalsBackend.get_supporting_habit_windows``: the habit as stored, the
    ``essentiality`` its ``SUPPORTS_GOAL`` edge carries (``None`` when the edge has
    none), and the ``completed_at`` stamps of its completions inside the adherence
    window — the same stamps ``HabitsBackend.get_habit_window_completions`` reads, so
    the goal's habit figure and the habit's own rate count the same completions.
    """

    habit: Habit
    essentiality: str | None
    completion_stamps: list[object]


class RequiredKnowledgeTally(TypedDict):
    """How much of a goal's required knowledge its owner has mastered.

    A row of ``GoalsBackend.get_required_knowledge_tally``: the Kus the goal
    ``REQUIRES_KNOWLEDGE`` and how many of those the owner has ``MASTERED`` — the
    per-goal pair the user context's ``goal_completion_from_graph`` divides, read for
    one goal. A goal that requires nothing — or no goal — reads 0 / 0.
    """

    required_knowledge: int
    mastered_knowledge: int


class HabitStats(TypedDict, total=False):
    """Return shape for HabitsBackend.get_stats_for_user()."""

    total: int
    active: int
    streaks: int


class EventStats(TypedDict, total=False):
    """Return shape for EventsBackend.get_stats_for_user()."""

    total: int
    scheduled: int
    today: int


class ChoiceStats(TypedDict, total=False):
    """Return shape for ChoicesBackend.get_stats_for_user()."""

    total: int
    pending: int
    decided: int


class PrincipleStats(TypedDict, total=False):
    """Return shape for PrinciplesBackend.get_stats_for_user()."""

    total: int
    core: int
    active: int


# ============================================================================
# TASK HIERARCHY RESULT TYPES
# ============================================================================


class EntityHierarchy[T](TypedDict):
    """An Activity entity's hierarchy as typed domain models — ``get_entity_hierarchy()``.

    ``depth`` is the number of ancestors. The six Activity facades' ``get_<entity>_hierarchy``
    return it with ``T`` their model; the hierarchy API route answers the same shape.
    """

    ancestors: list[T]
    current: T
    siblings: list[T]
    children: list[T]
    depth: int


class ParentProgressResult(TypedDict, total=False):
    """Return shape for TasksBackend.calculate_parent_progress().

    Weighted subtask completion percentage for a parent task.
    """

    total_weight: float
    completed_weight: float
    progress_percentage: float
    total_subtasks: int
    completed_subtasks: int


# ============================================================================
# CURRICULUM BACKEND RESULT TYPES — PsOperations Cypher returns
# ============================================================================
# TypedDicts for stable Cypher RETURN shapes from PsBackend mixins.
# Methods that return variable-depth graph traversals or arbitrary Cypher
# remain as dict[str, Any] with # boundary: comments in the protocol.


class OrganizerResult(TypedDict):
    """Return shape for find_organizers() and get_organized_children().

    ``entity_type`` rides along because ORGANIZES is entity-agnostic — a MOC's
    children can be any of the 25 EntityTypes, and UI surfaces need the type to
    build the right detail href (``ui/patterns/entity_links.py``).
    """

    uid: str
    title: str
    order: int | None
    entity_type: str | None


class RootOrganizerResult(TypedDict):
    """Return shape for list_root_organizers()."""

    uid: str
    title: str
    child_count: int


class ReadyToLearnResult(TypedDict):
    """Return shape for find_ready_to_learn()."""

    uid: str
    title: str
    domain: str | None
    summary: str | None
    readiness: float
    total_prereqs: int
    satisfied_prereqs: int
    prereq_uids: list[str]
    dependent_count: int


class LearningGapResult(TypedDict):
    """Return shape for find_learning_gaps()."""

    uid: str
    title: str
    domain: str | None
    goals_blocked: int
    blocking_goal_uids: list[str]
    prereq_count: int
    satisfied_prereqs: int
    readiness: float


class ReinforcementCandidateResult(TypedDict):
    """Return shape for find_reinforcement_candidates()."""

    uid: str
    title: str
    domain: str | None
    goal_relevance: int
    dependent_count: int


class UserMasteryResult(TypedDict, total=False):
    """Return shape for query_user_masteries() — MASTERED relationship
    properties plus the mastered node's ``sel_category`` (the field-based
    SEL grouping; uids are opaque and carry no category).

    The four stamps arrive as their writer stored them: a driver ``DateTime`` (modelled
    as ``datetime``) from a Cypher ``datetime()``, or ISO text."""

    ku_uid: str
    sel_category: str | None
    mastery_level: str | None
    confidence_score: float | None
    mastery_score: float | None
    # A LearningVelocity StrEnum value ("moderate", ...) — the sibling of
    # mastery_level above, not a number.
    learning_velocity: str | None
    time_to_mastery_hours: float | None
    review_frequency_days: int | None
    mastery_evidence: list[str] | None
    last_reviewed: datetime | str | None
    last_practiced: datetime | str | None
    learning_path_context: str | None
    difficulty_experienced: str | None
    preferred_learning_method: str | None
    created_at: datetime | str | None
    updated_at: datetime | str | None


class EnrollmentProgressGapRow(TypedDict):
    """One (user, LearningPath) enrollment whose progress was never recorded
    (``ENROLLED_IN.progress`` absent) — what ``reconcile_enrollment_progress``
    initializes from the Kus the learner has already mastered."""

    user_uid: str
    lp_uid: str


class StepMasteryGapRow(TypedDict):
    """One (user, PathStep) pair whose every Ku the user has mastered while the
    step's own MASTERED edge is absent — what ``reconcile_step_mastery`` closes."""

    user_uid: str
    ps_uid: str


class MasteredWriteRow(TypedDict):
    """What a MASTERED writer reports: the score that ended up stored and whether
    the edge already existed. ``was_mastered`` is the transition flag — a repeat
    write (a retry, a re-approval, a second "understood") raises the stored score
    at most, and is not an event: ``KnowledgeMastered`` is published only when it
    is False."""

    mastery_score: float
    was_mastered: bool


class StepStartRow(TypedDict):
    """What ``mark_in_progress`` reports for a published step, decided under the
    learner's lock: ``mastered`` (nothing written — mastery is the terminal state),
    ``held`` (the learner held the step before this write — no new slot), ``started``
    (this write created the edge) and ``capped`` (nothing written — the learner holds
    the enrollment cap)."""

    mastered: bool
    held: bool
    started: bool
    capped: bool


class KuStudyStartRow(TypedDict):
    """What ``KuBackend.mark_in_progress`` reports for a published Ku, decided under
    the learner's lock: ``mastered`` (nothing written — mastery is the terminal state),
    ``held`` (the learner held IN_PROGRESS or MARKED_AS_READ on this Ku before this
    write — no new slot), ``started`` (this write created the IN_PROGRESS edge) and
    ``capped`` (nothing written — the learner holds the studying cap)."""

    mastered: bool
    held: bool
    started: bool
    capped: bool


class StepHoldRow(TypedDict):
    """What the writes that need a step held in progress report — mark as read and
    Review again: ``held``, whether the learner holds the step's IN_PROGRESS edge (only
    then was anything written), and ``mastered``, whether they mastered it."""

    held: bool
    mastered: bool


class MasteredEntityUidRow(TypedDict):
    """Return shape for UserProgressBackend.get_mastered_entity_uids() — the uid of
    one entity the user has mastered, a Ku or a PathStep (the query's one alias)."""

    uid: str


class UsedKuRow(TypedDict):
    """Return shape for PsBackend.get_used_kus() — one Ku a PathStep composes."""

    uid: str
    title: str | None


class CitedResource(TypedDict):
    """One Resource a PathStep or Ku cites (``CITES_RESOURCE``) — what a resource chip shows.

    ``locator`` is the citation's free-string anchor on the edge ("ch. 4",
    "pp. 210-214"), ``None`` for a whole-work citation.
    """

    resource: Resource
    locator: str | None


class EntityTypeRow(TypedDict):
    """Return shape for get_entity_type() — an entity's uid and its stored
    ``entity_type`` (``None`` when the node stores none)."""

    uid: str
    entity_type: str | None


class SelCategoryRow(TypedDict):
    """Return shape for get_sel_categories() — an entity uid paired with its
    non-null ``sel_category`` field (the query filters null categories at the
    source, so both keys are always present)."""

    uid: str
    sel_category: str


class PrerequisiteGraphRow(TypedDict):
    """Return shape for get_prerequisite_graph() — one row per asked-for uid, naming
    the asked-for uids it requires (``REQUIRES_KNOWLEDGE``); a uid with none has an
    empty list."""

    uid: str
    prerequisites: list[str]


class RelevantKnowledgeRow(TypedDict):
    """One published Ku or PathStep the relevance engine found for a learner's activities.

    ``domain`` and ``complexity`` are what the curriculum file authored: ``None`` when it
    authored none, never a stand-in value.
    """

    uid: str
    title: str
    entity_type: EntityType
    domain: Domain | None  # a subject area (``Domain.is_subject_area``)
    complexity: KuComplexity | None


class RelevanceReason(TypedDict):
    """Why one knowledge unit is relevant: which activity reaches it, and by what edge.

    ``via_uid`` is ``None`` for a ``DIRECT`` reason (the activity's own edge) and names
    the knowledge the activity links for an ``ADJACENT`` one. ``outgoing`` is the edge's
    direction read from the activity (``DIRECT``) or from ``via_uid`` (``ADJACENT``).
    """

    activity_uid: str
    activity_type: EntityType
    ring: RelevanceRing
    via_uid: str | None
    relationship: str
    outgoing: bool


class RelevantKnowledgeResult(TypedDict):
    """Return shape for ContextRelevanceEngine.find_relevant_for_context()."""

    knowledge_units: list[RelevantKnowledgeRow]
    relevance_scores: dict[str, float]
    relevance_reasons: dict[str, list[RelevanceReason]]
    domain_coverage: dict[str, list[EntityType]]  # uid -> the activity kinds reaching it
    recommended_order: list[str]  # uids, every prerequisite before what requires it


class ProductivityAnalyticsRow(TypedDict):
    """Return shape for get_productivity_analytics() — always exactly one row.

    Every figure is derived from the tasks the user currently owns in
    ``completed``, on one traversal: ``tasks_completed`` is all of them;
    ``completed_in_window`` the subset whose ``completion_date`` falls inside
    the inclusive window the read was bound to — the numerator of
    ``completion_velocity``; ``first_completed_on`` / ``last_completed_on`` the
    earliest and latest completion day up to the window's end (``None`` when no
    completed task carries a day). The window is a subset of the total by
    construction.

    The count key is deliberately NOT the habit sibling's
    ``completions_in_window`` (:class:`HabitAnalyticsRow`): the two rows name
    their numerators differently, and typing them separately is what turns
    reading the wrong one from a silent 0 into a type error.

    Projected by a processor that indexes each alias, so a renamed RETURN alias
    raises at the boundary instead of reaching the rate as a missing key.
    """

    tasks_completed: int
    completed_in_window: int
    first_completed_on: date | None
    last_completed_on: date | None


class HabitAnalyticsRow(TypedDict):
    """Return shape for get_habit_analytics() — always exactly one row.

    Every figure is derived from the user's ``:HabitCompletion`` records, on one
    traversal: ``total_completions`` is all of them; ``completions_in_window``
    the subset completed inside the inclusive window — the numerator of
    ``consistency_score``; ``first_completed_at`` / ``last_completed_at`` the
    earliest and latest ``completed_at`` up to the window's end, as aware
    instants (``None`` when no record carries one).
    """

    total_completions: int
    completions_in_window: int
    first_completed_at: datetime | None
    last_completed_at: datetime | None


class LearningVelocityRow(TypedDict):
    """Return shape for get_learning_velocity_metrics() — one row for a known user.

    ``total_kus`` and ``recent_kus`` count the user's MASTERED edges to Kus — all
    of them, and those mastered since the read's start — so ``total - recent`` is
    never negative. ``total_hours`` sums ``time_to_mastery_hours`` over the recent
    ones (``None`` when none carries it). ``paths_completed`` counts the user's
    ``ENROLLED_IN`` edges in ``completed``.
    """

    total_kus: int
    recent_kus: int
    total_hours: float | None
    paths_completed: int


class PrereqMasteryResult(TypedDict, total=False):
    """Return shape for query_user_mastery_for_prereqs(): one edge a user holds to a node.

    ``edge`` is the edge's name, ``MASTERED`` or ``IN_PROGRESS``; it says whether the
    user has mastered the node. ``score`` says how well and may be absent on either.
    """

    ku_uid: str | None
    edge: str | None
    score: float | None
    confidence: float | None
    last_practiced: str | None


class LearningRecommendationResult(TypedDict):
    """Return shape for find_learning_recommendations()."""

    uid: str
    title: str
    summary: str | None
    domain: str | None
    readiness: float
    total_prereqs: int
    satisfied_prereqs: int
    enables_count: int


class SemanticSearchChunkResult(TypedDict):
    """Return shape for semantic_search_chunks().

    `parent_uid` / `parent_title` / `parent_entity_type` refer to the owning
    Entity. Both PathStep and Ku lesson bodies are chunked (the
    `chunks_body_content` ingestion configs, #535), so `parent_entity_type` is
    `"path_step"` or `"ku"` — the fold makes it the parent card's ``kind``, which
    routes the card through entity_detail_href. The owner-scoped branch
    (``owner_uid`` set — canon P3 vault retrieval) additionally returns the
    parent's raw ``metadata`` JSON string as ``parent_metadata`` so the caller
    can surface ``vault_file_path`` in citations; the unscoped query is
    byte-identical to before and never returns the key.
    """

    chunk_uid: str
    chunk_type: str
    text: str
    context_window: str | None
    similarity_score: float
    parent_uid: str
    parent_title: str
    parent_entity_type: str
    parent_metadata: NotRequired[str | None]


@dataclass(frozen=True, slots=True)
class IndexHit:
    """One node a vector or full-text index read answered, as its model, and its score.

    The return shape of ``VectorSearchBackend.query_vector_index`` /
    ``query_fulltext_index`` and of the vector service's reads over them. ``score`` is
    the index's own: cosine similarity (0 to 1) from a vector index, Lucene's unbounded
    relevance from a full-text index. A boosted read (``semantic_enhanced_search``,
    ``learning_aware_search``) answers the boosted ``score`` and keeps the score
    before the boost in ``vector_score``, with what boosted it beside it; a plain read
    leaves those ``None``.
    """

    entity: Entity
    score: float
    vector_score: float | None = None
    semantic_boost: float | None = None
    learning_state: str | None = None
    learning_boost: float | None = None


@dataclass(frozen=True, slots=True)
class GraphNeighbour:
    """One neighbour a faceted search row lists under a context name.

    The title the statement collected for it, ``None`` when that is not text. A
    row's neighbours are what its domain's ``graph_enrichment_patterns`` name.
    """

    title: str | None


@dataclass(frozen=True, slots=True)
class FacetedRecord[E]:
    """One row of a domain's faceted search, as ``faceted_search_raw`` answers it.

    ``entity`` is the row's node as the domain's model; ``neighbours`` holds, per
    context name of the domain's ``graph_enrichment_patterns``, the neighbours the
    statement found (none when it found none); ``row_facts`` the facts the domain's
    backend read about the row in the same statement (``_faceted_row_facts``), each a
    word or a name, ``None`` for a backend that reads none.
    """

    entity: E
    neighbours: Mapping[str, tuple[GraphNeighbour, ...]]
    row_facts: Mapping[str, str | None] | None


@dataclass(frozen=True, slots=True)
class SearchHit:
    """A search result that is an entity a faceted search found, as its model.

    ``graph_context`` is the row's neighbours by context name, empty for a domain
    whose config names no enrichment patterns; ``row_facts`` as ``FacetedRecord``'s.
    ``kind`` is the entity's type value, the results' one kind vocabulary.
    """

    entity: Entity
    graph_context: Mapping[str, tuple[GraphNeighbour, ...]] = field(default_factory=dict)
    row_facts: Mapping[str, str | None] | None = None

    @property
    def kind(self) -> str:
        """The entity's type value."""
        return self.entity.entity_type.value

    @property
    def uid(self) -> str:
        """The entity's uid."""
        return self.entity.uid


@dataclass(frozen=True, slots=True)
class SearchCard:
    """A search result that is only what its card shows.

    The scored text sweep's rows (uid, title and kind: they carry no description),
    the lesson-body fold's parent cards (the passage as ``description``, and its
    ``match_reason``) and the ``knowledge`` text search's rows. ``kind`` is an
    entity type value.
    """

    uid: str
    title: str
    kind: str
    description: str | None = None
    match_reason: str | None = None


@dataclass(frozen=True, slots=True)
class HybridSearchHit:
    """Return shape for `Neo4jVectorSearchService.hybrid_search()`.

    `score` is a Reciprocal Rank Fusion score on a 0-0.05 scale, NOT 0-1 — its
    ceiling is `max_rrf_score` (1/(k+1)), which is what a cross-domain caller
    must divide by. `entity` is the vector half's copy of the node where both
    halves found it.

    The two flags say which half produced the hit. They exist because the merge
    otherwise discards source membership, and a caller that assumes both halves
    ran will claim semantic matching for results Lucene found alone — every
    result for a label with no vector index or un-backfilled embeddings
    (Codex, PR #1074). Both false is impossible: a uid reaches the merge only
    by appearing in at least one source list.
    """

    entity: Entity
    score: float
    matched_vector: bool
    matched_fulltext: bool


class ReferenceChunkHit(TypedDict):
    """Return shape for search_reference_chunks() — the canon shelf's read side.

    Mirrors ``SemanticSearchChunkResult`` but reference-flavored: the owning node
    is always a :Resource (a shelved canon book), so the parent is surfaced as
    ``resource_uid`` / ``book_title`` rather than a generic entity. Lives on the
    walled reference index (``referencechunk_embedding_idx``), never on the
    curriculum chunk path — see ``test_reference_chunk_isolation.py``.
    """

    chunk_uid: str
    text: str
    context_window: str | None
    heading: str | None  # immediate section heading of the passage
    section_path: str | None  # ancestor-heading breadcrumb ("Part > Chapter > Section")
    sequence: int | None  # 0-based position of the chunk within the book
    similarity_score: float
    resource_uid: str
    book_title: str


class ShelvedBook(TypedDict):
    """One book on the canon shelf — the discussion source-picker's row shape.

    "On the shelf" = a :Resource with at least one :ReferenceChunk (chunked =
    shelved). Return shape for ``list_shelved_books()``; the journal discussion
    composer renders one checkbox per row (``resource_uid`` is the value fed to
    ``retrieve(resource_uids=...)``, ``title`` is the label).
    """

    resource_uid: str
    title: str


class RequiredKnowledgeResult(TypedDict):
    """Return shape for ExerciseBackend.get_required_knowledge()."""

    uid: str
    title: str
    entity_type: str
    complexity: str | None
    learning_level: str | None


class CurriculumExerciseResult(TypedDict, total=False):
    """Return shape for ExerciseBackend.get_exercises_for_curriculum()."""

    uid: str
    title: str
    due_date: str | None
    status: str | None
    form_schema: str | None


class ExerciseStatusRow(TypedDict):
    """Return shape for ExerciseService's two exercise lists with status: the PathStep page's
    (``get_exercises_for_path_step_with_status``) and ``/library/exercises``'s
    (``get_student_exercises_with_status``).

    One exercise with the learner's NEWEST turn-in on it (``submission_*``), that turn-in's
    own newest report with an outcome, or none (``report_*``: never another turn-in's), and
    the newest revision answering that turn-in (``revision_uid``). The pill reads them
    (``ExerciseStanding.derive``).

    ``has_in_progress`` / ``in_progress_uid`` reflect the vault living channel:
    an owned UserEntry that declares the exercise via its
    ``fulfills_exercise_uid`` intent property WITHOUT a FULFILLS_EXERCISE edge
    (frozen copies carry the edge). The newest such entry is the user's
    work-in-progress against the exercise.
    """

    uid: str
    title: str
    description: str | None
    due_date: str | None
    has_submission: bool
    submission_uid: str | None
    submission_status: str | None
    has_report: bool
    report_uid: str | None
    report_outcome: str | None
    revision_uid: str | None
    has_in_progress: bool
    in_progress_uid: str | None


class PathStepSubmissionReport(TypedDict):
    """One report on a turn-in, as the step page's submissions list draws it.

    ``outcome`` is the report's assessment outcome, ``None`` for a report that records none.
    """

    uid: str
    outcome: AssessmentOutcome | None


class PathStepSubmissionRow(TypedDict):
    """Return shape for LearningLoopQueryService.get_submissions_for_path_step().

    One of the learner's turn-ins on an exercise the PathStep lists. ``is_newest`` marks the
    exercise's newest turn-in (the one its pill reads); ``exercise_turn_ins`` counts every
    turn-in of the learner on that exercise, listed or not; ``reports`` are the turn-in's
    reports, newest first; ``revision_uid`` is the newest revision answering the turn-in.
    """

    uid: str
    title: str | None
    status: str | None
    created_at: str | None
    revision: int | None
    exercise_uid: str
    exercise_title: str | None
    reports: list[PathStepSubmissionReport]
    revision_uid: str | None
    is_newest: bool
    exercise_turn_ins: int


class RevisionRestsOn(TypedDict):
    """The entry a revision's state rests on, as ``RevisionStanding.rests_on`` carries it.

    ``asks_owner`` — the entry asks the revision's owner for feedback (``asks_teacher``);
    ``superseded`` — the review queue's supersede rule holds for it, read for that owner
    (``SUPERSEDED_COPY``). ``created_at`` is an ISO string.
    """

    uid: str
    status: str | None
    created_at: str | None
    asks_owner: bool
    superseded: bool


class NewerRevision(TypedDict):
    """A revision sent on the entry another revision's state rests on."""

    uid: str
    revision_number: int | None


class RevisionStanding(TypedDict):
    """Return shape for RevisedExerciseBackend.get_revision_standing() — the revision page's
    second read, after the audience read admitted its reader.

    ``revision_state`` / ``basis`` are the one rule's word and winning arm
    (``build_revision_standing``; the read turns the stored word into ``RevisionBasis`` and
    refuses any other); ``rests_on`` the entry that arm rests on, null when it cannot be read:
    the approved entry once deleted (the state stays closed, the approval being the revision's
    own stamp), or a turn-in or later version deleted inside this read. ``exercise_title``
    is the live exercise's title, null once it is removed; ``last_title`` the answered entry's
    turn-in snapshot, else the newest snapshot in the student's exchange. ``owner_role`` is the
    owner's stored role. ``newer_revision`` is the newest revision sent on ``rests_on``.
    ``student_exchange`` / ``teacher_exchange``: the exchange thread on the revision's root
    exercise would open for the student it is addressed to / for its owner.
    """

    revision_state: str
    basis: RevisionBasis | None
    rests_on: RevisionRestsOn | None
    exercise_title: str | None
    last_title: str | None
    owner_name: str | None
    addressee_name: str | None
    owner_role: str | None
    newer_revision: NewerRevision | None
    student_exchange: bool
    teacher_exchange: bool


class TurnInRefusalRow(TypedDict):
    """Return shape for UserEntryBackend.read_turn_in_refusal() — why the turn-in writer refuses
    the student a revision is addressed to.

    ``newer_revision`` names the newer revision sent, as the revision page's successor read
    names it (``RevisionStanding.newer_revision``); ``None`` for any other refusal.
    """

    refusal: TurnInRefusal
    newer_revision: NewerRevision | None


class RevisionChainResult(TypedDict):
    """Return shape for RevisedExerciseBackend.get_revision_chain()."""

    uid: str
    title: str
    revision_number: int
    student_uid: str
    report_uid: str | None
    status: str
    created_at: str


class ReportTurnIn(TypedDict):
    """The entry an EntryReport answers (its ``REPORT_FOR`` subject), as the report page names it.

    ``version`` is the turn-in snapshot's ``turn_in_revision`` — ``None`` on an entry that is
    not a turn-in (a journal entry an AI reflection answers). ``created_at`` is an ISO string.
    """

    uid: str
    version: int | None
    created_at: str | None


class ReportRevision(TypedDict):
    """The revision sent with an EntryReport (``RESPONDS_TO_REPORT``), as the report page links it."""

    uid: str
    revision_number: int | None
    original_exercise_uid: str | None


class EntryReportForOwner(TypedDict):
    """Return shape for EntryReportBackend.get_for_owner() — a report, read by its owner alone.

    ``author_name`` is the name its author is shown by (``user_name``: display name, else
    username); ``None`` for a report with no author (an AI report) or whose author's account is
    gone. ``turn_in`` is the entry it answers, ``None`` once that entry is deleted. ``revision``
    is the revision sent with it, ``None`` when it asked for none.
    """

    report: EntryReport
    author_name: str | None
    turn_in: ReportTurnIn | None
    revision: ReportRevision | None


# ============================================================================
# NOTIFICATION BACKEND RESULT TYPES
# ============================================================================


class NotificationRow(TypedDict):
    """Return shape for NotificationBackend.get_notifications().

    Mirrors the query's eight ``RETURN n.x as x`` aliases. ``created_at`` is
    written as ``datetime($now)``, so the driver returns a temporal value the
    house type system models as ``datetime``; ``str`` is admitted because the
    ISO form round-trips through the same row shape (see
    ``NotificationService._row_to_notification``, which normalises both).
    """

    uid: str
    notification_type: str
    title: str
    message: str
    source_uid: str
    source_type: str
    read: bool
    created_at: datetime | str | None


# ============================================================================
# LATERAL RELATIONSHIP BACKEND RESULT TYPES
# ============================================================================
# TypedDicts for stable Cypher RETURN shapes from LateralRelationshipBackend.


class LateralRelationshipRow(TypedDict, total=False):
    """Return shape for LateralRelationshipBackend.get_relationships()."""

    relationship_type: str
    related_uid: str
    related_title: str
    metadata: dict[str, Any]
    direction: str


class SiblingRow(TypedDict):
    """Return shape for LateralRelationshipBackend.get_siblings()."""

    sibling_uid: str
    sibling_title: str
    hierarchy_type: str
    order: int | None


class CousinRow(TypedDict):
    """Return shape for LateralRelationshipBackend.get_cousins()."""

    cousin_uid: str
    cousin_title: str
    shared_ancestor_uid: str
    shared_ancestor_title: str


class BlockingChainRow(TypedDict):
    """Return shape for LateralRelationshipBackend.get_blocking_chain()."""

    uid: str
    title: str
    status: str | None
    entity_type: str
    depth: int
    blocks_count: int


class RelationshipGraphRow(TypedDict, total=False):
    """Return shape for LateralRelationshipBackend.get_relationship_graph()."""

    center_uid: str
    center_title: str
    center_type: str  # Neo4j label (styling); NOT a route domain
    center_entity_type: str | None  # canonical EntityType value (detail-URL resolution)
    center_status: str | None
    related_uid: str
    related_title: str
    related_type: str  # Neo4j label (styling); NOT a route domain
    related_entity_type: str | None  # canonical EntityType value (detail-URL resolution)
    related_status: str | None
    relationships: list[dict[str, Any]]
    depth_level: int


# ============================================================================
# JOURNAL RESULT TYPES
# ============================================================================


class CleanupStats(TypedDict):
    """Result of file cleanup operations (e.g., UserEntry date range cleanup)."""

    files_deleted: int
    bytes_freed: int


class EntityContentRow(TypedDict):
    """One live UserEntry's last-ingested body and period, keyed by uid.

    Return row of ``IngestionBackendOperations.get_entity_contents`` — the
    move pre-pass's similarity comparison source. ``uid`` and ``content`` are
    guaranteed: the query only returns rows for live :UserEntry nodes with
    non-empty ``content`` and readable metadata. ``period_key`` is the node's
    ``metadata.period_key`` — set exactly when its uid derives from its period
    (``periodic_note_uid``) — or ``None``.
    """

    uid: str
    content: str
    period_key: str | None


class RenameIdentityRow(TypedDict):
    """What a gone tracker row's uid names now: the node's labels, owners and title.

    Return row of ``IngestionBackendOperations.get_rename_identities`` — the move
    pre-pass's title pass. A row exists exactly for a uid that names a node.
    ``owners`` is every owner the node has, in any of the three spellings (empty for
    a node nobody owns); ``title`` is the stored title, ``None`` when it is absent or
    not a string.
    """

    uid: str
    labels: list[str]
    owners: list[str]
    title: str | None


# ============================================================================
# PS AI SERVICE RESULT TYPES
# ============================================================================


class StepApplicationsResult(TypedDict):
    """Return shape for PsAIService.suggest_step_applications()."""

    ps_uid: str
    ps_title: str
    tasks: list[str]
    habits: list[str]
    goals: list[str]
    real_world_examples: list[str]


class StepLearningSequenceItem(TypedDict):
    """A single step in a learning sequence (prerequisite or next step)."""

    title: str
    reason: str


class StepLearningSequenceResult(TypedDict):
    """Return shape for PsAIService.suggest_learning_sequence()."""

    ps_uid: str
    ps_title: str
    prerequisites: list[StepLearningSequenceItem]
    next_steps: list[StepLearningSequenceItem]


# ============================================================================
# ACTIVITY PERFORMANCE ANALYTICS RESULT TYPES
# ============================================================================
# One family per Activity domain: the ``get_performance_analytics`` return,
# answered by ``GET /api/{domain}/analytics``. The flat counts sit beside an
# ``analytics`` summary of the same counts in the shape the domain's UI reads.


class TaskPerformanceMetrics(TypedDict):
    """The window's task counts; ``completion_rate`` is a percentage (0-100)."""

    total_tasks: int
    completed_tasks: int
    completion_rate: float
    in_progress_tasks: int
    overdue_tasks: int


class TaskPerformanceTrends(TypedDict):
    """The completion trend over the window (``Trend`` value); ``completion_rate`` is 0-100."""

    completion_trend: str
    efficiency_trend: str
    quality_trend: str
    completion_rate: float
    tasks_analyzed: int


class TaskOptimizationOpportunity(TypedDict):
    """One suggestion; the optional key carries the figure the suggestion rests on."""

    area: str
    suggestion: str
    potential_impact: str
    tasks_affected: NotRequired[int]
    tasks_needing_description: NotRequired[int]
    learned_ratio: NotRequired[float]


class TaskLearningState(TypedDict, total=False):
    """The user's learned duration calibration (ADR-048); empty when the read failed."""

    learned_duration_ratio: float | None
    learning_sample_count: int
    has_sufficient_learning_data: bool


class TaskAnalyticsMetadata(TypedDict):
    generated_at: str
    user_uid: str
    period_days: int


class TaskPerformanceAnalytics(TypedDict):
    """Return shape for TasksIntelligenceService.get_performance_analytics()."""

    metrics: TaskPerformanceMetrics
    trends: TaskPerformanceTrends
    optimization_opportunities: list[TaskOptimizationOpportunity]
    learning_state: TaskLearningState
    metadata: TaskAnalyticsMetadata


class GoalAnalyticsSummary(TypedDict):
    total: int
    active: int
    completed: int
    on_track: int
    avg_progress_percentage: float
    completion_rate: float


class GoalPerformanceAnalytics(TypedDict):
    """Return shape for GoalsIntelligenceService.get_performance_analytics()."""

    user_uid: str
    period_days: int
    total_goals: int
    active_goals: int
    completed_goals: int
    on_track_goals: int
    avg_progress: float
    success_rate: float
    analytics: GoalAnalyticsSummary


class HabitAnalyticsSummary(TypedDict):
    total: int
    active: int
    with_streak: int
    at_risk: int
    avg_consistency_percentage: float | None
    total_current_streak_days: int


class HabitLearningState(TypedDict):
    """One habit's learned timing and difficulty (ADR-048).

    Stored as properties on the habit's node and read raw — the ``Habit`` model declares
    none of them. ``completion_hours`` maps an hour of the day (0-23, in the user's zone)
    to the completions made in it. A habit nothing has been learned about yet reads an
    empty histogram, a count of 0 and ``None`` elsewhere.
    """

    completion_hours: dict[int, int]
    learned_preferred_hour: int | None
    learned_on_time_rate: float | None
    learned_completion_count: int
    learned_difficulty_level: str | None


class HabitLearnedInsights(TypedDict):
    """ADR-048 learned timing and difficulty, counted over the user's habits."""

    habits_with_difficulty: int
    habits_with_timing_data: int
    avg_on_time_rate: float | None


class HabitPerformanceAnalytics(TypedDict):
    """Return shape for HabitsIntelligenceService.get_performance_analytics().

    ``avg_consistency`` is ``None`` when no habit has a measured rate.
    """

    user_uid: str
    period_days: int
    total_habits: int
    active_habits: int
    habits_with_streak: int
    at_risk_habits: int
    avg_consistency: float | None
    avg_streak: float
    analytics: HabitAnalyticsSummary
    learned_insights: HabitLearnedInsights


class EventAnalyticsSummary(TypedDict):
    total: int
    completed: int
    upcoming: int
    completion_rate_percentage: float


class EventPerformanceAnalytics(TypedDict):
    """Return shape for EventsIntelligenceService.get_performance_analytics()."""

    user_uid: str
    period_days: int
    start_date: str
    end_date: str
    total_events: int
    completed_events: int
    upcoming_events: int
    completion_rate: float
    analytics: EventAnalyticsSummary


class ChoiceAnalyticsSummary(TypedDict):
    total: int
    decided: int
    pending: int
    decision_rate_percentage: float


class ChoicePerformanceAnalytics(TypedDict):
    """Return shape for ChoicesIntelligenceService.get_performance_analytics()."""

    user_uid: str
    period_days: int
    total_choices: int
    decided_choices: int
    pending_choices: int
    decision_rate: float
    analytics: ChoiceAnalyticsSummary


class PrincipleAnalyticsSummary(TypedDict):
    total: int
    active: int
    core: int
    strong: int


class PrinciplePerformanceAnalytics(TypedDict):
    """Return shape for PrinciplesIntelligenceService.get_performance_analytics()."""

    user_uid: str
    period_days: int
    total_principles: int
    active_principles: int
    core_principles: int
    strong_principles: int
    analytics: PrincipleAnalyticsSummary


# ============================================================================
# KU INTELLIGENCE RESULT TYPES
# ============================================================================


class KuUsageSummary(TypedDict):
    """How many path steps use (``USES_KU``) and train (``TRAINS_KU``) a Ku, and its
    ``ORGANIZES`` children — ``KuIntelligenceService.get_usage_summary()``."""

    path_steps_using: int
    path_steps_training: int
    organized_children: int


class KuDomainInsights(TypedDict):
    """Return shape for KuIntelligenceService.get_domain_insights() (``GET /api/ku/insights``).

    ``organization_depth`` is the depth of the ``ORGANIZES`` tree below the Ku.
    """

    ku_uid: str
    ku_title: str
    alias_count: int
    usage: KuUsageSummary
    organization_depth: int


class KuUserSubstanceResult(TypedDict):
    """Return shape for KuIntelligenceService.calculate_user_substance().

    Measures how much a specific user has applied a Ku's knowledge in their life,
    per the Knowledge Substance Philosophy.

    ``mastery_level`` is where the user stands with the Ku, read from the context's two
    knowledge sets: ``mastered``, ``in_progress`` or ``unstarted``.

    See: /docs/architecture/knowledge_substance_philosophy.md
    """

    user_substance_score: float
    global_substance_score: float | None
    breakdown: dict[str, float]
    mastery_level: str
    is_ready_to_learn: bool
    recommendations: list[str]
    status_message: str


# ============================================================================
# PS TEMPLATE VALIDATION TYPES
# ============================================================================


class Violation(TypedDict):
    """One referential-integrity violation found during PS-save validation.

    A PathStep author may leave cross-template references unresolved during
    free-order authoring. On save, each broken reference produces one
    Violation pinpointing the offending template, field, and reason.

    Collected into a list and packed into ``ErrorContext.details["violations"]``
    via ``Errors.ps_validation_report()`` — see ``core/utils/result_simplified.py``.
    """

    template_uid: str
    template_title: str  # human-readable, for error display (NOT the uid)
    template_type: Literal[
        "TaskTemplate",
        "GoalTemplate",
        "HabitTemplate",
        "EventTemplate",
        "ChoiceTemplate",
        "PrincipleTemplate",
    ]
    field: str  # offending reference field, e.g. "fulfills_goal_template_uid"
    violation: Literal[
        "target_missing",  # references a template uid not on this PS
        "wrong_type",  # references the wrong template type for this field
        "cycle",  # would form a reference cycle
        "cross_ps",  # references a template on a different PS
        "self_reference",  # references its own uid
        "not_active",  # template status is not ACTIVE (DRAFT or ARCHIVED)
    ]
    referenced_uid: str | None  # the bad reference value, if any
    hint: str | None  # closest fuzzy-matched candidate, if any


# ============================================================================
# KNOWLEDGE-HEALTH INSTRUMENT (ADR-080 Horizon-1 structural-health gauge)
# ============================================================================


class KnowledgeKuLessStep(TypedDict):
    """One PathStep that teaches no Ku — no USES_KU / CONTAINS_KNOWLEDGE / TRAINS_KU
    edge onto a Ku. A content defect: every legitimate step composes Kus, and a
    step's mastery is derived from them, so a Ku-less step can never be mastered
    and contributes nothing to its path's (Ku-counted) progress."""

    uid: str
    title: str


class KnowledgeOrphanKu(TypedDict):
    """One orphan Ku — a knowledge unit with zero incident relationships.

    The strongest authoring signal: a Ku nothing points at, that points at
    nothing, and has no body-content subtree. It is invisible to every learner
    path and to GDS alike until it is composed into a PathStep or linked.
    """

    uid: str
    title: str


class KnowledgeCoverageMetric(TypedDict):
    """A structural coverage slice — edge count, participating Kus, coverage ratio.

    Reused for composition (USES_KU…), the prerequisite DAG, and ORGANIZES/MOC.
    ``coverage`` is the fraction of the corpus's Kus that participate in ≥1 edge
    of this kind (0.0-1.0); ``participating_kus`` is the numerator.
    """

    edge_count: int
    participating_kus: int
    coverage: float


class EmbeddingLabelCoverage(TypedDict):
    """One label's embedding coverage row — total scanned nodes vs nodes
    lacking a vector, plus the backfill command that closes the gap.

    ``backfill`` is ``None`` when no backfill path exists (ReferenceChunk —
    recovery is re-running ``scripts/ingest_canon_book.py``, named in the
    summary's ``remedy``).
    """

    label: str
    total: int
    missing: int
    backfill: str | None


class EmbeddingCoverageReport(TypedDict):
    """JSON-safe corpus-wide embedding-coverage summary.

    The TypedDict mirror of ``core.services.embeddings.retrievability.
    EmbeddingCoverage`` (built by its ``as_report()``), so the knowledge-health
    report stays serializable end to end. ``missing`` splits into chunks vs
    entities because their remedies differ; ``remedy`` is the ready-to-print
    command line ("" when complete).
    """

    by_label: list[EmbeddingLabelCoverage]
    total: int
    missing: int
    missing_chunks: int
    missing_entities: int
    is_complete: bool
    remedy: str


class KnowledgeHealthReport(TypedDict):
    """Consolidated corpus-level structural-health report over the knowledge
    subgraph (Ku / PathStep / LearningPath / Exercise — telemetry excluded).

    THE Horizon-1 gauge (ADR-080): an authoring guide today (it flags orphan Kus
    and a near-empty prerequisite DAG as content gaps) and the GDS-readiness
    signal for Horizon 2 — all measurable in plain Cypher, no GDS required.

    Degree fields count incident relationships on each Ku **excluding learner-state
    telemetry** (VIEWED/IN_PROGRESS/MASTERED/MARKED_AS_READ/BOOKMARKED/…) so the
    gauge stays structural as usage grows (avg ≈ 2.16, 17 orphans on the 2026-07-22
    dev graph). The specialized structural slices below each restrict to an explicit
    canonical ``RelationshipName`` edge set, so telemetry never enters them.

    - node counts — the four curriculum entity types in scope.
    - ``avg_ku_degree`` / ``max_ku_degree`` — degree distribution over structural
      (non-telemetry) incident edges.
    - ``orphan_ku_count`` / ``orphan_fraction`` / ``orphan_kus`` — isolated Kus.
    - ``composition`` — PathStep→Ku composition (USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU).
    - ``prerequisite_dag`` — hard-prerequisite edges (PREREQUISITE_FOR|DEPENDS_ON|
      REQUIRES_PREREQUISITE at the Ku level, plus REQUIRES_STEP at the PathStep
      level); ``dag_max_depth`` is the longest prerequisite chain (Ku or PathStep).
      ``participating_kus`` is Ku-level coverage (REQUIRES_STEP links PathSteps).
    - ``organizes`` — ORGANIZES/MOC hierarchy coverage.
    - ``lateral_edge_count`` / ``lateral_density`` — semantic/associative lateral
      edges among knowledge nodes, and their edges-per-Ku density.
    - ``enablement_edge_count`` — ENABLES/ENABLED_BY edges, surfaced separately
      (not folded into lateral) for transparency.
    - ``practice_coverage`` — fraction of PathSteps anchoring ≥1 CURRICULUM-scoped
      Exercise (PERSONAL/ASSIGNED/ASSESSMENT templates are learner/teacher practice,
      not corpus authoring, so they don't count).
    - ``gds_readiness_score`` — composite 0.0-1.0; ``gds_ready`` crosses the
      configured threshold. ``flags`` are human-readable authoring-guidance lines.
    """

    # Node counts
    total_kus: int
    total_path_steps: int
    total_learning_paths: int
    total_exercises: int
    # Degree distribution (all incident edges)
    avg_ku_degree: float
    max_ku_degree: int
    orphan_ku_count: int
    orphan_fraction: float
    orphan_kus: list[KnowledgeOrphanKu]
    # PathSteps composing no Ku — content defects (every legitimate step teaches Kus)
    ku_less_step_count: int
    ku_less_steps: list[KnowledgeKuLessStep]
    # Structural coverage slices
    composition: KnowledgeCoverageMetric
    prerequisite_dag: KnowledgeCoverageMetric
    dag_max_depth: int
    organizes: KnowledgeCoverageMetric
    lateral_edge_count: int
    lateral_density: float
    enablement_edge_count: int
    # Practice loop coverage
    exercise_count: int
    path_steps_with_exercise: int
    practice_coverage: float
    # Curriculum explicitly marked ``publication_state: draft``. Included in
    # the totals above, reported separately — the gauge guides the AUTHOR, so
    # it shows unfinished work rather than hiding it.
    draft_curriculum_count: int
    # Composite readiness + authoring guidance
    gds_readiness_score: float
    gds_ready: bool
    flags: list[str]
    # Embedding coverage (retrievability) — present only when the coverage
    # probe is wired into KnowledgeHealthService; NotRequired keeps every
    # renderer valid when it is not.
    embedding_coverage: NotRequired[EmbeddingCoverageReport]


class KnowledgeHealthRaw(TypedDict):
    """Raw structural facts the KnowledgeHealthBackend measures in one round-trip.

    Pure graph measurement — the KnowledgeHealthService derives coverage ratios,
    the composite readiness score, and the authoring flags from these fields.
    """

    total_kus: int
    total_path_steps: int
    total_learning_paths: int
    total_exercises: int
    avg_ku_degree: float
    max_ku_degree: int
    orphan_ku_count: int
    orphan_kus: list[KnowledgeOrphanKu]
    ku_less_step_count: int
    ku_less_steps: list[KnowledgeKuLessStep]
    composition_edge_count: int
    composed_ku_count: int
    prerequisite_edge_count: int
    dag_ku_count: int
    dag_max_depth: int
    organizes_edge_count: int
    organized_ku_count: int
    lateral_edge_count: int
    enablement_edge_count: int
    path_steps_with_exercise: int
    # Curriculum nodes explicitly marked ``publication_state: draft``. Included
    # in the totals above, not subtracted from them — the gauge is authoring
    # guidance, so this reports "N of the measured corpus is not published yet"
    # rather than hiding unfinished work from its own author.
    draft_curriculum_count: int


# ============================================================================
# FORM SUBMISSION ACCESS + AUDIENCE MIGRATION ROWS
# ============================================================================


class TeacherSubmissionAccessRow(TypedDict):
    """One grant of teacher access to a form submission (the Model B gate).

    The *presence* of a row is the verdict; ``group_uid`` only says which
    classroom granted it, and is ``None`` when a direct ``SHARES_WITH`` did.
    Callers must branch on emptiness, never on this field being set.
    """

    group_uid: str | None


class UnaudiencedSubmissionRow(TypedDict):
    """A form submission carrying no share edges, and who owns it.

    The audience-backfill's work list. Deliberately excludes submissions that
    already name an audience — widening an explicit one would leak answers to
    teachers the submitter did not pick.
    """

    submission_uid: str
    owner_uid: str


class BackfilledGroupRow(TypedDict):
    """A group a submission's audience backfill shared it with."""

    group_uid: str


@dataclass(frozen=True, slots=True)
class TemplateSubmissionRow:
    """One submission to a form template, and who sent it.

    The submitter is the user who owns the submission. Both names are ``None`` for a
    submission no user owns, and ``submitter_name`` for a user with no display name.
    """

    submission: FormSubmission
    submitter_uid: str | None
    submitter_name: str | None


# ============================================================================
# Activity Page Links (ADR-090 §2)
# ============================================================================


class EntityConnection(TypedDict):
    """One linked entity on an Activity page, under the page's name for the link.

    Produced by ``ConnectionFetchOperations.fetch_entity_connections``; one row
    per far end per heading, in the order of the domain's page views.

    ``inferred`` is True for a link the grounding pass inferred
    (``APPLIES_KNOWLEDGE {inferred: true}``) and False for one someone made;
    ``confidence`` is the similarity it was inferred at, None on any link not
    inferred.
    """

    heading: str  # the viewing domain's name for the link (``page_heading``)
    rel_type: str  # the stored edge type
    connected_uid: str
    title: str
    connected_type: str  # the far end's entity_type value ("goal", "ku", ...)
    inferred: bool
    confidence: float | None


# ============================================================================
# EXPLICIT EXPORTS
# ============================================================================

__all__ = [
    # Activity Performance Analytics Result Types
    "KuUsageSummary",
    "KuDomainInsights",
    "TaskPerformanceMetrics",
    "TaskPerformanceTrends",
    "TaskOptimizationOpportunity",
    "TaskLearningState",
    "TaskAnalyticsMetadata",
    "TaskPerformanceAnalytics",
    "GoalAnalyticsSummary",
    "GoalPerformanceAnalytics",
    "HabitAnalyticsSummary",
    "HabitLearnedInsights",
    "HabitLearningState",
    "HabitPerformanceAnalytics",
    "EventAnalyticsSummary",
    "EventPerformanceAnalytics",
    "ChoiceAnalyticsSummary",
    "ChoicePerformanceAnalytics",
    "PrincipleAnalyticsSummary",
    "PrinciplePerformanceAnalytics",
    # Cypher Parameters
    "CypherParams",
    # Query Building Types
    "WhereClauseSpec",
    "OrderBySpec",
    "PaginationSpec",
    # Response/Context Types
    "CapacityWarnings",
    "GraphContextResult",
    "OverdueTasksWarning",
    "WorkloadWarning",
    "PrerequisiteChainRow",
    "PrerequisiteChainNode",
    "PrerequisiteChainData",
    "IntelligenceResult",
    "ListContext",
    # User Context Service Response Types - Nested Structures
    "DashboardTasksOverview",
    "DashboardGoalsOverview",
    "DashboardHabitsOverview",
    "DashboardEventsOverview",
    "DashboardLearningOverview",
    "DashboardCapacityInfo",
    "PathStepPrediction",
    "PredictionsData",
    # User Context Service Response Types - Summary Structures
    "ContextAlert",
    "TopPriorities",
    "KeyMetrics",
    "ContextInsights",
    # User Context Service Response Types - Main Response Types
    "ContextDashboard",
    "ContextSummary",
    # Auth Result Types
    "SignUpResult",
    "SignInResult",
    "SessionIdentity",
    "DisplayNameSaved",
    # Teacher Review Result Types
    "ReviewQueueItem",
    # Sharing Result Types
    "ReviewStanding",
    "SharedWithMeItem",
    "SubmissionDetailResult",
    "TeacherDashboardStats",
    # Knowledge Intelligence Result Types
    "KnowledgeSuggestionsResult",
    "KnowledgeGenerationResult",
    "LearningOpportunitiesResult",
    # Life Path Result Types
    "LpMatchResult",
    "LpMatches",
    "LifePathRecommendationItem",
    "DailyFocusResult",
    "LifePathAlignmentResult",
    "LifePathStatus",
    "LifePathRecommendation",
    "LifePathDesignation",
    # Lateral Relationship Result Types
    "LateralRelationshipItem",
    "DerivedSiblingItem",
    "BlockingChainResult",
    "RelationshipGraphData",
    # Activity Report Result Types
    "AnnotationResult",
    "AnnotationState",
    "PrivacySummary",
    # User Context Field Types
    "UnsubmittedExerciseItem",
    "PendingRevisedExerciseItem",
    "RichEntityItem",
    "RichKnowledgeUnitItem",
    "RichLearningPathItem",
    "RichPathStepItem",
    "GroupSummary",
    "CrossDomainInsightItem",
    "CrossDomainInsightsData",
    # Intelligence Protocol Result Types
    "KnowledgePrerequisiteItem",
    "KnowledgePrerequisitesResult",
    # Visualization Result Types
    "ChartJsDataset",
    "ChartJsData",
    "ChartJsConfig",
    "GanttConfig",
    # Teacher Review Result Types
    "ReportSubmitResult",
    "RevisionRequestResult",
    "ReportApprovalResult",
    "ExerciseWithSubmissionCounts",
    "SubmissionForExercise",
    "StudentSummaryItem",
    "StudentSubmissionItem",
    "TeacherGroupStats",
    # Submission/Report Result Types
    "ReportSummary",
    "LearningLoopChain",
    "SubmissionChain",
    # System Health Result Types
    "SystemInfoResult",
    "HealthSummaryResult",
    "AlertCheckResult",
    "ComponentHealthStatus",
    "SystemHealthStatus",
    "HealthCheckerValidationResult",
    "HealthCheckValidation",
    # Finance Stats Result Types
    "InvoiceStats",
    # Domain Stats Result Types
    "TaskStats",
    "GoalStats",
    "GoalsAchievedCount",
    "HabitStats",
    "EventStats",
    "ChoiceStats",
    "PrincipleStats",
    # Task Hierarchy Result Types
    "EntityHierarchy",
    "ParentProgressResult",
    # Curriculum Backend Result Types
    "OrganizerResult",
    "RootOrganizerResult",
    "ReadyToLearnResult",
    "LearningGapResult",
    "ReinforcementCandidateResult",
    "UserMasteryResult",
    "PrereqMasteryResult",
    "LearningRecommendationResult",
    "SemanticSearchChunkResult",
    "ReferenceChunkHit",
    "RequiredKnowledgeResult",
    "CurriculumExerciseResult",
    "RevisionChainResult",
    # Notification Backend Result Types
    "NotificationRow",
    # PS Backend Result Types
    # PS Intelligence Result Types
    "PsDomainInsights",
    "PsKuSubstanceRow",
    "PsUserSubstanceResult",
    # PsIntelligenceBackendOperations raw Cypher rows
    "PsPrerequisiteStepUidsRow",
    "PsPracticeCountsRow",
    "PsGuidanceCountsRow",
    "PsPrerequisiteStatusRow",
    "StepHoldRow",
    "StepStartRow",
    "KuStudyStartRow",
    "PsTaughtKuRow",
    # LP Intelligence Result Types
    "LpDomainInsights",
    "LpPathOverview",
    "LpCompletionStrategy",
    "LpPrerequisiteValidation",
    "LpBlockerAnalysis",
    "LpPathRecommendation",
    "LpRecommendedStep",
    # Life Path Nested Types
    "VisionData",
    "DesignationData",
    "LifePathDesignationRow",
    "AlignmentDimensions",
    # Lateral Relationship Backend Result Types
    "LateralRelationshipRow",
    "SemanticLinkRow",
    "SemanticReadingRow",
    "LinkOfTypeRow",
    "SemanticBridgeRow",
    "TransitiveInferenceRow",
    "AttachedTemplateRow",
    "SiblingRow",
    "CousinRow",
    "BlockingChainRow",
    "RelationshipGraphRow",
    # Journal Result Types
    "CleanupStats",
    # Ingestion Result Types
    "EntityContentRow",
    "RenameIdentityRow",
    # PS AI Service Result Types
    "StepApplicationsResult",
    "StepLearningSequenceItem",
    "StepLearningSequenceResult",
    # Ku Intelligence Result Types
    "KuUserSubstanceResult",
    # PS Template Validation Types
    "Violation",
    # Knowledge-Health Instrument Types (ADR-080 Horizon-1)
    "KnowledgeOrphanKu",
    "KnowledgeCoverageMetric",
    "KnowledgeHealthReport",
    "KnowledgeHealthRaw",
    # Embedding-Coverage Gauge Types (retrievability)
    "EmbeddingLabelCoverage",
    "EmbeddingCoverageReport",
    # FormSubmission Access + Audience Migration Rows
    "TeacherSubmissionAccessRow",
    "UnaudiencedSubmissionRow",
    "BackfilledGroupRow",
    "TemplateSubmissionRow",
    # Activity Page Links
    "EntityConnection",
]
