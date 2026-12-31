"""
Curriculum Protocols - Consistent Protocol Hierarchy for KU, PS, LP
====================================================================

*Last updated: 2026-07-26*

This module provides a CONSISTENT protocol hierarchy for the three
curriculum domains (KU, PS, LP) plus Exercise, parallel to BackendOperations
for Activity domains.

Any entity can organize other entities via ORGANIZES relationships (emergent identity).
Organization methods are part of PsOperations protocol.

Design Principle: "Curriculum domains follow the same patterns as Activity domains"
-------------------------------------------------------------------------------

The Three Curriculum Domains + Exercise:
    - KU (Point topology): Atomic knowledge unit
    - PS (Edge topology): Sequential step aggregating KUs
    - LP (Path topology): Complete learning sequence of PSs
    - Exercise (Template): LLM instruction template for student submissions

Protocol Hierarchy:
    - CurriculumOperations[T]: Base protocol inheriting BackendOperations
    - PsOperations: Extends CurriculumOperations[PathStep] with PS-specific methods
    - LpOperations: Extends CurriculumOperations[LearningPath] with LP-specific methods
    - ExerciseOperations: Standalone protocol for Exercise instruction templates
      (ROUTE-facing — the backend-facing half is ExerciseBackendOperations below)

Narrow ``*BackendOperations`` slices (July / August 2026) — each is what exactly one
service types ``self.backend`` against, so a wide protocol's unrelated methods
are not advertised at that seam:
    - PsOrganizesBackendOperations   → PsOrganizationService
    - PsProgressBackendOperations    → PsProgressService
    - PsIntelligenceBackendOperations → PsIntelligenceService
    - LpProgressBackendOperations    → LpProgressService (LpOperations inherits it)
    - ExerciseBackendOperations      → ExerciseService (August 2026)
``LpOperations`` and ``PsOperations`` both inherit their slices, keeping one
source for those signatures. ``PsIntelligenceBackendOperations`` still stands
alone — ``PsIntelligenceService`` types ``self.backend`` against
``BackendOperations[PathStep]`` and takes that slice as a *separate* handle.

``PsOperations`` is a BACKEND protocol, single-layer: it declares
``execute_query``, ``find_by``, ``list_steps_raw`` and the other persistence
methods ``PsBackend`` satisfies, and the ``PsService`` facade shares few of its
public callable names. A consumer that needs one read of the facade
types against a narrow protocol such as ``EntityLookup``
(``core/services/askesis/types.py``), never against ``PsOperations``.
See: /docs/patterns/BACKEND_OPERATIONS_ISP.md

Protocol Hierarchy
------------------
    CurriculumOperations[T] ← Base for the PS and LP backends
        ├── Inherits: BackendOperations[T] (CRUD, relationships, traversal)
        └── Inherits: GraphRelationshipOperations (get_related_uids, count_related)

    PsOperations(CurriculumOperations[PathStep], Protocol)
    LpOperations(CurriculumOperations[LearningPath], Protocol)

Each declares what its ``*Backend`` adapter defines and nothing more;
``tests/unit/adapters/test_backend_protocol_conformance.py`` holds every domain
backend to its protocol, so a member with no implementation fails there.

Return Type Consistency
-----------------------
ALL methods return Result[T] - no raw dicts, no None returns for not-found.
This aligns with Activity domain patterns per CLAUDE.md.

Usage
-----
    from core.ports import PsOperations

    class PsCoreService(BaseService[PsOperations, PathStep]):
        _config = create_curriculum_domain_config(
            model_class=PathStep,
            search_fields=("title", "intent", "description"),
        )

See Also
--------
- /core/ports/base_protocols.py - BackendOperations hierarchy
- /core/ports/domain_protocols.py - Activity domain protocols
- /docs/architecture/CURRICULUM_GROUPING_PATTERNS.md - Curriculum architecture
- /docs/domains/moc.md - MOC architecture (KU-based since January 2026)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from core.models.enums.activity_enums import ActivitySortKey
from core.models.type_hints import Neo4jProperties, UserUID
from core.ports.query_types import (
    CitedResource,
    CurriculumExerciseResult,
    EnrollmentProgressGapRow,
    KuEdgeRow,
    KuEmbeddingRow,
    KuStudyStartRow,
    LearningGapResult,
    LearningRecommendationResult,
    LinkOfTypeRow,
    LpKnowledgeScopeSummary,
    MasteredWriteRow,
    OrganizerResult,
    PrereqMasteryResult,
    PsGuidanceCountsRow,
    PsKnowledgeSummaryResult,
    PsPracticeCountsRow,
    PsPrerequisiteStatusRow,
    PsPrerequisiteStepUidsRow,
    PsStepTaughtKuUidsRow,
    PsTaughtKuRow,
    ReadyToLearnResult,
    ReinforcementCandidateResult,
    RequiredKnowledgeResult,
    RevisionChainResult,
    RevisionStanding,
    RootOrganizerResult,
    SemanticBridgeRow,
    StepHoldRow,
    StepMasteryGapRow,
    StepStartRow,
    TransitiveInferenceRow,
    UserMasteryResult,
    UserProgressResult,
)

from .base_protocols import BackendOperations, GraphRelationshipOperations

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.infrastructure.relationships.semantic_relationships import (
        SemanticRelationshipType,
    )
    from core.models.context_types import ContextualExercise
    from core.models.entity import Entity
    from core.models.enums.neo_labels import NeoLabel
    from core.models.exercises.exercise import Exercise
    from core.models.exercises.revised_exercise import RevisedExercise
    from core.models.ku.ku import Ku
    from core.models.pathways.learning_path import LearningPath
    from core.models.pathways.path_step import PathStep
    from core.models.protocols.domain_model_protocol import DomainModelProtocol
    from core.models.relationship_names import RelationshipName
    from core.services.user.unified_user_context import RichUserContext
    from core.utils.result_simplified import Result


# =============================================================================
# CURRICULUM BASE PROTOCOL
# =============================================================================


@runtime_checkable
class CurriculumOperations[T: "DomainModelProtocol"](
    BackendOperations[T], GraphRelationshipOperations, Protocol
):
    """
    Base protocol for the PS and LP backends.

    Inherits:
        - BackendOperations[T]: Full CRUD, relationships, traversal, search
        - GraphRelationshipOperations: get_related_uids(), count_related()

    Declares nothing of its own. ``KuOperations`` extends ``BackendOperations``
    directly. A step's or path's content, prerequisites and hierarchy are read
    through its service (``get_with_content``, ``get_prerequisite_chain``) and its
    registry keys, not through a method of this port.

    Type Parameter:
        T: The domain model (PathStep or LearningPath)
    """


# =============================================================================
# INTERACTION PROTOCOLS
# =============================================================================


@runtime_checkable
class KuInteractionOperations(Protocol):
    """
    Protocol for KU interaction tracking (pedagogical search support).

    Tracks user interactions with knowledge units for self-directed learning.
    State progression: NONE -> VIEWED -> IN_PROGRESS -> MASTERED
    """

    async def record_view(
        self,
        user_uid: UserUID,
        ku_uid: str,
        time_spent_seconds: int = 0,
    ) -> Result[bool]:
        """Record that a user viewed a knowledge unit."""
        ...

    async def mark_in_progress(self, user_uid: UserUID, ku_uid: str) -> Result[bool]:
        """Mark a KU as in-progress for the user."""
        ...

    async def get_user_progress(self, user_uid: UserUID, ku_uid: str) -> Result[UserProgressResult]:
        """Get user's progress on a specific KU."""
        ...


