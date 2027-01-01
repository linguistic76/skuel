"""Curriculum core backends: Ku, PathStep, LearningPath.

The Exercise/RevisedExercise/EntryReport trio lives in ``exercise_backends.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j._adaptive_mixin import _AdaptiveMixin
from adapters.persistence.neo4j._knowledge_context_mixin import (
    _cited_resource,
    _KnowledgeContextMixin,
)
from adapters.persistence.neo4j._learning_state_mixin import (
    LOCK_LEARNER,
    _LearningStateMixin,
    to_mastered_write_rows,
)
from adapters.persistence.neo4j._lp_intelligence_mixin import _LpIntelligenceMixin
from adapters.persistence.neo4j._lp_progress_mixin import _LpProgressMixin
from adapters.persistence.neo4j._lp_step_mixin import _LpStepMixin
from adapters.persistence.neo4j._organizes_mixin import _OrganizesMixin
from adapters.persistence.neo4j._semantic_mixin import _SemanticMixin
from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from adapters.persistence.neo4j.query.cypher import (
    CURRICULUM_COMPOSITION_EDGES,
    build_knowledge_read_clause,
    build_publication_clause,
)
from adapters.persistence.neo4j.universal_backend import UniversalNeo4jBackend
from core.constants import KnowledgeHealth
from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.ku.ku import Ku
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.relationship_names import RelationshipName
from core.models.type_hints import Neo4jProperties, UserUID
from core.ports.query_types import (
    CitedResource,
    KnowledgeHealthRaw,
    KnowledgeKuLessStep,
    KnowledgeOrphanKu,
    KuStudyStartRow,
    MasteredWriteRow,
    PsEngagementCountsRow,
    PsKnowledgeSummaryResult,
)
from core.services.embeddings.retrievability import (
    EMBEDDING_SCAN_LABELS,
    LABEL_EXTRA_FILTERS,
    EmbeddingCoverage,
    LabelCoverage,
    label_backfill,
)
from core.utils.error_boundary import safe_backend_operation
from core.utils.logging import get_logger
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import local_day_bounds
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from datetime import date

    from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
    from core.models.forms.form_template import FormTemplate  # noqa: F401
    from core.models.group.group import Group  # noqa: F401
    from core.models.interaction.interaction import Interaction  # noqa: F401
    from core.models.resource.resource import Resource  # noqa: F401
    from core.ports import KuOperations, LpOperations, PsOperations


def _nous_subtopic_pairs_query(label: NeoLabel) -> tuple[str, dict[str, str]]:
    """Distinct co-occurring (nous, nous_subtopic) pairs on a single node label.

    Pairing is CO-OCCURRENCE: a (topic, sub-topic) pair exists once ≥1 entity
    carries both, so the dropdown follows wherever the content actually connects
    them — every offered pair has at least one matching entity. The two
    frontmatter lists are fully independent (any lengths, any combination);
    there is deliberately NO alignment/equal-length authoring contract (Mike's
    ruling, 2026-07-16: the design goes where whatever there is to share leads —
    no false restrictions).

    Each caller stays scoped to its OWN label; the cross-domain merge is a
    service-layer concern (`SearchRouter.nous_subtopic_map`), never a
    multi-label MATCH here.

    Args:
        label: The node label to scan. Typed ``NeoLabel`` rather than ``str``
            because SKUEL030 cannot see through the interpolation — the enum is
            what keeps an unknown label (which Neo4j answers with zero rows
            instead of an error) from reaching the graph.
    """
    published, published_params = build_publication_clause("n")
    return (
        f"""
        MATCH (n:{label.value})
        WHERE n.nous IS NOT NULL AND n.nous_subtopic IS NOT NULL AND {published}
        UNWIND n.nous AS nous
        UNWIND n.nous_subtopic AS subtopic
        RETURN DISTINCT nous, subtopic
        ORDER BY nous, subtopic
        """,
        published_params,
    )


# The far end of the Ku page's learner writes (``mark_in_progress``, ``mark_mastered``):
# a Ku a learner can read. The write's own MATCH admits it, so a uid naming a draft,
# another kind of node, another user's entity or nothing at all matches no row and
# writes nothing — one answer for all of them, which the service reports as the Ku
# not being found.
_PUBLISHED_KU, _PUBLISHED_KU_PARAMS = build_publication_clause("ku")
_MATCH_PUBLISHED_KU = (
    f"MATCH (ku:{NeoLabel.ENTITY}:{NeoLabel.KU} {{uid: $ku_uid}}) WHERE {_PUBLISHED_KU}"
)


class KuBackend(UniversalNeo4jBackend[Ku]):
    """Domain backend for atomic Knowledge Unit entities.

    Lightweight reference nodes with reverse-traversal methods:
    - get_path_steps_using(ku_uid) — PathSteps that USES_KU this Ku
    """

    async def get_path_steps_using(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get all PathSteps that use this atomic Ku via USES_KU."""
        query = """
        MATCH (ps:Entity)-[:USES_KU]->(ku:Entity {uid: $ku_uid})
        RETURN ps.uid AS uid, ps.title AS title,
               ps.description AS description
        ORDER BY ps.title
        """
        result = await self.execute_query(query, {"ku_uid": ku_uid})
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value or [])

    @safe_backend_operation("get_cited_resources")
    async def get_cited_resources(self, ku_uid: str) -> Result[list[CitedResource]]:
        """Get the curated Resources this Ku cites via CITES_RESOURCE, by title.

        Focused traversal on the Ku backend (the entity-agnostic
        ``_KnowledgeContextMixin.get_cited_resources`` is PS-oriented and not
        mixed into this lightweight backend). One ``CitedResource`` per
        citation — the shared chip's one input; one Resource the mapper
        refuses fails the list.
        """
        query = """
        MATCH (source:Entity {uid: $ku_uid})-[cite:CITES_RESOURCE]->(r:Resource)
        RETURN r {.*} AS resource, cite.locator AS locator
        ORDER BY r.title
        """
        result = await self.execute_query(query, {"ku_uid": ku_uid})
        if result.is_error:
            return Result.fail(result)
        return Result.ok([_cited_resource(row) for row in (result.value or [])])

    async def get_usage_summary(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Count path steps using (USES_KU), training (TRAINS_KU), and organized children."""
        query = """
        MATCH (ku:Entity:Ku {uid: $ku_uid})
        OPTIONAL MATCH (uses:Entity)-[:USES_KU]->(ku)
        OPTIONAL MATCH (trains:Entity)-[:TRAINS_KU]->(ku)
        OPTIONAL MATCH (ku)-[:ORGANIZES]->(child:Entity)
        RETURN count(DISTINCT uses) as path_steps_using,
               count(DISTINCT trains) as path_steps_training,
               count(DISTINCT child) as organized_children
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    async def get_organization_depth(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get depth of the ORGANIZES tree below this Ku."""
        query = """
        MATCH path = (ku:Entity:Ku {uid: $ku_uid})-[:ORGANIZES*]->(descendant:Entity)
        RETURN max(length(path)) as max_depth
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    @safe_backend_operation("search_by_alias")
    async def search_by_alias(self, alias: str) -> Result[list[Ku]]:
        """The published Kus holding an alias that contains ``alias``, case ignored, by title."""
        # Discovery: a SEARCH over the whole Ku corpus — the same class as the
        # five text/graph/array strategies #1006 gated via
        # build_search_visibility_clause. NULL-tolerant.
        published, published_params = build_publication_clause("ku")
        query = f"""
        MATCH (ku:Entity:Ku)
        WHERE any(a IN ku.aliases WHERE toLower(a) CONTAINS toLower($alias))
          AND {published}
        RETURN ku
        ORDER BY ku.title ASC
        """
        result = await self.execute_query(query, {"alias": alias, **published_params})
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(dict(row["ku"]), self.entity_class) for row in (result.value or [])]
        )

    async def get_published_titles(self, uids: list[str]) -> Result[list[Neo4jProperties]]:
        """The ``uid`` / ``title`` rows of the published Kus among ``uids``, in one read.

        A recommendation names these titles to a learner, so the read is DISCOVERY
        under the same rule as ``search_by_alias``: ``build_publication_clause``
        withholds a Ku marked draft, NULL-tolerantly. A uid naming no Ku has no row.
        """
        published, published_params = build_publication_clause("ku")
        query = f"""
        UNWIND $uids AS uid
        MATCH (ku:Entity:Ku {{uid: uid}})
        WHERE {published}
        RETURN ku.uid AS uid, ku.title AS title
        """
        return await self.execute_query(query, {"uids": uids, **published_params})

    @safe_backend_operation("list_library")
    async def list_library(self, limit: int) -> Result[tuple[list[Ku], int]]:
        """The Ku library: the first ``limit`` Kus, oldest first, and how many there are.

        The learner-facing catalogue, so a draft is neither listed nor counted —
        ``build_knowledge_read_clause`` withholds it, NULL-tolerantly, for every
        viewer, as the library page's own catalogue search does.
        """
        knowledge, knowledge_params = build_knowledge_read_clause("ku")
        query = f"""
        MATCH (ku:{NeoLabel.KU.value})
        WHERE {knowledge}
        WITH ku ORDER BY datetime(ku.created_at) ASC, ku.uid ASC
        WITH collect(ku) AS library
        RETURN library[0..$limit] AS page, size(library) AS total
        """
        result = await self.execute_query(query, {"limit": limit, **knowledge_params})
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        if not rows:
            return Result.ok(([], 0))
        row = rows[0]
        return Result.ok(
            ([from_neo4j_node(dict(node), Ku) for node in row["page"]], int(row["total"]))
        )

    async def nous_subtopic_pairs(self) -> Result[list[Neo4jProperties]]:
        """Distinct co-occurring (nous, nous_subtopic) pairs on this Ku's own label.

        The Ku contribution to the dependent nous→sub-topic /search dropdown.
        Scoped to `:Ku` only — cross-domain aggregation (folding in the PathStep
        contribution) belongs in the service layer, NOT the persistence layer
        (`SearchRouter.nous_subtopic_map` merges this with `PsBackend`'s pairs).
        Graph-derived so it can't drift from the vault vocabulary (content
        boundary — the taxonomy lives in the vault, never in the repo).

        See ``_nous_subtopic_pairs_query`` for the co-occurrence semantics.
        Returns rows with ``nous`` + ``subtopic`` keys.
        """
        return await self.execute_query(*_nous_subtopic_pairs_query(NeoLabel.KU))

    # ========================================================================
    # SUBSTANCE METRICS
    # ========================================================================

    async def batch_increment_substance(
        self,
        knowledge_uids: list[str],
        metric: str,
        timestamp_field: str,
        timestamp_str: str,
    ) -> Result[int]:
        """Atomically increment a substance metric for multiple knowledge entities.

        Grain-agnostic by ruling (2026-08-21): each uid may name a Ku or a
        PathStep — the increment lands on whichever it names. A uid naming any
        other node is a no-op: the counter belongs to shared curriculum, and an
        event carrying a request-supplied uid must not write onto a user's
        Task or exercise. Composing PathSteps (``CURRICULUM_COMPOSITION_EDGES`` into a
        named Ku) are credited once each per named entity, regardless of how
        many of those edge types connect the pair. Returns the number of
        PathStep credits written; uids that match no Ku or PathStep contribute
        nothing.
        """
        query = f"""
        UNWIND $knowledge_uids AS knowledge_uid
        MATCH (k:Entity {{uid: knowledge_uid}})
        WHERE k:Ku OR k:PathStep
        SET k.{metric} = COALESCE(k.{metric}, 0) + 1,
            k.{timestamp_field} = datetime($timestamp),
            k._substance_cache_timestamp = NULL
        WITH k
        OPTIONAL MATCH (ps:PathStep)-[:{CURRICULUM_COMPOSITION_EDGES}]->(k)
        WITH k, collect(DISTINCT ps) AS steps
        FOREACH (p IN steps |
            SET p.{metric} = COALESCE(p.{metric}, 0) + 1,
                p.{timestamp_field} = datetime($timestamp),
                p._substance_cache_timestamp = NULL)
        RETURN sum(size(steps)) as updated_count
        """
        result = await self.execute_query(
            query, {"knowledge_uids": knowledge_uids, "timestamp": timestamp_str}
        )
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        return Result.ok(records[0]["updated_count"] if records else 0)

    async def increment_substance(
        self,
        knowledge_uid: str,
        metric: str,
        timestamp_field: str,
        timestamp_str: str,
    ) -> Result[int]:
        """Atomically increment a substance metric for one knowledge entity.

        Grain-agnostic by ruling (2026-08-21): the uid may name a Ku or a
        PathStep — the increment lands on whichever it names, and any
        PathSteps composing a named Ku are each credited once. A uid naming
        any other node is a no-op, as in ``batch_increment_substance``. The
        ``collect``/``FOREACH`` shape guarantees the RETURN emits whenever the
        primary write landed — the former ``WHERE ps IS NOT NULL`` row-filter
        dropped the row for orphan-Ku and PathStep-targeted writes, reporting
        ``ok(0)`` for an increment that had already been written. ``ok(0)``
        now means exactly one thing: the uid matched no Ku or PathStep (true
        no-op).
        """
        query = f"""
        MATCH (k:Entity {{uid: $knowledge_uid}})
        WHERE k:Ku OR k:PathStep
        SET k.{metric} = COALESCE(k.{metric}, 0) + 1,
            k.{timestamp_field} = datetime($timestamp),
            k._substance_cache_timestamp = NULL
        WITH k
        OPTIONAL MATCH (ps:PathStep)-[:{CURRICULUM_COMPOSITION_EDGES}]->(k)
        WITH k, collect(DISTINCT ps) AS steps
        FOREACH (p IN steps |
            SET p.{metric} = COALESCE(p.{metric}, 0) + 1,
                p.{timestamp_field} = datetime($timestamp),
                p._substance_cache_timestamp = NULL)
        RETURN k.{metric} as new_count
        """
        result = await self.execute_query(
            query, {"knowledge_uid": knowledge_uid, "timestamp": timestamp_str}
        )
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        return Result.ok(records[0]["new_count"] if records else 0)

    # ========================================================================
    # KU RELATIONSHIP QUERIES (migrated from ku_relationships.py helpers)
    # ========================================================================

    async def get_related_knowledge_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get related knowledge units (RELATED_TO relationship)."""
        query = """
        MATCH (ku:Entity {uid: $ku_uid})-[:RELATED_TO]-(related:Entity)
        RETURN related.uid as uid
        LIMIT 50
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    async def get_broader_concept_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get broader concepts (HAS_BROADER relationship)."""
        query = """
        MATCH (ku:Entity {uid: $ku_uid})-[:HAS_BROADER]->(broader:Entity)
        RETURN broader.uid as uid
        LIMIT 20
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    async def get_narrower_concept_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get narrower concepts (HAS_NARROWER relationship)."""
        query = """
        MATCH (ku:Entity {uid: $ku_uid})-[:HAS_NARROWER]->(narrower:Entity)
        RETURN narrower.uid as uid
        LIMIT 50
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    async def get_learning_path_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get learning paths containing this KU.

        Both arms of the old ``CONTAINS_KNOWLEDGE|INCLUDES_KNOWLEDGE`` alternation
        were wrong at this endpoint. ``INCLUDES_KNOWLEDGE`` is not a
        ``RelationshipName`` member at all, and ``CONTAINS_KNOWLEDGE`` is a
        PathStep→Ku edge, not a LearningPath→Ku one — so the query named a
        relationship pair the graph cannot hold (findings §8). A path reaches a Ku
        through its PathSteps, or directly via its ``required_knowledge``
        prerequisites.
        """
        # Discovery: a KU in hand surfaces the PATHS that reach it — curriculum
        # the caller never referenced. Gated by construction even though this
        # method currently has no caller: an ungated discovery query is a trap
        # for whoever wires it up. NULL-tolerant (#1006).
        # Discovery: a KU in hand surfaces the PATHS that reach it — curriculum
        # the caller never referenced. Gated by construction even though this
        # method currently has no caller: an ungated discovery query is a trap
        # for whoever wires it up. NULL-tolerant (#1006).
        #
        # The two arms are gated DIFFERENTLY, and deliberately (Codex P2, #1008).
        # The HAS_STEP arm's claim is carried by the bridging step, so that step
        # must be published too — the third of three KU→path surfaces, and the
        # one that hid the pattern because its step was an anonymous `(:Entity)`.
        # The REQUIRES_KNOWLEDGE arm has no bridge: the path states the
        # prerequisite itself, so only `lp` gates there.
        published_lp, lp_params = build_publication_clause("lp")
        published_step, step_params = build_publication_clause("step")
        query = f"""
        MATCH (ku:Entity {{uid: $ku_uid}})
        MATCH (lp:LearningPath)
        WHERE ((lp)-[:REQUIRES_KNOWLEDGE]->(ku)
           OR EXISTS {{
                 MATCH (lp)-[:HAS_STEP]->(step:Entity)
                       -[:{CURRICULUM_COMPOSITION_EDGES}]->(ku)
                 WHERE {published_step}
               }})
          AND {published_lp}
        RETURN lp.uid as uid
        LIMIT 50
        """
        return await self.execute_query(query, {"ku_uid": ku_uid, **lp_params, **step_params})

    async def get_applying_task_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get tasks applying this knowledge."""
        query = """
        MATCH (task:Task)-[:APPLIES_KNOWLEDGE]->(ku:Entity {uid: $ku_uid})
        RETURN task.uid as uid
        LIMIT 100
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    async def get_practicing_event_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get events applying (practicing) this knowledge via APPLIES_KNOWLEDGE."""
        query = """
        MATCH (event:Event)-[:APPLIES_KNOWLEDGE]->(ku:Entity {uid: $ku_uid})
        RETURN event.uid as uid
        LIMIT 100
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    async def get_reinforcing_habit_uids(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Get habits reinforcing this knowledge."""
        query = """
        MATCH (habit:Habit)-[:APPLIES_KNOWLEDGE|REINFORCES_KNOWLEDGE]->(ku:Entity {uid: $ku_uid})
        RETURN habit.uid as uid
        LIMIT 100
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    # ========================================================================
    # PREREQUISITE & DEPENDENCY QUERIES (migrated from ContextRetriever)
    # ========================================================================

    async def get_unmastered_prerequisites(
        self, ku_uid: str, user_uid: UserUID
    ) -> Result[list[Neo4jProperties]]:
        """Get unmastered prerequisites for a knowledge unit (depth 1..3).

        Traverses REQUIRES_KNOWLEDGE chains up to 3 hops, filtering out
        prerequisites the user has already MASTERED.

        Returns:
            Single record with 'prerequisites' key containing list of
            {uid, title} dicts.
        """
        query = """
        MATCH (ku:Entity {uid: $ku_uid})
        OPTIONAL MATCH (ku)-[:REQUIRES_KNOWLEDGE*1..3]->(prereq:Entity)
        WHERE NOT EXISTS {
            MATCH (u:User {uid: $user_uid})-[:MASTERED]->(prereq)
        }
        RETURN collect(DISTINCT {uid: prereq.uid, title: prereq.title}) AS prerequisites
        """
        return await self.execute_query(query, {"ku_uid": ku_uid, "user_uid": user_uid})

    async def count_dependents(self, ku_uid: str) -> Result[list[Neo4jProperties]]:
        """Count entities that depend on this knowledge unit via REQUIRES_KNOWLEDGE.

        Returns:
            Single record with 'unlocks_count' key.
        """
        query = """
        MATCH (ku:Entity {uid: $ku_uid})<-[:REQUIRES_KNOWLEDGE]-(dependent:Entity)
        RETURN count(DISTINCT dependent) AS unlocks_count
        """
        return await self.execute_query(query, {"ku_uid": ku_uid})

    # ========================================================================
    # LEARNING STATE (Ku-native — two-tier: Studying + Understood)
    # ========================================================================

    async def mark_in_progress(
        self, user_uid: UserUID, ku_uid: str, cap: int
    ) -> Result[list[KuStudyStartRow]]:
        """Start studying a published Ku under the learner's studying cap; one statement.

        Decided BY the write (ADR-087): locks the learner's ``User`` node first
        (``LOCK_LEARNER``) so concurrent starts serialize. Refuses already-mastered
        Kus (mastery is terminal) and new Kus once the learner holds ``cap`` active
        studying Kus (excluding any mastered Ku). A Ku the learner already holds
        (IN_PROGRESS or MARKED_AS_READ) occupies no new slot and succeeds
        idempotently. Writes ``r.progress = 0.0`` on create so ``UserContext`` reads
        match every other Ku IN_PROGRESS writer. One row for a published Ku; no row
        for any other uid.
        """
        query = f"""
        MATCH (u:User {{uid: $user_uid}})
        {LOCK_LEARNER}
        {_MATCH_PUBLISHED_KU}
        OPTIONAL MATCH (u)-[:IN_PROGRESS|MARKED_AS_READ]->(other:Entity:Ku)
        WHERE NOT EXISTS {{ (u)-[:MASTERED]->(other) }}
        WITH u, ku, count(DISTINCT other) AS studying_count
        WITH u, ku,
             EXISTS {{ (u)-[:MASTERED]->(ku) }} AS mastered,
             EXISTS {{ (u)-[:IN_PROGRESS|MARKED_AS_READ]->(ku) }} AS held,
             EXISTS {{ (u)-[:IN_PROGRESS]->(ku) }} AS had_in_progress,
             studying_count
        WITH u, ku, mastered, held, had_in_progress,
             NOT mastered AND NOT held AND studying_count >= $cap AS capped
        FOREACH (_ IN CASE WHEN mastered OR capped THEN [] ELSE [1] END |
            MERGE (u)-[r:IN_PROGRESS]->(ku)
            ON CREATE SET
                r.started_at = datetime(),
                r.last_activity_at = datetime(),
                r.progress = 0.0
            ON MATCH SET
                r.last_activity_at = datetime()
        )
        RETURN mastered, held, capped,
               NOT (mastered OR capped) AND NOT had_in_progress AS started
        """
        result = await self.execute_query(
            query, {"user_uid": user_uid, "ku_uid": ku_uid, "cap": cap, **_PUBLISHED_KU_PARAMS}
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [
                {
                    "mastered": bool(row["mastered"]),
                    "held": bool(row["held"]),
                    "started": bool(row["started"]),
                    "capped": bool(row["capped"]),
                }
                for row in (result.value or [])
            ]
        )

    async def mark_mastered(
        self,
        user_uid: UserUID,
        ku_uid: str,
        mastery_score: float = 0.7,
        method: str = "self_report",
    ) -> Result[list[MasteredWriteRow]]:
        """MERGE MASTERED onto a published Ku and retire any IN_PROGRESS edge; no row for any other uid.

        Reports ``was_mastered`` (the edge existed before this write) so the
        service publishes on the transition only — decided by the ``MERGE``
        itself, under its lock (``_LearningStateMixin.mark_mastered`` explains).
        """
        query = f"""
        MATCH (u:User {{uid: $user_uid}})
        {LOCK_LEARNER}
        {_MATCH_PUBLISHED_KU}
        MERGE (u)-[r:MASTERED]->(ku)
        ON CREATE SET
            r.mastered_at = datetime(),
            r.mastery_score = $mastery_score,
            r.confidence = $mastery_score,
            r.method = $method,
            r.transition = true
        ON MATCH SET
            r.mastery_score = CASE
                WHEN $mastery_score > r.mastery_score THEN $mastery_score
                ELSE r.mastery_score
            END,
            r.confidence = CASE
                WHEN $mastery_score > coalesce(r.confidence, 0) THEN $mastery_score
                ELSE r.confidence
            END,
            r.method = $method,
            r.transition = false
        WITH u, ku, r, NOT r.transition AS was_mastered
        REMOVE r.transition
        WITH u, ku, r, was_mastered
        OPTIONAL MATCH (u)-[ip:IN_PROGRESS]->(ku)
        DELETE ip
        RETURN r.mastery_score AS mastery_score, was_mastered
        """
        result = await self.execute_query(
            query,
            {
                "user_uid": user_uid,
                "ku_uid": ku_uid,
                "mastery_score": mastery_score,
                "method": method,
                **_PUBLISHED_KU_PARAMS,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(to_mastered_write_rows(result.value or []))

    async def get_ku_learning_state(
        self, user_uid: UserUID, ku_uid: str
    ) -> Result[list[Neo4jProperties]]:
        """Get user's learning state for a Ku (IN_PROGRESS, MASTERED, MARKED_AS_READ)."""
        query = """
        MATCH (ku:Entity:Ku {uid: $ku_uid})
        OPTIONAL MATCH (u:User {uid: $user_uid})-[p:IN_PROGRESS]->(ku)
        OPTIONAL MATCH (u2:User {uid: $user_uid})-[m:MASTERED]->(ku)
        OPTIONAL MATCH (u3:User {uid: $user_uid})-[mr:MARKED_AS_READ]->(ku)
        RETURN
            p IS NOT NULL AS is_studying,
            m IS NOT NULL AS is_understood,
            mr IS NOT NULL AS is_marked_as_read
        """
        return await self.execute_query(query, {"user_uid": user_uid, "ku_uid": ku_uid})

    async def count_studying_kus(self, user_uid: UserUID) -> Result[list[Neo4jProperties]]:
        """Count distinct Kus the user is actively studying (IN_PROGRESS or MARKED_AS_READ, excluding MASTERED)."""
        query = """
        MATCH (u:User {uid: $user_uid})-[:IN_PROGRESS|MARKED_AS_READ]->(ku:Entity:Ku)
        WHERE NOT EXISTS { (u)-[:MASTERED]->(ku) }
        RETURN count(DISTINCT ku) AS cnt
        """
        return await self.execute_query(query, {"user_uid": user_uid})

    async def get_user_learning_states(self, user_uid: UserUID) -> Result[list[Neo4jProperties]]:
        """Get all Kus with their learning state for a user."""
        query = """
        MATCH (ku:Entity:Ku)
        WHERE EXISTS { (u:User {uid: $user_uid})-[:IN_PROGRESS|MASTERED|MARKED_AS_READ]->(ku) }
        OPTIONAL MATCH (u:User {uid: $user_uid})-[p:IN_PROGRESS]->(ku)
        OPTIONAL MATCH (u2:User {uid: $user_uid})-[m:MASTERED]->(ku)
        OPTIONAL MATCH (u3:User {uid: $user_uid})-[mr:MARKED_AS_READ]->(ku)
        RETURN ku.uid AS uid, ku.title AS title,
               (m IS NULL AND (p IS NOT NULL OR mr IS NOT NULL)) AS is_studying,
               m IS NOT NULL AS is_understood
        ORDER BY ku.title ASC
        """
        return await self.execute_query(query, {"user_uid": user_uid})


_ENGAGEMENT_EDGES = "|".join(
    (
        RelationshipName.IN_PROGRESS,
        RelationshipName.MASTERED,
        RelationshipName.MARKED_AS_READ,
    )
)
"""THE definition of "curriculum this learner has taken up".

Curriculum is OWNERLESS — KU/PS/LP are SHARED, so no curriculum node carries a
``user_uid`` and no property predicate can express "this learner's knowledge".
The learner's set is the one they wrote themselves, as EDGES.

Same three edges ``KuBackend.get_user_learning_states`` already calls a learning
state, so the vocabulary keeps one definition. VIEWED and BOOKMARKED are
deliberately OUT: a glance and a save-for-later are not uptake, and counting
them would inflate the denominator of every substance average with material the
learner never worked.
"""

_ENGAGED_AT = (
    "reduce(latest = null,"
    " v IN [k IN keys(r) WHERE valueType(r[k]) STARTS WITH 'ZONED DATETIME' | r[k]]"
    " | CASE WHEN latest IS NULL OR v > latest THEN v ELSE latest END)"
)
"""When the learner last touched the step: the newest timestamp ON the edge.

Derived from the edge's properties rather than named, because the field name is
NOT one vocabulary. Five writers stamp these three edge types, and between them
they use SEVEN different names:

    started_at, last_activity_at   _LearningStateMixin / KuBackend (IN_PROGRESS)
    mastered_at                    _LearningStateMixin / KuBackend (MASTERED —
                                   a Ku's by report approval, a PathStep's
                                   derived by PsMasteryService)
    marked_at                      _LearningStateMixin (MARKED_AS_READ)
    achieved_at, last_practiced    UserProgressBackend
    last_accessed                  UserProgressBackend / UserBackend

A hand-written ``coalesce`` of the names one happens to know is the enumeration
defect this codebase keeps re-learning: a writer whose stamp the list omits
evaluates to NULL and drops out of every windowed report — silently, because an
under-return looks identical to "the learner did nothing".

Keying on the TYPE instead has no list to drift: a new writer stamping a new
name is picked up without touching this. Every datetime on these edges is an
engagement time, so widening to all of them costs nothing in precision.
``STARTS WITH`` rather than ``CONTAINS`` so a hypothetical ``LIST<ZONED
DATETIME>`` cannot reach the comparison. Newest wins, not first-non-null —
``coalesce`` returns by priority order, which is not the same question.
"""