# =============================================================================
# DOMAIN-SPECIFIC PROTOCOLS
# =============================================================================


@runtime_checkable
class KnowledgeContextOperations(Protocol):
    """PS-oriented knowledge-context reads over a set of source UIDs.

    Service consumer: ContextRetriever (Askesis bundle assembly)
    Implementation: the ``_KnowledgeContextMixin`` half of ``PsBackend``

    A deliberately narrow slice, not ``PsOperations``: the retriever calls
    exactly these two reads, and the wider protocol carries row-type drift
    that has nothing to do with them.

    Note the batch shape — ``get_cited_resources`` here takes a LIST of source
    UIDs, unlike the single-UID ``KuOperations.get_cited_resources``. The two
    are separate implementations on purpose; see that method's docstring.
    """

    async def get_cited_resources(
        self, source_uids: list[str], limit: int = 20
    ) -> Result[list[CitedResource]]:
        """Curated Resources cited by any of the given sources via CITES_RESOURCE."""
        ...

    async def get_ku_lateral_edges(
        self, ku_uids: list[str], limit: int = 20
    ) -> Result[list[Neo4jProperties]]:
        """Ku↔Ku lateral edges touching any of the given KUs, either endpoint."""
        ...


class KuOperations(BackendOperations["Ku"], Protocol):
    """
    Knowledge Unit (KU) specific operations.

    Extends BackendOperations with KU-specific methods for:
    - Reverse traversal (PathSteps using this KU)
    - Namespace and alias search
    - Substance tracking
    - Relationship queries (related, broader, narrower, etc.)
    - Prerequisite and dependency analysis
    - Learning state management (IN_PROGRESS, MASTERED)

    Neo4j: KU nodes are :Entity:Ku{entity_type='ku'}
    UID Format: "ku.{ns}.{slug}" (authored in the content vault)
    """

    # =========================================================================
    # REVERSE TRAVERSAL
    # =========================================================================

    async def get_path_steps_using(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get all PathSteps that use this atomic Ku via USES_KU."""
        ...

    async def get_cited_resources(self, ku_uid: str) -> Result[list[CitedResource]]:
        """Get the curated Resources this Ku cites via CITES_RESOURCE.

        One ``CitedResource`` per citation, the Resource with the edge's
        ``locator``. Implementation: ``KuBackend.get_cited_resources``
        (the entity-agnostic ``_KnowledgeContextMixin`` variant is PS-oriented
        and is not mixed into the lightweight Ku backend).
        """
        ...

    async def get_usage_summary(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Count path steps using, training, and organized children."""
        ...

    async def get_organization_depth(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get depth of the ORGANIZES tree below this Ku."""
        ...

    # =========================================================================
    # ALIAS SEARCH
    # =========================================================================

    async def search_by_alias(self, alias: str) -> Result[list[Ku]]:
        """The published Kus holding an alias that contains ``alias``, case ignored, by title."""
        ...

    async def get_published_titles(self, uids: list[str]) -> Result[list[Neo4jProperties]]:
        """The ``uid`` / ``title`` rows of the published Kus among ``uids`` — one read.

        A uid naming no Ku, or a Ku marked draft, has no row: the read withholds
        unfinished curriculum the way every learner-facing listing does.
        """
        ...

    async def list_library(self, limit: int) -> Result[tuple[list[Ku], int]]:
        """The first ``limit`` published Kus, oldest first, and the published total."""
        ...

    async def nous_subtopic_pairs(self) -> Result[list[Neo4jProperties]]:
        """Distinct co-occurring (nous, nous_subtopic) pairs across :Ku + :PathStep."""
        ...

    # =========================================================================
    # SUBSTANCE METRICS
    # =========================================================================

    async def batch_increment_substance(
        self,
        knowledge_uids: list[str],
        metric: str,
        timestamp_field: str,
        timestamp_str: str,
    ) -> Result[int]:
        """Atomically increment a substance metric for multiple knowledge entities.

        Grain-agnostic: each uid may name a Ku or a PathStep, and PathSteps
        composing a named Ku are credited once each. A uid naming any other
        node writes nothing.
        """
        ...

    async def increment_substance(
        self,
        knowledge_uid: str,
        metric: str,
        timestamp_field: str,
        timestamp_str: str,
    ) -> Result[int]:
        """Atomically increment a substance metric for one knowledge entity.

        Grain-agnostic: the uid may name a Ku or a PathStep, and PathSteps
        composing a named Ku are credited once each. A uid naming any other
        node writes nothing.
        """
        ...

    # =========================================================================
    # RELATIONSHIP QUERIES
    # =========================================================================

    async def get_related_knowledge_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get related knowledge units (RELATED_TO relationship)."""
        ...

    async def get_broader_concept_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get broader concepts (HAS_BROADER relationship)."""
        ...

    async def get_narrower_concept_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get narrower concepts (HAS_NARROWER relationship)."""
        ...

    async def get_learning_path_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get learning paths containing this KU."""
        ...

    async def get_applying_task_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get tasks applying this knowledge."""
        ...

    async def get_practicing_event_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get events practicing this knowledge."""
        ...

    async def get_reinforcing_habit_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get habits reinforcing this knowledge."""
        ...

    # =========================================================================
    # PREREQUISITE & DEPENDENCY QUERIES
    # =========================================================================

    async def get_unmastered_prerequisites(
        self, ku_uid: str, user_uid: UserUID
    ) -> Result[list[Neo4jProperties]]:
        """Get unmastered prerequisites for a knowledge unit (depth 1..3)."""
        ...

    async def count_dependents(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Count entities that depend on this knowledge unit via REQUIRES_KNOWLEDGE."""
        ...

    # =========================================================================
    # LEARNING STATE
    # =========================================================================

    async def mark_in_progress(
        self, user_uid: UserUID, ku_uid: str, cap: int = 5
    ) -> Result[list[KuStudyStartRow]]:
        """Mark a published Ku as actively being studied (IN_PROGRESS), enforcing the cap."""
        ...

    async def mark_mastered(
        self,
        user_uid: UserUID,
        ku_uid: str,
        mastery_score: float = 0.7,
        method: str = "self_report",
    ) -> Result[list[MasteredWriteRow]]:
        """Mark a Ku as understood/mastered by the user; the higher score wins.

        Returns the stored score and ``was_mastered`` — whether the edge already
        existed — so the caller publishes on the transition only.
        """
        ...

    async def get_ku_learning_state(
        self, user_uid: UserUID, ku_uid: str
    ) -> Result[list[Neo4jProperties]]:
        """Get user's learning state for a Ku (IN_PROGRESS, MASTERED, MARKED_AS_READ)."""
        ...

    async def count_studying_kus(self, user_uid: UserUID) -> Result[list[Neo4jProperties]]:
        """Count Kus the user has marked as studying."""
        ...

    async def get_user_learning_states(self, user_uid: UserUID) -> Result[list[Neo4jProperties]]:
        """Get all Kus with their learning state for a user."""
        ...


@runtime_checkable
class PsOrganizesBackendOperations(Protocol):
    """ORGANIZES relationship reads — the backend-layer slice.

    MOC is emergent identity: any Entity with outgoing ORGANIZES edges is an
    organizer. This ISP slice is what ``PsOrganizationService`` types
    ``self.backend`` against — deliberately narrow, and deliberately *backend*
    layer. ``PsOperations`` inherits it, so these four signatures have one
    source. The service's own ``get_organization_view`` composes these reads with
    ``PsCoreService`` lookups and is NOT a backend operation; declaring it on a
    backend protocol is what made the wider contract unsatisfiable.

    Implementation: ``_OrganizesMixin`` (shared with ``UserEntryBackend`` —
    see ``UserEntryOrganizesOperations`` for that domain's read-only slice).
    """

    async def is_organizer(
        self, entity_uid: str, *, child_types: Sequence[str] | None = None
    ) -> Result[bool]:
        """Check if an entity has organized children, counting only ``child_types`` when given."""
        ...

    async def get_organized_children(
        self,
        parent_uid: str,
        limit: int | None = None,
        *,
        child_types: Sequence[str] | None = None,
    ) -> Result[list[OrganizerResult]]:
        """Direct ORGANIZES children of an entity, ordered by position.

        ``child_types`` scopes the children by ``entity_type`` — the shared-content
        caller's guard against returning a user-owned entity.
        """
        ...

    async def find_organizers(
        self, entity_uid: str, *, organizer_types: Sequence[str] | None = None
    ) -> Result[list[OrganizerResult]]:
        """Find all parent entities that organize the given entity, scoped by ``entity_type``."""
        ...

    async def list_root_organizers(
        self, limit: int = 50, *, root_types: Sequence[str] | None = None
    ) -> Result[list[RootOrganizerResult]]:
        """List entities that organize others but are not themselves organized, scoped by ``entity_type`` — roots and their counted children alike."""
        ...


@runtime_checkable
class PsProgressBackendOperations(Protocol):
    """KU → PathStep progress reads — the backend-layer slice.

    ``PsProgressService`` reacts to ``KnowledgeMastered`` and recomputes PathStep
    progress from these two reads only. Signatures are lifted from ``PsBackend``
    itself — which is also where ``PsOperations`` gets them, since it inherits
    this slice rather than re-declaring it (2026-08-20). Both layers are the
    backend layer; the "dual-layer" reading this docstring used to carry was
    measured false. See the ``PsOperations`` class docstring.
    """

    async def find_path_steps_for_ku(self, ku_uid: str) -> Result[list[str]]:
        """Find all PathStep UIDs that contain a given KU."""
        ...

    async def get_ku_completion_progress(
        self, ps_uid: str, user_uid: UserUID
    ) -> Result[Neo4jProperties]:
        """Return total and mastered KU counts for PathStep progress."""
        ...


@runtime_checkable
class PsIntelligenceBackendOperations(Protocol):
    """Persistence port for PathStep readiness / practice / guidance reads.

    ``PsIntelligenceService`` composes these reads into readiness assessment,
    practice-completeness scoring and per-learner substance. All the Cypher lives below the
    boundary in ``adapters/persistence/neo4j/ps_intelligence_backend.py``
    (ADR-044); the backend is built at the composition root and injected, so the
    service never imports the adapter (SKUEL022).

    Signatures are a 1:1 mirror of ``PsIntelligenceBackend``'s entire public
    surface — the class exists solely to serve this one service, so the slice and
    the class coincide. Each read declares a per-query ``Ps*Row`` TypedDict keyed
    to its RETURN clause; the service aggregates the rows into the
    ``*Result``/``*Analytics`` shapes it returns. The row types bind every
    *consumer* statically, but a Cypher alias rename cannot be caught by typing —
    the adapter's ``_to_*_rows`` processors enforce that at runtime instead.
    """

    async def fetch_prerequisite_step_uids(
        self, ps_uid: str
    ) -> Result[list[PsPrerequisiteStepUidsRow]]:
        """Return a single row with ``prereq_uids`` (collected REQUIRES_STEP targets)."""
        ...

    async def fetch_prerequisite_statuses(
        self, ps_uid: str, user_uid: str | None, depth: int
    ) -> Result[list[PsPrerequisiteStatusRow]]:
        """Return a row per published prerequisite in a PathStep's chain, nearest-first."""
        ...

    async def is_published_step(self, ps_uid: str) -> Result[bool]:
        """True if the uid names a published PathStep."""
        ...

    async def fetch_practice_counts(self, ps_uid: str) -> Result[list[PsPracticeCountsRow]]:
        """Return per-domain practice-opportunity counts for a PathStep."""
        ...

    async def fetch_guidance_counts(self, ps_uid: str) -> Result[list[PsGuidanceCountsRow]]:
        """Return principle/choice guidance counts for a PathStep."""
        ...

    async def has_prerequisites(self, ps_uid: str) -> Result[bool]:
        """True if the PathStep has REQUIRES_STEP or REQUIRES_KNOWLEDGE edges."""
        ...

    async def has_guidance(self, ps_uid: str) -> Result[bool]:
        """True if the PathStep has principle or choice guidance edges."""
        ...

    async def has_practice_opportunities(self, ps_uid: str) -> Result[bool]:
        """True if the PathStep has any of the 6 activity-domain practice edges."""
        ...

    async def fetch_taught_kus(self, ps_uid: str) -> Result[list[PsTaughtKuRow]]:
        """Return a row per KU taught by a PathStep, ordered by title."""
        ...

    async def fetch_taught_ku_uids_for_steps(
        self, ps_uids: list[str]
    ) -> Result[list[PsStepTaughtKuUidsRow]]:
        """Return one ``(ps_uid, ku_uids)`` row per requested PathStep.

        Uid-only batched form of :meth:`fetch_taught_kus`. A step teaching no Ku still
        gets a row, with an empty list.
        """
        ...


@runtime_checkable
class PsOperations(
    CurriculumOperations["PathStep"],
    PsOrganizesBackendOperations,
    PsProgressBackendOperations,
    Protocol,
):
    """
    PathStep (PS) persistence operations — the BACKEND layer.

    Despite the ``*Operations`` suffix, this is a backend protocol, not the
    route-facing kind CLAUDE.md's naming table describes. So are its siblings
    ``KuOperations`` and ``LpOperations``: this one and ``LpOperations`` extend
    ``CurriculumOperations[T]`` → ``BackendOperations[T]``, ``KuOperations``
    extends ``BackendOperations["Ku"]`` directly, and all three are satisfied
    by their ``*Backend`` adapter and by no service. Renaming the
    trio to ``*BackendOperations`` is a live naming question, deliberately not
    taken here (Mike's ruling, 2026-08-20: state the layer, don't rename).

    Type ``self.backend`` against this. Do NOT type a handle that receives the
    ``PsService`` facade against it — the facade implements few of its members. A
    collaborator that only needs to look an entity up wants
    a narrow slice (see ``EntityLookup`` in ``core/services/askesis/types.py``),
    and one that needs the facade should say ``PsService`` (facades are
    concrete to their callers — CLAUDE.md § Protocol-Based Architecture).

    Inherits two narrow backend slices so their signatures have one source:
    ``PsOrganizesBackendOperations`` (ORGANIZES) and
    ``PsProgressBackendOperations`` (KU → PathStep progress).

    Neo4j: PS nodes are :Entity:PathStep{entity_type='path_step'}
    UID Format: "ps.{namespace}.{slug}" (e.g., "ps.python.async-basics")
    """

    # =========================================================================
    # KNOWLEDGE RELATIONSHIPS (CONTAINS_KNOWLEDGE edges — written at ingestion)
    # =========================================================================

    async def get_knowledge_summary(self, ps_uid: str) -> Result[PsKnowledgeSummaryResult]:
        """Aggregate count and UIDs of knowledge in this step."""
        ...

    async def nous_subtopic_pairs(self) -> Result[list[Neo4jProperties]]:
        """Distinct co-occurring (nous, nous_subtopic) pairs on :PathStep."""
        ...

    # =========================================================================
    # SEARCH QUERIES
    # =========================================================================

    async def get_standalone_steps(self, limit: int = 50) -> Result[list[PathStep]]:
        """Get PathStep nodes not belonging to any learning path."""
        ...

    async def get_prioritized_steps(
        self, user_uid: UserUID, limit: int = 20
    ) -> Result[list[PathStep]]:
        """Get PathStep nodes prioritized by user context."""
        ...

    # =========================================================================
    # ORGANIZATION (ORGANIZES relationships)
    # =========================================================================
    # Inherited verbatim from ``PsOrganizesBackendOperations`` — one source for
    # the four signatures (backend shapes, never the facade's; see the class
    # docstring).

    # =========================================================================
    # PRACTICE + AI    # =========================================================================

    async def find_kus_practiced_by_event(
        self, event_uid: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {knowledge_uid}
        """Find knowledge UIDs practiced by a completed event via APPLIES_KNOWLEDGE."""
        ...

    async def increment_practice_count(
        self, knowledge_uid: str, occurred_at: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {new_count}
        """Increment practice count and update last_practiced_date."""
        ...

    # Chunk-level vector search lives on VectorSearchBackend, not on the
    # PathStep backend — see core/ports/vector_search_protocols.py
    # (semantic_search_chunks) and adapters/persistence/neo4j/vector_search_backend.py.

    # NOTE: find_similar_by_keywords and search_by_keywords removed 2026-08-10
    # along with their _AdaptiveMixin implementations — see the NOTE there for
    # why. The removal stands; the reason recorded here was half wrong and is
    # corrected: the backend had dropped them, which is the whole argument, since
    # this is a backend protocol. The rest of the old note reasoned about a
    # ``PsService`` holder hitting AttributeError through
    # ``EntityExtractor.knowledge_service`` — that seam was never a facade seam
    # (see the class docstring), and the ``AskesisDeps.knowledge_service: Any``
    # laundering it blamed is exactly why the dual-layer claim went unfalsified
    # for a month. Keyword search for PathStep is SearchRouter →
    # SearchOperationsMixin.faceted_search.

    # =========================================================================
    # APPLICATION DISCOVERY    # =========================================================================

    async def find_connected_activities(
        self,
        ku_uid: str,
        user_uid: UserUID,
        node_label: NeoLabel,
        rel_types: list[RelationshipName | str],
        filters: dict[str, Any] | None = None,
        order_by: ActivitySortKey = ActivitySortKey.CREATED_AT,
        limit: int = 10,
        reverse_direction: bool = False,
        exclude_statuses: Sequence[str] | None = None,
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {entity_uid}
        """Find activity entities connected via graph relationships.

        ``exclude_statuses`` leaves out the activities in those statuses; one
        storing no status is kept.
        """
        ...

    async def find_path_steps_containing_ku(
        self, ku_uid: str, limit: int = 10
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {step_uid}
        """Find path steps that contain a KU via CONTAINS_KNOWLEDGE."""
        ...

    async def find_learning_paths_teaching_ku(
        self, ku_uid: str, limit: int = 10
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {path_uid}
        """Find learning paths that teach a KU via step chain."""
        ...

    # =========================================================================
    # CONTEXT    # =========================================================================

    async def find_ready_to_learn(
        self, mastered_uids: list[str], domain: str | None, limit: int
    ) -> Result[list[ReadyToLearnResult]]:
        """Find entities the user is ready to learn (prerequisites >= 70% met)."""
        ...

    async def find_learning_gaps(
        self, goal_uids: list[str], mastered_uids: list[str], limit: int
    ) -> Result[list[LearningGapResult]]:
        """Find entities required by goals but not mastered."""
        ...

    async def find_reinforcement_candidates(
        self, uids: list[str], active_goal_uids: list[str]
    ) -> Result[list[ReinforcementCandidateResult]]:
        """Get details + goal relevance for reinforcement candidates."""
        ...

    # =========================================================================
    # SEMANTIC READS
    # =========================================================================

    async def query_semantic_neighborhood(
        self,
        uid: str,
        semantic_types: list[SemanticRelationshipType],
        depth: int,
        min_confidence: float,
    ) -> Result[list[dict[str, Any]]]:  # boundary: variable-depth graph traversal
        """A curriculum node's semantic neighbourhood: published shared content, every hop."""
        ...

    async def query_relationships_by_type(
        self,
        uid: str,
        rel_name: str,
        direction: Literal["outgoing", "incoming", "both"] = "both",
        predicate: str | None = None,
    ) -> Result[list[LinkOfTypeRow]]:
        """A curriculum node's links of one edge type, narrowed to one reading when given.

        The far end is published shared content.
        """
        ...

    async def discover_semantic_bridges(
        self, uid: str, target_domain: str | None, limit: int
    ) -> Result[list[SemanticBridgeRow]]:
        """The nodes in other domains that meet ``uid`` at a shared concept by one edge type."""
        ...

    async def infer_transitive_relationships(
        self, uid: str, limit: int
    ) -> Result[list[TransitiveInferenceRow]]:
        """The nodes two links of one edge type from ``uid`` that ``uid`` does not link to."""
        ...

    # =========================================================================
    # GRAPH
    # =========================================================================

    async def query_user_mastery_for_prereqs(
        self, user_uid: UserUID, prereq_uids: list[str]
    ) -> Result[list[PrereqMasteryResult]]:
        """The MASTERED and IN_PROGRESS edges a user holds to the given nodes, one row each."""
        ...

    async def find_learning_recommendations(
        self, user_uid: UserUID, domain: str | None, limit: int
    ) -> Result[list[LearningRecommendationResult]]:
        """Find entities user is ready to learn based on mastery and prerequisites."""
        ...

    async def compute_hub_scores(
        self,
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {updated_count}
        """Compute and cache degree centrality hub scores."""
        ...

    async def query_foundational_knowledge(
        self, domain: str | None, min_hub_score: int, limit: int
    ) -> Result[list[PathStep]]:
        """The published path steps with the highest hub scores (foundational concepts)."""
        ...

    async def find_prerequisite_chain(
        self, uid: str, depth: int, min_confidence: float
    ) -> Result[list[Entity]]:
        """The ends of a node's REQUIRES_KNOWLEDGE chains, each the model of its type."""
        ...

    async def find_next_steps(self, uid: str, limit: int) -> Result[list[PathStep]]:
        """The published path steps that require this one, each once, in title order."""
        ...

    async def count_next_steps(self, uid: str) -> Result[int]:
        """How many published path steps require this one, with no page limit."""
        ...

    # =========================================================================
    # ADAPTIVE
    # =========================================================================

    async def query_user_masteries(self, user_uid: UserUID) -> Result[list[UserMasteryResult]]:
        """Query all MASTERED relationships with full metadata for a user."""
        ...

    async def query_prerequisite_uids(self, ps_uids: list[str]) -> Result[dict[str, list[str]]]:
        """REQUIRES_KNOWLEDGE targets of each given path step, one round trip; every requested uid is a key."""
        ...

    async def query_active_learning_paths(self, user_uid: UserUID) -> Result[list[LearningPath]]:
        """Query user's active/in-progress learning paths as typed models."""
        ...

    async def query_completed_learning_paths(
        self, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {lp_uid}
        """Query UIDs of completed learning paths for a user."""
        ...

    # =========================================================================
    # KU COMPLETION PROGRESS (the step's composed Kus)
    # =========================================================================
    # ``get_ku_completion_progress`` and ``find_path_steps_for_ku`` are inherited
    # from ``PsProgressBackendOperations`` — one source for both signatures.

    async def get_composed_ku_uids(self, ps_uid: str) -> Result[list[str]]:
        """The uids of the Kus a PathStep composes — the set its mastery is derived over."""
        ...

    # =========================================================================
    # CORE READS
    # =========================================================================

    async def get_step_with_knowledge(self, uid: str) -> Result[PathStep | None]:
        """Get a step (with its CONTAINS_KNOWLEDGE UIDs) as a typed model, or None."""
        ...

    async def list_steps_raw(
        self,
        path_uid: str | None,
        limit: int,
        offset: int,
        order_field: str,
        order_direction: str,
        user_uid: UserUID | None = None,
    ) -> Result[list[PathStep]]:
        """List steps (with knowledge UIDs) as typed models, with pagination and filters."""
        ...

    # =========================================================================
    # LEARNING STATE TRACKING (VIEWED / IN_PROGRESS / MASTERED / bookmarks)
    # =========================================================================
    # Per-user progress edges, consumed by PsMasteryService. The learner-door writes
    # (record_view, mark_in_progress, mark_as_learning, mark_as_read, create_bookmark)
    # land on a published PathStep only and return no row for any other uid — the
    # write admits its own far end; the service reports the empty result as the step
    # not being found.
    # These return raw Cypher rows the service interprets into UserKuProgress /
    # LearningState. The rows are genuinely heterogeneous — bool flags, counts,
    # UIDs, and Neo4j temporal objects (.to_native()) in one dict — so they use
    # the dict[str, Any] boundary shared by the raw-row methods above, not the
    # narrower Neo4jProperties value union (which cannot model the temporals).

    async def record_view(
        self, user_uid: UserUID, ku_uid: str, now: str, time_spent: int
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {view_count}
        """Record a user's visit to a published PathStep; repeat visits accumulate count and time spent.

        One view record per user/step pair, but NOT idempotent: every call
        increments the view count and adds to total time spent, so a retry
        double-counts engagement. The first-viewed timestamp is set once and
        survives later visits; the running view count comes back on the row.
        """
        ...

    async def mark_in_progress(
        self, user_uid: UserUID, ku_uid: str, now: str, cap: int
    ) -> Result[list[StepStartRow]]:
        """Put a published PathStep into the user's in-progress set while they hold
        fewer than ``cap`` steps, refreshing last activity; the cap is decided by the write.

        One record per user/step pair and safe to repeat — nothing accumulates, and
        the original start time and progress score survive. A step the user already
        holds takes no new slot: only the last-activity timestamp moves. A step the
        user mastered is left alone (``mastered``), and so is a new step past the cap
        (``capped``). Concurrent starts for one learner are decided one at a time, so
        they never hold more than ``cap`` between them. Admits no prerequisite check;
        the service gates the step before it writes.
        """
        ...

    async def mark_as_learning(self, user_uid: UserUID, ku_uid: str) -> Result[list[StepHoldRow]]:
        """Take back the user's mark as read on a step they hold in progress (Review again).

        Undertakes nothing: a step the user never started, and one they mastered, are
        left alone, and the row reports which (``held``, ``mastered``).
        """
        ...

    async def mark_as_read(self, user_uid: UserUID, ku_uid: str) -> Result[list[StepHoldRow]]:
        """Mark a published PathStep the user holds in progress as read.

        Idempotent — the original marked-at time survives a repeat. A step the user
        never started is left alone, and the row reports it (``held``, ``mastered``).
        """
        ...

    async def mark_mastered(
        self, user_uid: UserUID, entity_uid: str, now: str, mastery_score: float, method: str
    ) -> Result[list[MasteredWriteRow]]:
        """Record mastery of a Ku, or of a PathStep whose Kus are all mastered;
        the highest score ever reported always wins.

        One writer for both targets, so every MASTERED edge carries the same
        shape. Idempotent — a lower score never regresses the stored mastery
        or confidence, but the reporting method is always the most recent one.
        Retires the entity's IN_PROGRESS edge: mastery is the terminal state.
        Returns the score that ended up stored and whether the edge already
        existed (``was_mastered`` — the transition flag the publisher reads).
        """
        ...

    async def get_in_progress_path_step_uids(
        self, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {uid}
        """Get UIDs of PathSteps the user is enrolled in (IN_PROGRESS)."""
        ...

    async def check_bookmark(
        self, user_uid: UserUID, ku_uid: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {is_bookmarked}
        """Check whether a BOOKMARKED edge exists for a user/KU pair."""
        ...

    async def create_bookmark(
        self, user_uid: UserUID, ku_uid: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {success}
        """Bookmark a published PathStep for the user; idempotent, keeping the original
        bookmark time. One row when the bookmark stands."""
        ...

    async def delete_bookmark(
        self, user_uid: UserUID, ku_uid: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: no RETURN (empty rows)
        """Delete the BOOKMARKED edge for a user/KU pair."""
        ...

    async def get_learning_state_raw(
        self, user_uid: UserUID, ku_uid: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: flags + counts + Neo4j temporals
        """Fetch all user learning-state edges for one KU in a single query."""
        ...

    async def get_learning_states_batch_raw(
        self, user_uid: UserUID, ku_uids: list[str]
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {ku_uid, has_* flags}
        """Batch-fetch learning states for multiple KUs."""
        ...

    async def detect_path_step_completion(
        self, ku_uid: str, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {ps_uid, ps_title, all_ku_uids}
        """Find PathSteps whose KUs are all mastered after a KU-mastery event."""
        ...

    async def find_step_mastery_gaps(self) -> Result[list[StepMasteryGapRow]]:
        """Every (user, step) pair whose Kus are all mastered while the step's MASTERED edge is absent."""
        ...

    async def get_bookmarked_kus(
        self, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {ku_uid}
        """Get all bookmarked KU UIDs for a user."""
        ...

    async def get_all_user_knowledge_status(
        self, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:  # boundary: returns {uid, title, domain, status flags}
        """Get all Ku entities with per-user VIEWED/BOOKMARKED/MASTERED status."""
        ...


@runtime_checkable
class LpProgressBackendOperations(Protocol):
    """KU/PathStep → LearningPath progress reads — the backend-layer slice.

    ``LpProgressService`` reacts to ``KnowledgeMastered`` / ``PathStepCompleted``
    events and recomputes LP progress. It consumes exactly these three reads and
    the one enrollment write out of ``LpOperations``' ~90-method surface, so it
    types ``self.backend`` against the slice rather than the wide contract
    (BACKEND_OPERATIONS_ISP.md § "Introduce a Minimal Protocol, Have the Broad
    One Inherit It").

    Implementation: ``_LpProgressMixin`` (mixed into ``LpBackend``); signatures
    are lifted from the mixin itself. ``LpOperations`` inherits this slice, so
    the wide contract is unchanged for every other LP consumer.
    """

    async def get_paths_containing_ku(self, ku_uid: str) -> Result[list[str]]:
        """Get UIDs of all learning paths that include the given KU."""
        ...

    async def get_paths_containing_step(self, ps_uid: str) -> Result[list[str]]:
        """Get UIDs of all learning paths containing a given path step."""
        ...

    async def record_enrollment_progress(
        self, user_uid: UserUID, lp_uid: str, now: str
    ) -> Result[list[Neo4jProperties]]:
        """Recompute the learner's progress in the path and record it on the
        ENROLLED_IN edge, in one statement under its lock, flipping it to
        completed at 1.0; one row ``{prior_progress, was_completed, progress,
        total_kus, mastered_kus}``, or none when the user is not enrolled."""
        ...

    async def find_uninitialized_enrollments(self) -> Result[list[EnrollmentProgressGapRow]]:
        """Every enrollment whose progress was never recorded, across all users."""
        ...


@runtime_checkable
class LpOperations(CurriculumOperations["LearningPath"], LpProgressBackendOperations, Protocol):
    """
    Learning Path (LP) specific operations.

    Extends CurriculumOperations with LP-specific methods for:
    - Step sequencing and navigation
    - Progress and mastery tracking
    - Motivational alignment (goals, principles)
    - Milestone and checkpoint management

    Neo4j: LP nodes are :Entity:LearningPath{entity_type='learning_path'}
    UID Format: "lp.{namespace}.{slug}" (e.g., "lp.python.async-track")
    """

    # =========================================================================
    # STEP READS (HAS_STEP edges)
    # =========================================================================

    async def get_steps_raw(self, path_uid: str, depth: int = 1) -> Result[list[PathStep]]:
        """Get ordered steps as typed models."""
        ...

    # =========================================================================
    # PATH READS (steps composed into metadata["steps"])
    # =========================================================================
    # These return paths with their HAS_STEP steps eagerly loaded into
    # ``metadata["steps"]`` — the composed shape LpCoreService reads and returns.

    async def get_path_with_steps(self, path_uid: str) -> Result[LearningPath | None]:
        """Get a single path with its steps in ``metadata["steps"]``, or None."""
        ...

    async def list_user_paths_with_steps(
        self, user_uid: UserUID, limit: int | None = None
    ) -> Result[list[LearningPath]]:
        """List a user's authored/enrolled paths, steps in ``metadata["steps"]``."""
        ...

    async def list_all_paths_with_steps(
        self,
        limit: int | None = None,
        offset: int = 0,
    ) -> Result[list[LearningPath]]:
        """List all paths uid-ordered, paginated, steps in ``metadata["steps"]``."""
        ...

    # =========================================================================
    # KNOWLEDGE AGGREGATION
    # =========================================================================

    async def get_all_knowledge_uids(self, path_uid: str) -> Result[set[str]]:
        """
        Get all distinct KU UIDs this path teaches, across every step.

        Traverses the canonical PS→KU union
        (USES_KU|CONTAINS_KNOWLEDGE|TRAINS_KU) and dedupes KUs shared by
        several steps.

        Args:
            path_uid: LP UID

        Returns:
            Result[set[str]]: distinct KU UIDs (empty for an unknown/stepless path)
        """
        ...

    async def get_knowledge_scope_summary(self, path_uid: str) -> Result[LpKnowledgeScopeSummary]:
        """
        Measure the structural facts of a path's KU coverage (one row).

        Reports only what the graph knows — step count, distinct-KU count,
        breadth density, and prerequisite-chain depth. There is deliberately no
        primary/supporting split: PS→KU edges carry no importance weight today,
        so no such distinction is asserted (a KU importance scale is a deferred
        arc). The interpreted ``complexity_score`` is derived from these facts
        at the service layer (analyze_path_knowledge_scope), not here.

        Args:
            path_uid: LP UID

        Returns:
            Result[LpKnowledgeScopeSummary]:
                - total_steps: path steps (a multi-KU step counts once)
                - total_unique_kus: distinct KUs across all steps
                - kus_per_step: mean distinct KUs per step (breadth density)
                - max_prerequisite_depth: longest REQUIRES_KNOWLEDGE chain
        """
        ...

    # =========================================================================
    # SEARCH QUERIES
    # =========================================================================

    async def get_paths_aligned_with_goal(
        self, goal_uid: str, limit: int = 50
    ) -> Result[list[LearningPath]]:
        """Get learning paths aligned with a goal via ALIGNED_WITH_GOAL."""
        ...

    async def get_paths_by_knowledge(
        self, ku_uid: str, limit: int = 20
    ) -> Result[list[LearningPath]]:
        """Get learning paths that teach a knowledge unit (2-hop via PS)."""
        ...

    async def get_user_paths_prioritized(
        self, user_uid: UserUID, limit: int = 20
    ) -> Result[list[LearningPath]]:
        """Get learning paths prioritized by enrollment, goal alignment, and type."""
        ...

    # ``get_paths_containing_step`` is inherited from LpProgressBackendOperations.

    # =========================================================================
    # INTELLIGENCE QUERIES
    # =========================================================================

    async def validate_path_prerequisites(self, path_uid: str) -> Result[list[dict[str, Any]]]:
        """Run prerequisite validation query for a learning path."""
        ...

    async def identify_path_blockers(
        self, path_uid: str, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:
        """Run blocker identification query for a user on a learning path."""
        ...

    async def get_optimal_path_recommendations(
        self, user_uid: UserUID, goal_domain: str | None = None
    ) -> Result[list[dict[str, Any]]]:
        """Find optimal learning path recommendations for a user."""
        ...

    async def find_learning_sequence(
        self, start_uid: str, goal_uid: str
    ) -> Result[list[dict[str, Any]]]:
        """Find optimal learning path from start to goal using graph traversal."""
        ...

    async def get_next_adaptive_step(
        self, current_step_uid: str, user_uid: UserUID
    ) -> Result[list[dict[str, Any]]]:
        """Get next path step based on adaptive intelligence."""
        ...

    async def get_recommended_path_steps(
        self, user_uid: UserUID, max_difficulty: float = 0.5, limit: int = 5
    ) -> Result[list[dict[str, Any]]]:
        """Get recommended path steps for a user based on their progress."""
        ...


# =============================================================================
# EXERCISE OPERATIONS
# =============================================================================


class ExerciseBackendOperations(BackendOperations["Exercise"], Protocol):
    """Backend operations for Exercise — base CRUD plus its graph-specific reads/writes.

    The BACKEND-layer half of the Exercise pair. ``ExerciseOperations`` below is
    the route-facing half and is NOT interchangeable with it: the two share a
    root word but sit at different layers, and the route protocol declares only
    a few of the backend methods the service issues (see CLAUDE.md's "Trap" note
    in ## Protocol-Based Architecture).

    Deliberately absent: ``get_exercises_with_submission_counts``. It exists on
    ExerciseBackend but is consumed by ``TeacherReviewService.exercise_backend``
    and already declared in core/ports/report_protocols.py — advertising it here
    would widen this seam past what ExerciseService uses (ISP).

    Implementation: ExerciseBackend (backends/exercise_backends.py)
    Consumer: ExerciseService.__init__
    """

    # -- Reads ---------------------------------------------------------------

    async def get_required_knowledge(
        self, exercise_uid: str
    ) -> Result[list[RequiredKnowledgeResult]]:
        """The Kus an exercise declares as prerequisites."""
        ...

    async def get_required_knowledge_for_user(
        self, exercise_uid: str, user_uid: UserUID
    ) -> Result[list[RequiredKnowledgeResult] | None]:
        """The Kus an exercise requires, read through the exercise's audience
        (PUBLIC); None when the uid names no exercise."""
        ...

    async def get_enrolled_ps_exercises_with_status(
        self, user_uid: UserUID, limit: int | None = None
    ) -> Result[list[Neo4jProperties]]:
        """Exercises anchored to the PathSteps a user is enrolled in, with status."""
        ...

    async def get_ps_exercises_with_status(
        self, ps_uid: str, user_uid: UserUID
    ) -> Result[list[Neo4jProperties]]:
        """One PathStep's exercises with this user's status — the learning-loop fragment."""
        ...

    async def get_exercises_for_curriculum(
        self, curriculum_uid: str, user_uid: UserUID
    ) -> Result[list[CurriculumExerciseResult]]:
        """The exercises requiring one curriculum entity — a listing, drafts unlisted."""
        ...

    async def get_exercise_for_submission(
        self, submission_uid: str
    ) -> Result[Neo4jProperties | None]:
        """The exercise a UserEntry fulfils; None when the entry has no exercise."""
        ...

    async def get_exercises_for_path_steps(
        self, ps_uids: list[str]
    ) -> Result[list[Neo4jProperties]]:
        """Exercises anchored to any of the given PathSteps, in one round trip."""
        ...


@runtime_checkable
class ExerciseOperations(Protocol):
    """Reusable LLM instruction template operations.

    Exercise is a Curriculum subclass (EntityType.EXERCISE) — instruction
    templates for LLM-based feedback on student submissions.

    Route consumer: exercises_api.py
    Implementation: ExerciseService

    An exercise is authored only in the content vault, so the service writes
    none (ADR-091 S4).

    See: /docs/decisions/ADR-091-one-door-for-curriculum.md
    """

    async def get_exercise(self, uid: str) -> Result[Exercise]:
        """Get exercise by UID, unscoped. Returns Result[Exercise], or not-found error.

        Routes serving a user-supplied UID want get_exercise_for_user() instead.
        """
        ...

    async def get_exercise_for_user(self, uid: str, user_uid: UserUID) -> Result[Exercise]:
        """Get exercise by UID through the domain's declared audience (PUBLIC).

        A missing UID returns a not-found error.
        """
        ...

    async def get_required_knowledge(
        self, exercise_uid: str
    ) -> Result[list[RequiredKnowledgeResult]]:
        """Get curriculum KUs required by an exercise."""
        ...

    async def get_required_knowledge_for_user(
        self, exercise_uid: str, user_uid: UserUID
    ) -> Result[list[RequiredKnowledgeResult]]:
        """The Kus an exercise requires; not-found when the uid names no exercise."""
        ...

    async def get_exercises_for_curriculum(
        self, curriculum_uid: str, user_uid: UserUID
    ) -> Result[list[CurriculumExerciseResult]]:
        """The exercises requiring a curriculum KU — a listing, drafts unlisted."""
        ...

    async def get_actionable_exercises_for_user(
        self, context: RichUserContext, limit: int = 3
    ) -> Result[list[ContextualExercise]]:
        """The context's unsubmitted exercises with prerequisite readiness, most-ready first."""
        ...

    async def get_pending_revisions_for_user(
        self, context: RichUserContext, limit: int = 3
    ) -> Result[list[ContextualExercise]]:
        """The context's pending revised exercises with prerequisite readiness."""
        ...


class RevisedExerciseBackendOperations(BackendOperations["RevisedExercise"], Protocol):
    """Backend operations for RevisedExercise — base CRUD + revision-loop methods.

    Implementation: RevisedExerciseBackend (backends/exercise_backends.py)
    Consumer: RevisedExerciseService.__init__
    """

    async def list_for_student(
        self,
        student_uid: str,
        teacher_uid: str | None = None,
    ) -> Result[list[RevisedExercise]]: ...

    async def get_revision_standing(self, uid: str) -> Result[RevisionStanding | None]: ...

    async def get_revision_chain(
        self,
        exercise_uid: str,
        teacher_uid: str,
        student_uid: str | None = None,
    ) -> Result[list[RevisionChainResult]]: ...


class RevisedExerciseOperations(Protocol):
    """Revised exercise operations for the four-phase learning loop.

    RevisedExercise is a UserOwnedEntity (teacher-owned, student-targeted)
    that provides targeted revision instructions after EntryReport.

    Reads only: a revision is sent from the review page
    (``TeacherReviewService.request_revision``) and is never edited or
    deleted afterwards (ADR-091 N2). Every consumer holds this protocol, never
    the concrete service, so the writers its ``BaseService`` base carries are
    out of reach. A revision is opened by uid through ``get_visible_to_user``
    (its owner, or the student it is addressed to — ADR-085 §2), inherited
    from BaseService; domain-specific: list_for_student, get_revision_chain, and the standing
    the revision page and the report page's revision box read.

    Route consumer: revised_exercises_api.py
    Implementation: RevisedExerciseService
    """

    async def get_visible_to_user(self, uid: str, user_uid: UserUID) -> Result[RevisedExercise]:
        """The revision, when ``user_uid`` owns it or it is addressed to them; NotFound otherwise.

        Absent and not-yours are the same NotFound.
        """
        ...

    async def get_revision_standing(self, uid: str) -> Result[RevisionStanding | None]:
        """What the revision page shows beside the revision: its state under the one rule,
        the entry that state rests on, the exercise's title, its successor and whether the
        exchange opens for each reader. Not scoped: read only after ``get_visible_to_user``
        admitted the reader. ``None`` when no revision has the uid."""
        ...

    async def list_for_student(
        self, student_uid: str, teacher_uid: str | None = None
    ) -> Result[list[RevisedExercise]]:
        """List revised exercises targeting a student.

        Args:
            student_uid: The student whose revisions to list.
            teacher_uid: If provided, scope to revisions owned by this teacher.
        """
        ...

    async def get_revision_chain(
        self, exercise_uid: str, teacher_uid: str, student_uid: str | None = None
    ) -> Result[list[RevisionChainResult]]:
        """List an exercise's revisions for the teacher's own classrooms.

        Scoped to students in active groups the teacher owns — the same
        audience the revision write uses. An out-of-classroom read is an
        empty chain, indistinguishable from a nonexistent exercise.

        Args:
            exercise_uid: The original exercise whose revisions to list.
            teacher_uid: The requesting teacher; scopes the read.
            student_uid: Optional in-classroom filter to one student's chain.
        """
        ...


# =============================================================================
# PREREQUISITE-EDGE SUGGESTIONS (Discovery Analytics PR 4)
# =============================================================================


class PrereqSuggestionBackendOperations(Protocol):
    """
    Backend contract for the prerequisite-edge suggestion read side.

    Read-only: candidate generation computes pairwise cosine in Python over
    stored Ku embeddings — this feature writes nothing (the admin copies the
    ready Edge YAML file into the content vault).

    Backend: adapters/persistence/neo4j/prereq_candidate_backend.py
    """

    async def get_kus_with_embeddings(self) -> Result[list[KuEmbeddingRow]]:
        """All Kus that have a stored entity embedding (uid, title, summary, vector)."""
        ...

    async def get_ku_ku_edges(self) -> Result[list[KuEdgeRow]]:
        """All directed Ku→Ku relationships of any type (for pair exclusion)."""
        ...


# =============================================================================
# MOC OPERATIONS - REMOVED JANUARY 2026
# =============================================================================
#
# MocOperations protocol removed January 2026 - MOC is now KU-based.
#
# A KU "is" a MOC when it has outgoing ORGANIZES relationships to other KUs.
# This is an emergent identity pattern, not a separate entity type.
#
# For organization operations, use:
# - PsGraphService (sub-service of PsService) for graph navigation
# - PsOperations protocol for type-safe access
#
# See: /docs/domains/moc.md for full architecture documentation