def _dependent_steps_match() -> tuple[str, dict[str, str]]:
    """The published path steps that require ``$uid``, by either prerequisite edge.

    Bound to ``step``. A step holding both edges matches twice, so a caller reads it
    ``DISTINCT``. The label is the scope, not a convenience: a Goal, a Task or an
    Exercise may require a step too, and none of those is a step that builds on it.
    A self-edge is left out, as the content-vault edge writer does not reject cycles.
    The source is exempt from the gate: the caller named it.
    """
    published, published_params = build_publication_clause("step")
    return (
        f"""
        MATCH (source:Entity {{uid: $uid}})<-[:REQUIRES_STEP|REQUIRES_KNOWLEDGE]-(step:PathStep)
        WHERE step <> source AND {published}
        """,
        published_params,
    )


class PsBackend(
    _OrganizesMixin,
    _LearningStateMixin,
    _SemanticMixin,
    _KnowledgeContextMixin,
    _AdaptiveMixin,
    UniversalNeo4jBackend[PathStep],
):
    """Domain backend for PathStep entities.

    Extends UniversalNeo4jBackend[PathStep] with:
    - Knowledge relationship reads (CONTAINS_KNOWLEDGE / USES_KU edges)
    - KU completion progress tracking
    - ``_OrganizesMixin`` — ORGANIZES relationship reads
    - ``_LearningStateMixin`` — user progress tracking: VIEWED, IN_PROGRESS,
      MASTERED, BOOKMARKED, MARKED_AS_READ
    - ``_SemanticMixin`` — semantic relationships + graph analysis
    - ``_KnowledgeContextMixin`` — context, discovery, readiness
    - ``_AdaptiveMixin`` — practice + adaptive mastery tracking
    """

    # ========================================================================
    # LEARNER ENGAGEMENT (analytics reads — see _ENGAGEMENT_EDGES)
    # ========================================================================

    @safe_backend_operation("find_engaged_path_steps_by_date_range")
    async def find_engaged_path_steps_by_date_range(
        self,
        user_uid: UserUID,
        start_date: date,
        end_date: date,
        limit: int | None = None,
    ) -> Result[list[PathStep]]:
        """PathSteps this learner engaged with inside a date window.

        The window is keyed on the LEARNER's engagement timestamp, not the
        node's ``updated_at``: an author editing shared curriculum is not
        something the learner did, and this feeds a personal weekly summary
        alongside six per-user activity metrics. The window's days are the
        current zone's: an engagement counts on the day it happened there.

        Collapsing the edges with ``max()`` is load-bearing — a step held by
        both IN_PROGRESS and MASTERED is ONE step, and without the aggregation
        it would be counted twice, inflating every total and skewing the
        substance average toward whatever the learner engaged with hardest.

        Publication gate: composed with the gate OFF, deliberately. Registered
        USER_STATE in ``scripts/publication_gate_registry.py`` — withholding a
        step the learner has already worked would rewrite their history rather
        than hide unfinished curriculum.

        Args:
            limit: Optional cap. Defaults to NONE — unbounded — because the sole
                caller aggregates the whole result (counts, bands, averages,
                domain split), and a truncated read there is not a shorter list
                but a WRONG total. The set is already bounded by what one
                learner engaged with in one window; a page size would have to be
                a deliberate choice by a caller that paginates, not a default
                that silently caps arithmetic.

        Returns:
            Result[list[PathStep]]: newest engagement first (may be empty).
        """
        knowledge_clause, params = build_knowledge_read_clause("ps", apply_publication_gate=False)
        limit_clause = "LIMIT $limit" if limit is not None else ""
        start_bound, end_bound = local_day_bounds(start_date, current_zone(), last_day=end_date)
        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[r:{_ENGAGEMENT_EDGES}]->(ps:Entity:{NeoLabel.PATH_STEP})
        WHERE {knowledge_clause}
        WITH ps, max({_ENGAGED_AT}) AS engaged_at
        WHERE engaged_at IS NOT NULL
          AND engaged_at >= datetime($start_bound)
          AND engaged_at < datetime($end_bound)
        RETURN ps
        ORDER BY engaged_at DESC
        {limit_clause}
        """
        params.update(
            {
                "user_uid": user_uid,
                "start_bound": start_bound.isoformat(),
                "end_bound": end_bound.isoformat(),
            }
        )
        if limit is not None:
            params["limit"] = limit
        return self._records_to_steps(await self.execute_query(query, params))

    async def count_engaged_knowledge(self, user_uid: UserUID) -> Result[PsEngagementCountsRow]:
        """How much knowledge this learner has taken up, and how much mastered.

        Covers BOTH knowledge types — Ku and PathStep — where its windowed
        sibling covers path steps only. The asymmetry is deliberate, and each
        side is driven by what the caller does with the rows:

        * This one COUNTS, so ``EntityType.is_knowledge()`` (Ku + PathStep) is
          the right scope, and it is the only scope that sees the learning
          loop's main mastery path. ``ReportMasteryService.propagate_mastery``
          feeds uids from ``get_linked_ku_and_student``, which filters
          ``{entity_type: 'ku'}``, into a ``mark_mastered`` whose MATCH carries
          no label — so AI-report and teacher-approval mastery lands on ``:Ku``
          nodes. Pinning ``:PathStep`` here counted exactly none of it and
          reported a confident zero.
        * The sibling AVERAGES per-learner substance, and a PathStep's is the
          mean over the Kus it teaches. Admitting Kus there would count the same
          applications twice — once through the step, once through its own Ku —
          so it stays PathStep-only. (Until 2026-08-12 the reason given here was
          that ``Ku`` extends ``Entity`` and so scores a flat ``0.0``. That was
          true of the GLOBAL figure only; the per-user score works on a Ku uid,
          which is exactly what ``KuIntelligenceService`` does with it. The
          decision is unchanged, the reason for it is not.)

        Scoping is therefore left entirely to the knowledge clause's
        ``entity_type`` predicate; there is no label pin to contradict it. The
        previous version composed that clause AND pinned the label, which was
        the inconsistency the zero was hiding behind.

        ``collect(type(r))`` groups per node first, so ``total`` counts entities
        rather than edges and ``mastered`` is a strict subset of it.

        Publication gate: OFF for the same USER_STATE reason as its sibling.

        ``$mastered_edge`` is a parameter rather than an interpolated literal:
        the edge types in the MATCH pattern sit in IDENTIFIER position and must
        be interpolated, but this one is a VALUE compared against ``type(r)``,
        and a value belongs in the parameter map (CYP003).
        """
        knowledge_clause, params = build_knowledge_read_clause("n", apply_publication_gate=False)
        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[r:{_ENGAGEMENT_EDGES}]->(n:{NeoLabel.ENTITY})
        WHERE {knowledge_clause}
        WITH n, collect(type(r)) AS rels
        RETURN count(n) AS total,
               sum(CASE WHEN $mastered_edge IN rels THEN 1 ELSE 0 END) AS mastered
        """
        params["user_uid"] = user_uid
        params["mastered_edge"] = RelationshipName.MASTERED.value
        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        if not records:
            return Result.ok(PsEngagementCountsRow(total=0, mastered=0))
        row = records[0]
        return Result.ok(
            PsEngagementCountsRow(
                total=int(row.get("total") or 0), mastered=int(row.get("mastered") or 0)
            )
        )

    async def nous_subtopic_pairs(self) -> Result[list[Neo4jProperties]]:
        """Distinct co-occurring (nous, nous_subtopic) pairs on this PathStep label.

        The PathStep contribution to the dependent nous→sub-topic /search
        dropdown. Scoped to `:PathStep` only — mirror of `KuBackend.nous_subtopic_pairs`
        (see ``_nous_subtopic_pairs_query`` for the co-occurrence semantics); the
        cross-domain merge lives in `SearchRouter.nous_subtopic_map`, not here.
        Graph-derived (content boundary).
        """
        return await self.execute_query(*_nous_subtopic_pairs_query(NeoLabel.PATH_STEP))

    # ========================================================================
    # KNOWLEDGE RELATIONSHIPS (CONTAINS_KNOWLEDGE edges — written at ingestion)
    # ========================================================================

    async def get_knowledge_summary(self, ps_uid: str) -> Result[PsKnowledgeSummaryResult]:
        """Aggregate count and UIDs of knowledge in this step."""
        query = """
        MATCH (ps:Entity {uid: $ps_uid})
        OPTIONAL MATCH (ps)-[r:CONTAINS_KNOWLEDGE]->(ku:Entity)
        RETURN count(r) as count, collect(ku.uid) as uids
        """
        result = await self.execute_query(query, {"ps_uid": ps_uid})
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        if not records:
            return Result.ok({"count": 0, "uids": []})
        record = records[0]
        return Result.ok(
            {
                "count": record["count"],
                "uids": [uid for uid in record["uids"] if uid],
            }
        )

    # ========================================================================
    # KU COMPLETION PROGRESS TRACKING
    # ========================================================================

    async def get_ku_completion_progress(
        self, ps_uid: str, user_uid: UserUID
    ) -> Result[Neo4jProperties]:
        """Return total and mastered KU counts for PathStep progress calculation.

        Progress = mastered_kus / total_kus, over the step's composed Kus
        (``CURRICULUM_COMPOSITION_EDGES``).

        Args:
            ps_uid: PathStep UID
            user_uid: User UID

        Returns:
            Result containing dict with total_kus and mastered_kus
        """
        query = f"""
        MATCH (ps:Entity {{uid: $ps_uid}})-[:{CURRICULUM_COMPOSITION_EDGES}]->(ku:Entity:Ku)
        WITH collect(DISTINCT ku) as all_kus, count(DISTINCT ku) as total
        OPTIONAL MATCH (user:User {{uid: $user_uid}})-[:MASTERED]->(mastered:Entity)
        WHERE mastered IN all_kus
        RETURN total as total_kus, count(DISTINCT mastered) as mastered_kus
        """
        result = await self.execute_query(query, {"ps_uid": ps_uid, "user_uid": user_uid})
        if result.is_error:
            return Result.fail(result)
        if not result.value:
            return Result.ok({"total_kus": 0, "mastered_kus": 0})
        record = result.value[0]
        return Result.ok(
            {
                "total_kus": record["total_kus"],
                "mastered_kus": record["mastered_kus"],
            }
        )

    async def get_composed_ku_uids(self, ps_uid: str) -> Result[list[str]]:
        """The uids of the Kus a PathStep composes, title-ordered — the set its mastery
        is derived over.

        The same edges (``CURRICULUM_COMPOSITION_EDGES``) and the same ``:Ku``-only
        targets as ``detect_path_step_completion`` and ``find_step_mastery_gaps``
        tally, so a learner who masters every uid this returns has mastered the
        step. A step that composes no Ku, and a uid that names no PathStep, are
        both an empty list.
        """
        query = f"""
        MATCH (:Entity:{NeoLabel.PATH_STEP} {{uid: $ps_uid}})
              -[:{CURRICULUM_COMPOSITION_EDGES}]->(ku:Entity:{NeoLabel.KU})
        WITH DISTINCT ku
        ORDER BY ku.title, ku.uid
        RETURN collect(ku.uid) AS uids
        """
        result = await self.execute_query(query, {"ps_uid": ps_uid})
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        return Result.ok([str(uid) for uid in records[0]["uids"]] if records else [])

    # ========================================================================
    # KU → PATHSTEP LOOKUP (for progress tracking)
    # ========================================================================

    async def find_path_steps_for_ku(self, ku_uid: str) -> Result[list[str]]:
        """Find all PathStep UIDs that compose a given KU (``CURRICULUM_COMPOSITION_EDGES``)."""
        query = f"""
        MATCH (ps:Entity:PathStep)-[:{CURRICULUM_COMPOSITION_EDGES}]->(ku:Entity {{uid: $ku_uid}})
        RETURN ps.uid as ps_uid
        """
        result = await self.execute_query(query, {"ku_uid": ku_uid})
        if result.is_error:
            return Result.fail(result)
        return Result.ok([record["ps_uid"] for record in (result.value or [])])

    # ========================================================================
    # CORE READS
    # ========================================================================

    @staticmethod
    def _step_with_knowledge_to_model(record: dict[str, Any]) -> PathStep:
        """Reconstruct a PathStep from an ``s, knowledge_uids`` record.

        Enum conversion (domain, status, step_difficulty) and type coercion are
        handled by the generic node mapper. Defaults are injected for required
        fields that older nodes may be missing (pre-schema writes).

        GRAPH-NATIVE: knowledge_uids come from a CONTAINS_KNOWLEDGE traversal,
        not node properties, so they are injected into the data dict.
        """
        data: dict[str, Any] = dict(record["s"])
        data.setdefault("title", "Path Step")
        data.setdefault("intent", "Complete this path step")
        data.setdefault("mastery_threshold", 0.7)
        data.setdefault("estimated_hours", 1.0)
        data["knowledge_uids"] = [uid for uid in record["knowledge_uids"] if uid]
        return from_neo4j_node(data, PathStep)

    @safe_backend_operation("get_step_with_knowledge")
    async def get_step_with_knowledge(self, uid: str) -> Result[PathStep | None]:
        """Get a step (with its CONTAINS_KNOWLEDGE UIDs) as a typed model, or None.

        A uid that names no PathStep (a Task, a Ku, nothing) is None: the read
        matches the label, so a node of another kind never reaches the model.
        """
        query = f"""
        MATCH (s:Entity:{NeoLabel.PATH_STEP} {{uid: $uid}})
        OPTIONAL MATCH (s)-[r:CONTAINS_KNOWLEDGE]->(ku:Entity)
        RETURN s, collect(ku.uid) as knowledge_uids
        """
        result = await self.execute_query(query, {"uid": uid})
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        if not records:
            return Result.ok(None)
        return Result.ok(self._step_with_knowledge_to_model(records[0]))

    @safe_backend_operation("list_steps_raw")
    async def list_steps_raw(
        self,
        path_uid: str | None,
        limit: int,
        offset: int,
        order_field: str,
        order_direction: str,
        user_uid: UserUID | None = None,
    ) -> Result[list[PathStep]]:
        """List steps (with knowledge UIDs) as typed models, with pagination and filters.

        Withholds draft-marked steps: this is the PathStep CATALOGUE, an
        audience surface. Composes ``build_publication_clause`` rather than
        spelling the predicate out — one definition, NULL-tolerant so the
        pre-``publication_state`` corpus keeps listing.
        """
        published, published_params = build_publication_clause("s")
        predicates = [published]
        if user_uid:
            predicates.append("s.user_uid = $user_uid")
        where_clause = f"WHERE {' AND '.join(predicates)} "

        if path_uid:
            query = f"""
            MATCH (p:Entity {{uid: $path_uid}})-[:HAS_STEP]->(s:Entity {{entity_type: 'path_step'}})
            {where_clause}
            OPTIONAL MATCH (s)-[:CONTAINS_KNOWLEDGE]->(ku:Entity)
            WITH s, collect(ku.uid) as knowledge_uids
            RETURN s, knowledge_uids
            ORDER BY {order_field} {order_direction}
            SKIP $offset
            LIMIT $limit
            """
        else:
            query = f"""
            MATCH (s:Entity {{entity_type: 'path_step'}})
            {where_clause}
            OPTIONAL MATCH (s)-[:CONTAINS_KNOWLEDGE]->(ku:Entity)
            WITH s, collect(ku.uid) as knowledge_uids
            RETURN s, knowledge_uids
            ORDER BY {order_field} {order_direction}
            SKIP $offset
            LIMIT $limit
            """

        params: dict[str, Any] = {"limit": limit, "offset": offset, **published_params}
        if path_uid:
            params["path_uid"] = path_uid
        if user_uid:
            params["user_uid"] = user_uid

        result = await self.execute_query(query, params)
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [self._step_with_knowledge_to_model(record) for record in (result.value or [])]
        )

    # ========================================================================
    # SEARCH QUERIES (migrated from PsSearchService)
    # ========================================================================

    def _records_to_steps(
        self, result: Result[list[dict[str, Any]]], node_key: str = "ps"
    ) -> Result[list[PathStep]]:
        """Convert raw PS node records to PathStep models (Tier 6: conversion
        lives below the hexagonal boundary — services receive typed models)."""
        if result.is_error:
            return Result.fail(result)
        return Result.ok(
            [from_neo4j_node(record[node_key], PathStep) for record in (result.value or [])]
        )

    @safe_backend_operation("find_next_steps")
    async def find_next_steps(self, uid: str, limit: int) -> Result[list[PathStep]]:
        """The published path steps that require this one, each once, in title order."""
        match, params = _dependent_steps_match()
        query = f"""
        {match}
        WITH DISTINCT step
        ORDER BY step.title, step.uid
        LIMIT $limit
        RETURN step
        """
        return self._records_to_steps(
            await self.execute_query(query, {"uid": uid, "limit": limit, **params}),
            node_key="step",
        )

    async def count_next_steps(self, uid: str) -> Result[int]:
        """How many published path steps require this one, with no page limit."""
        match, params = _dependent_steps_match()
        query = f"""
        {match}
        RETURN count(DISTINCT step) AS total
        """
        result = await self.execute_query(query, {"uid": uid, **params})
        if result.is_error:
            return Result.fail(result)
        return Result.ok(int(result.value[0]["total"]))

    @safe_backend_operation("get_standalone_steps")
    async def get_standalone_steps(self, limit: int = 50) -> Result[list[PathStep]]:
        """Get PathStep nodes not belonging to any learning path.

        Args:
            limit: Maximum results

        Returns:
            Result containing PathStep models
        """
        published, published_params = build_publication_clause("ps")
        # Discovery: an unanchored enumeration of every orphan step — a browse
        # surface, so draft-marked steps are withheld. NULL-tolerant (#1006).
        query = f"""
        MATCH (ps:Entity {{entity_type: 'path_step'}})
        WHERE NOT (ps)<-[:HAS_STEP]-(:Entity {{entity_type: 'learning_path'}})
          AND {published}
        RETURN ps
        ORDER BY datetime(ps.updated_at) DESC
        LIMIT $limit
        """
        return self._records_to_steps(
            await self.execute_query(query, {"limit": limit, **published_params})
        )

    @safe_backend_operation("get_prioritized_steps")
    async def get_prioritized_steps(
        self, user_uid: UserUID, limit: int = 20
    ) -> Result[list[PathStep]]:
        """Get PathStep nodes prioritized by user context.

        Prioritization order: in-progress first, then by status, then by priority,
        then by recency.

        Args:
            user_uid: User UID for personalization
            limit: Maximum results

        Returns:
            Result containing PathStep models
        """
        # A MIXED surface (Codex P2, #1008): an unanchored enumeration of every
        # step (catalogue -> gated) that is also ordered by the user's own
        # progress (user-state -> NOT gated). The gate therefore lands AFTER the
        # progress match and yields to it: a step the learner already started is
        # one they reference, so withholding it would delete their own history
        # from the list that exists to prioritise it — and drafts are UNLISTED,
        # not forbidden (the get_visible_to_user carve-out). A step marked draft
        # after they began it stays visible to them and to no one else.
        published, published_params = build_publication_clause("ps")
        query = f"""
        MATCH (ps:Entity {{entity_type: 'path_step'}})
        OPTIONAL MATCH (u:User {{uid: $user_uid}})-[progress:IN_PROGRESS]->(ps)
        WITH ps, progress
        WHERE progress IS NOT NULL OR {published}
        RETURN ps, progress
        ORDER BY
            CASE
                WHEN progress IS NOT NULL THEN 0
                ELSE 1
            END,
            CASE ps.status
                WHEN 'in_progress' THEN 0
                WHEN 'not_started' THEN 1
                ELSE 2
            END,
            CASE ps.priority
                WHEN 'high' THEN 0
                WHEN 'medium' THEN 1
                WHEN 'low' THEN 2
                ELSE 3
            END,
            datetime(ps.updated_at) DESC
        LIMIT $limit
        """
        return self._records_to_steps(
            await self.execute_query(
                query, {"user_uid": user_uid, "limit": limit, **published_params}
            )
        )


class LpBackend(
    _LpStepMixin,
    _LpProgressMixin,
    _LpIntelligenceMixin,
    UniversalNeo4jBackend[LearningPath],
):
    """Domain backend for LearningPath entities.

    Extends UniversalNeo4jBackend[LearningPath] with:
    - ``_LpStepMixin`` — step and path reads + exercise traversal
    - ``_LpProgressMixin`` — KU mastery progress + search queries
    - ``_LpIntelligenceMixin`` — intelligence + adaptive learning + knowledge scope
    """


# ============================================================================
# KNOWLEDGE-HEALTH BACKEND (ADR-080 Horizon-1 structural-health gauge)
# ============================================================================

# Structural edge sets, built from canonical RelationshipName members (typo-proof;
# SKUEL013/030). Every metric scopes BOTH endpoints to knowledge nodes: DEPENDS_ON
# is also the live Task-dependency edge, and BLOCKS/RELATED_TO/… are lateral edges
# on all six activity domains, so an unscoped count would fold activity structure
# into a *knowledge* gauge. Composition is ``CURRICULUM_COMPOSITION_EDGES``.
# Hard prerequisites only — ENABLES/ENABLED_BY (soft enablement) are reported
# separately so ``prerequisite_edge_count`` stays the DAG the ZPD reasons over.
# Used for the broad edge COUNT + COVERAGE (direction doesn't matter there).
# Includes REQUIRES_STEP — the PathStep→PathStep prerequisite edge ingestion writes
# from a step's ``prerequisite_step_uids`` and PS-readiness checks read; a corpus
# with authored PathStep prerequisites but no Ku PREREQUISITE_FOR would otherwise
# read as an empty DAG (Codex #770 P2).
_DAG_EDGES = "|".join(
    (
        RelationshipName.PREREQUISITE_FOR.value,
        RelationshipName.DEPENDS_ON.value,
        RelationshipName.REQUIRES_PREREQUISITE.value,
        RelationshipName.REQUIRES_STEP.value,
    )
)
# For the DEPTH walk, direction matters: PREREQUISITE_FOR points prereq→dependent,
# while DEPENDS_ON / REQUIRES_PREREQUISITE (its lateral auto-inverse) point
# dependent→prereq. Mixing them in one directed variable-length pattern lets an
# inverse pair (A-PREREQUISITE_FOR→B, B-REQUIRES_PREREQUISITE→A) form a 2-cycle
# that inflates depth to the cap. So depth is the max over TWO direction-coherent
# traversals, never one mixed pattern.
_DAG_FORWARD_EDGES = RelationshipName.PREREQUISITE_FOR.value
_DAG_INVERSE_EDGES = "|".join(
    (RelationshipName.DEPENDS_ON.value, RelationshipName.REQUIRES_PREREQUISITE.value)
)
# Learner-state / preference edges. A *structural* gauge must ignore these — user
# activity (viewing, mastering, bookmarking a Ku) is not authoring connectivity,
# and would otherwise raise avg/max degree and un-orphan an isolated Ku as usage
# grows. Degree and orphans are scoped to exclude them (Codex #770 P2).
_TELEMETRY_EDGE_LIST = "[{}]".format(
    ", ".join(
        f"'{rel.value}'"
        for rel in (
            RelationshipName.VIEWED,
            RelationshipName.IN_PROGRESS,
            RelationshipName.MASTERED,
            RelationshipName.MARKED_AS_READ,
            RelationshipName.BOOKMARKED,
            RelationshipName.INTERESTED_IN,
            RelationshipName.PINNED,
        )
    )
)
# Semantic / associative / structural laterals (the "lateral relationships" the
# UI exposes), EXCLUDING the prerequisite pair (counted in the DAG) and the
# enablement pair (counted separately).
_LATERAL_EDGES = "|".join(
    (
        RelationshipName.RELATED_TO.value,
        RelationshipName.SIMILAR_TO.value,
        RelationshipName.COMPLEMENTARY_TO.value,
        RelationshipName.ALTERNATIVE_TO.value,
        RelationshipName.BLOCKS.value,
        RelationshipName.BLOCKED_BY.value,
        RelationshipName.RECOMMENDED_WITH.value,
        RelationshipName.STACKS_WITH.value,
        RelationshipName.SIBLING.value,
        RelationshipName.COUSIN.value,
    )
)
_ENABLEMENT_EDGES = "|".join(
    (RelationshipName.LATERAL_ENABLES.value, RelationshipName.LATERAL_ENABLED_BY.value)
)
# The gauge matches knowledge nodes by ``entity_type``, NOT by domain label, the
# way the rest of this file reads PathSteps: ``entity_type`` is the discriminator
# every writer sets, so a node missing its domain label is still counted in the
# corpus census and coverage.
_KNOWLEDGE_ENTITY_TYPES = (
    EntityType.KU.value,
    EntityType.PATH_STEP.value,
    EntityType.LEARNING_PATH.value,
    EntityType.EXERCISE.value,
)


def _knowledge_node(var: str) -> str:
    """``(var.entity_type IN ['ku','path_step',…])`` — in the knowledge subgraph."""
    types = ", ".join(f"'{t}'" for t in _KNOWLEDGE_ENTITY_TYPES)
    return f"({var}.entity_type IN [{types}])"


# One round-trip corpus measurement. ``__TOKEN__`` placeholders are substituted
# (not f-string braces — the query is dense with map / count{} / exists{} literals
# that would need doubling). Nodes are matched by ``entity_type`` (not domain
# label — some are persisted label-less). Degree counts incident edges per Ku
# EXCLUDING learner-state telemetry (``__TELEMETRY__``) so the gauge stays
# structural as usage grows (reproduces the ADR-080 measure: avg ≈ 2.16, 17
# orphans); every specialized slice scopes both endpoints to knowledge nodes via
# ``__KA__``/``__KB__``/``__KO__``.
_KNOWLEDGE_HEALTH_QUERY_TEMPLATE = """
CALL () { MATCH (k:Entity {entity_type: __ET_KU__}) RETURN count(k) AS total_kus }
CALL () { MATCH (ps:Entity {entity_type: __ET_PS__}) RETURN count(ps) AS total_path_steps }
CALL () { MATCH (lp:Entity {entity_type: __ET_LP__}) RETURN count(lp) AS total_learning_paths }
CALL () { MATCH (ex:Entity {entity_type: __ET_EX__}) RETURN count(ex) AS total_exercises }
CALL () {
    MATCH (k:Entity {entity_type: __ET_KU__})
    WITH k, count{ (k)-[r]-() WHERE NOT type(r) IN __TELEMETRY__ } AS deg
    RETURN coalesce(round(avg(deg), 4), 0.0) AS avg_ku_degree,
           coalesce(max(deg), 0) AS max_ku_degree,
           count(CASE WHEN deg = 0 THEN 1 END) AS orphan_ku_count
}
CALL () {
    MATCH (k:Entity {entity_type: __ET_KU__})
    WHERE count{ (k)-[r]-() WHERE NOT type(r) IN __TELEMETRY__ } = 0
    WITH k ORDER BY k.uid
    RETURN collect({ uid: k.uid, title: coalesce(k.title, k.uid) }) AS orphan_kus
}
CALL () {
    RETURN count{ (:Entity {entity_type: __ET_PS__})-[:__COMPOSITION__]->(:Entity {entity_type: __ET_KU__}) }
        AS composition_edge_count
}
CALL () {
    // A step composing no Ku is a content defect: a step's mastery is derived
    // from its Kus, so it can never be mastered and it contributes nothing to
    // its path's (Ku-counted) progress. Listed by uid so the author can fix
    // each one.
    MATCH (ps:Entity {entity_type: __ET_PS__})
    WHERE NOT exists{ (ps)-[:__COMPOSITION__]->(:Entity {entity_type: __ET_KU__}) }
    WITH ps ORDER BY ps.uid
    RETURN count(ps) AS ku_less_step_count,
           collect({ uid: ps.uid, title: coalesce(ps.title, ps.uid) }) AS ku_less_steps
}
CALL () {
    MATCH (k:Entity {entity_type: __ET_KU__})
    WHERE exists{ (:Entity {entity_type: __ET_PS__})-[:__COMPOSITION__]->(k) }
    RETURN count(k) AS composed_ku_count
}
CALL () {
    RETURN count{ (a)-[:__DAG__]->(b) WHERE __KA__ AND __KB__ } AS prerequisite_edge_count
}
CALL () {
    MATCH (k:Entity {entity_type: __ET_KU__})
    WHERE exists{ (k)-[:__DAG__]-(o) WHERE __KO__ }
    RETURN count(k) AS dag_ku_count
}
CALL () {
    // Depth over the forward Ku prerequisite chain (PREREQUISITE_FOR: prereq→dependent).
    OPTIONAL MATCH fp = (a:Entity {entity_type: __ET_KU__})-[:__DAG_FWD__*1..__DEPTH__]->(b:Entity {entity_type: __ET_KU__})
    RETURN coalesce(max(length(fp)), 0) AS fwd_depth
}
CALL () {
    // Depth over the inverse-direction Ku chain (DEPENDS_ON/REQUIRES_PREREQUISITE:
    // dependent→prereq). Kept in a SEPARATE pattern from the forward walk so an
    // inverse pair cannot form a depth-inflating cycle.
    OPTIONAL MATCH bp = (a:Entity {entity_type: __ET_KU__})-[:__DAG_INV__*1..__DEPTH__]->(b:Entity {entity_type: __ET_KU__})
    RETURN coalesce(max(length(bp)), 0) AS inv_depth
}
CALL () {
    // Depth over PathStep prerequisite chains (REQUIRES_STEP: dependent step→prereq
    // step), a coherent direction of its own.
    OPTIONAL MATCH sp = (a:Entity {entity_type: __ET_PS__})-[:__REQUIRES_STEP__*1..__DEPTH__]->(b:Entity {entity_type: __ET_PS__})
    RETURN coalesce(max(length(sp)), 0) AS step_depth
}
CALL () {
    RETURN count{ (a)-[:__ORGANIZES__]->(b) WHERE __KA__ AND __KB__ } AS organizes_edge_count
}
CALL () {
    MATCH (k:Entity {entity_type: __ET_KU__})
    WHERE exists{ (k)-[:__ORGANIZES__]-(o) WHERE __KO__ }
    RETURN count(k) AS organized_ku_count
}
CALL () {
    RETURN count{ (a)-[:__LATERAL__]->(b) WHERE __KA__ AND __KB__ } AS lateral_edge_count
}
CALL () {
    RETURN count{ (a)-[:__ENABLEMENT__]->(b) WHERE __KA__ AND __KB__ } AS enablement_edge_count
}
CALL () {
    // Practice coverage: every exercise is curriculum (ADR-091 S2), authored in the
    // content vault and anchored by the step's own exercise_uids.
    MATCH (ps:Entity {entity_type: __ET_PS__})
    WHERE exists{ (ps)-[:__HAS_EXERCISE__]->(:Entity {entity_type: __ET_EX__}) }
    RETURN count(ps) AS path_steps_with_exercise
}
CALL () {
    // Draft-marked curriculum (publication_state: draft) — COUNTED, not excluded.
    // This gauge is authoring guidance, so a draft's orphans and coverage gaps are
    // exactly what the author needs to see; silently dropping drafts would also
    // move the ADR-080 baseline. Learner-facing surfaces withhold drafts instead
    // (build_publication_clause). Reporting the count keeps the other totals
    // interpretable: "N of these are not published yet".
    MATCH (d:Entity)
    WHERE d.entity_type IN [__ET_KU__, __ET_PS__, __ET_LP__, __ET_EX__]
      AND d.publication_state = $publication_draft
    RETURN count(d) AS draft_curriculum_count
}
RETURN total_kus, total_path_steps, total_learning_paths, total_exercises,
       avg_ku_degree, max_ku_degree, orphan_ku_count, orphan_kus,
       ku_less_step_count, ku_less_steps,
       composition_edge_count, composed_ku_count,
       prerequisite_edge_count, dag_ku_count,
       reduce(m = 0, x IN [fwd_depth, inv_depth, step_depth] | CASE WHEN x > m THEN x ELSE m END)
           AS dag_max_depth,
       organizes_edge_count, organized_ku_count,
       lateral_edge_count, enablement_edge_count, path_steps_with_exercise,
       draft_curriculum_count
"""


def _build_knowledge_health_query() -> str:
    """Substitute the structural edge sets, knowledge-node predicates, and depth
    cap into the corpus query. Built once at import time."""
    query = _KNOWLEDGE_HEALTH_QUERY_TEMPLATE
    substitutions = {
        "__COMPOSITION__": CURRICULUM_COMPOSITION_EDGES,
        # Order matters: replace the longer __DAG_* tokens before __DAG__.
        "__DAG_FWD__": _DAG_FORWARD_EDGES,
        "__DAG_INV__": _DAG_INVERSE_EDGES,
        "__DAG__": _DAG_EDGES,
        "__ORGANIZES__": RelationshipName.ORGANIZES.value,
        "__LATERAL__": _LATERAL_EDGES,
        "__ENABLEMENT__": _ENABLEMENT_EDGES,
        "__REQUIRES_STEP__": RelationshipName.REQUIRES_STEP.value,
        "__HAS_EXERCISE__": RelationshipName.HAS_EXERCISE.value,
        "__TELEMETRY__": _TELEMETRY_EDGE_LIST,
        "__DEPTH__": str(KnowledgeHealth.PREREQUISITE_DEPTH_CAP),
        "__ET_KU__": f"'{EntityType.KU.value}'",
        "__ET_PS__": f"'{EntityType.PATH_STEP.value}'",
        "__ET_LP__": f"'{EntityType.LEARNING_PATH.value}'",
        "__ET_EX__": f"'{EntityType.EXERCISE.value}'",
        "__KA__": _knowledge_node("a"),
        "__KB__": _knowledge_node("b"),
        "__KO__": _knowledge_node("o"),
    }
    for token, value in substitutions.items():
        query = query.replace(token, value)
    return query


_KNOWLEDGE_HEALTH_QUERY = _build_knowledge_health_query()
# Sourced from build_publication_clause so the draft vocabulary has ONE definition.
_KNOWLEDGE_HEALTH_PARAMS: dict[str, str] = build_publication_clause("d")[1]

_EMPTY_KNOWLEDGE_HEALTH_RAW: KnowledgeHealthRaw = {
    "total_kus": 0,
    "total_path_steps": 0,
    "total_learning_paths": 0,
    "total_exercises": 0,
    "avg_ku_degree": 0.0,
    "max_ku_degree": 0,
    "orphan_ku_count": 0,
    "orphan_kus": [],
    "ku_less_step_count": 0,
    "ku_less_steps": [],
    "composition_edge_count": 0,
    "composed_ku_count": 0,
    "prerequisite_edge_count": 0,
    "dag_ku_count": 0,
    "dag_max_depth": 0,
    "organizes_edge_count": 0,
    "organized_ku_count": 0,
    "lateral_edge_count": 0,
    "enablement_edge_count": 0,
    "path_steps_with_exercise": 0,
    "draft_curriculum_count": 0,
}


class KnowledgeHealthBackend:
    """Read-only corpus-level structural measurement over the knowledge subgraph.

    Executor-based (like ``CrossDomainBackend``) rather than a
    ``UniversalNeo4jBackend[T]`` subclass: this gauge spans all four curriculum
    labels (Ku / PathStep / LearningPath / Exercise) at once, so the
    single-entity-type model does not fit. One round-trip yields the raw
    structural facts — node counts, Ku degree distribution (incident edges minus
    learner-state telemetry), the orphan-Ku list, and composition /
    prerequisite-DAG / ORGANIZES / lateral / practice coverage.
    ``KnowledgeHealthService`` derives coverage ratios, the composite
    GDS-readiness score, and the authoring flags from these facts (ADR-080 H1).
    """

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self.executor = executor
        self.logger = get_logger("skuel.backends.knowledge_health")

    async def measure_knowledge_subgraph(self) -> Result[KnowledgeHealthRaw]:
        """Measure the knowledge subgraph's raw structural facts in one query.

        Backend: the corpus query scopes every specialized metric to knowledge
        nodes; degree/orphans count incident edges minus learner-state telemetry.
        An empty graph yields the all-zeros shape, not an error.
        """
        result = await self.executor.execute_query(
            _KNOWLEDGE_HEALTH_QUERY, _KNOWLEDGE_HEALTH_PARAMS
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        if not rows:
            # Defensive: the aggregating query always returns exactly one row, so
            # this is essentially unreachable. Read-only constant, never mutated.
            return Result.ok(_EMPTY_KNOWLEDGE_HEALTH_RAW)
        row = rows[0]
        orphan_kus: list[KnowledgeOrphanKu] = [
            {"uid": str(entry["uid"]), "title": str(entry["title"])}
            for entry in (row.get("orphan_kus") or [])
        ]
        ku_less_steps: list[KnowledgeKuLessStep] = [
            {"uid": str(entry["uid"]), "title": str(entry["title"])}
            for entry in (row.get("ku_less_steps") or [])
        ]
        return Result.ok(
            KnowledgeHealthRaw(
                total_kus=int(row["total_kus"]),
                total_path_steps=int(row["total_path_steps"]),
                total_learning_paths=int(row["total_learning_paths"]),
                total_exercises=int(row["total_exercises"]),
                avg_ku_degree=float(row["avg_ku_degree"]),
                max_ku_degree=int(row["max_ku_degree"]),
                orphan_ku_count=int(row["orphan_ku_count"]),
                orphan_kus=orphan_kus,
                ku_less_step_count=int(row["ku_less_step_count"]),
                ku_less_steps=ku_less_steps,
                composition_edge_count=int(row["composition_edge_count"]),
                composed_ku_count=int(row["composed_ku_count"]),
                prerequisite_edge_count=int(row["prerequisite_edge_count"]),
                dag_ku_count=int(row["dag_ku_count"]),
                dag_max_depth=int(row["dag_max_depth"]),
                organizes_edge_count=int(row["organizes_edge_count"]),
                organized_ku_count=int(row["organized_ku_count"]),
                lateral_edge_count=int(row["lateral_edge_count"]),
                enablement_edge_count=int(row["enablement_edge_count"]),
                path_steps_with_exercise=int(row["path_steps_with_exercise"]),
                draft_curriculum_count=int(row["draft_curriculum_count"]),
            )
        )


def _embedding_coverage_entry(label: NeoLabel) -> str:
    """One scan label's map entry: total vs embedding-less counts.

    The per-label scope filter (``LABEL_EXTRA_FILTERS`` — e.g. UserEntry's
    knowledge-pipeline/non-private clause) is ANDed into BOTH counts, so a
    node the pipeline deliberately never embeds is neither counted nor
    reported missing.
    """
    extra = LABEL_EXTRA_FILTERS.get(label.value)
    total_scope = f" WHERE {extra}" if extra else ""
    missing_where = "n.embedding IS NULL" + (f" AND {extra}" if extra else "")
    return (
        f"{{label: '{label.value}', "
        f"total: count{{ MATCH (n:{label.value}){total_scope} }}, "
        f"missing: count{{ MATCH (n:{label.value}) WHERE {missing_where} }}}}"
    )


# Import-time NeoLabel() conversion: SKUEL030 cannot see through the
# interpolation below, and Neo4j answers an unknown label with zero rows
# instead of an error — so an unknown scan label must fail loudly here.
_EMBEDDING_COVERAGE_LABELS: tuple[NeoLabel, ...] = tuple(
    NeoLabel(label) for label in EMBEDDING_SCAN_LABELS
)

_EMBEDDING_COVERAGE_QUERY = (
    "RETURN [\n  "
    + ",\n  ".join(_embedding_coverage_entry(label) for label in _EMBEDDING_COVERAGE_LABELS)
    + "\n] AS coverage"
)


class EmbeddingCoverageBackend:
    """Read-only embedding-coverage scan across every embeddable label.

    Executor-based like ``KnowledgeHealthBackend`` (the probe spans the
    embeddable entity labels plus both chunk labels at once, so the
    single-entity-type model does not fit). One round trip of ``count{}``
    pairs — total vs ``embedding IS NULL`` — per ``EMBEDDING_SCAN_LABELS``
    label. A pure count query: no LLM/embedding client, CORE-tier safe, which
    is exactly why the gauge works when the capability that fills the gap is
    off.
    """

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self.executor = executor
        self.logger = get_logger("skuel.backends.embedding_coverage")

    async def measure_embedding_coverage(self) -> Result[EmbeddingCoverage]:
        """Count total vs embedding-less nodes per scan label, one round trip.

        An empty graph yields all-zero coverage (``is_complete`` True), not an
        error. Remedy assignment (``LabelCoverage.backfill``) and the totals
        fold live in ``core.services.embeddings.retrievability``.
        """
        result = await self.executor.execute_query(_EMBEDDING_COVERAGE_QUERY)
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        entries = (rows[0].get("coverage") or []) if rows else []
        by_label = tuple(
            LabelCoverage(
                label=str(entry["label"]),
                total=int(entry["total"]),
                missing=int(entry["missing"]),
                backfill=label_backfill(str(entry["label"])),
            )
            for entry in entries
        )
        return Result.ok(EmbeddingCoverage.from_label_counts(by_label))


if TYPE_CHECKING:
    # mypy holds each backend to the protocol its services type against, signatures
    # included. Its runtime twin: tests/unit/adapters/test_backend_protocol_conformance.py.
    _KU_IS_ITS_PROTOCOL: type[KuOperations] = KuBackend
    _PS_IS_ITS_PROTOCOL: type[PsOperations] = PsBackend
    _LP_IS_ITS_PROTOCOL: type[LpOperations] = LpBackend
