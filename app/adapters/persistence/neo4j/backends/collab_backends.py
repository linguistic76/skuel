"""Collaboration backends: Group, LateralRelationship, Notification, ReviewQueue."""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING, Any, cast

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node
from adapters.persistence.neo4j.universal_backend import UniversalNeo4jBackend
from core.models.enums import EntityType
from core.models.enums.pipeline import Pipeline
from core.models.group.group import Group, default_group_uid
from core.models.relationship_names import RelationshipName
from core.models.type_hints import EntityUID, Neo4jProperties, UserUID
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Result

if TYPE_CHECKING:
    from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
    from core.models.exercises.revised_exercise import RevisedExercise  # noqa: F401
    from core.models.forms.form_template import FormTemplate  # noqa: F401
    from core.models.interaction.interaction import Interaction  # noqa: F401
    from core.models.resource.resource import Resource  # noqa: F401
    from core.ports.query_types import (
        BlockingChainRow,
        CousinRow,
        LateralRelationshipRow,
        NotificationRow,
        RelationshipGraphRow,
        SiblingRow,
    )


class GroupBackend(UniversalNeo4jBackend["Group"]):
    """
    Domain backend for Group entities.

    Provides:
    - create_owns_relationship — OWNS relationship from teacher to group
    - get_user_groups          — Groups a user is a member of
    - add_member               — Create MEMBER_OF relationship
    - remove_member            — Delete MEMBER_OF relationship
    - get_members              — Query members with metadata
    - get_member_count         — Count members in a group
    """

    async def create_owns_relationship(self, teacher_uid: str, group_uid: str) -> Result[bool]:
        """Create OWNS relationship from teacher to group."""
        result = await self.execute_query(
            """
            MATCH (teacher:User {uid: $teacher_uid})
            MATCH (group:Group {uid: $group_uid})
            MERGE (teacher)-[:OWNS]->(group)
            RETURN true as success
            """,
            {"teacher_uid": teacher_uid, "group_uid": group_uid},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(True)

    @safe_backend_operation("get_user_groups")
    async def get_user_groups(
        self, user_uid: UserUID, role: str | None = None, *, include_owned: bool = False
    ) -> Result[list[Group]]:
        """Get the active groups a user belongs to (``MEMBER_OF``), and with ``include_owned`` the ones they ``OWNS`` too.

        Args:
            user_uid: UID of the member.
            role: Optional MEMBER_OF role filter (e.g. "student", "teacher").
                None returns memberships in all roles. An ``OWNS`` edge has
                no role and is never filtered by it.
            include_owned: Also list the groups the user owns — the Share
                panel's group candidates are the joined AND owned groups,
                the same reach the audience fragment admits through
                (``MEMBER_OF|OWNS`` of an active group).
        """
        params: dict[str, Any] = {"user_uid": user_uid}
        role_clause = ""
        if role is not None:
            role_clause = "AND r.role = $role"
            params["role"] = role
        if include_owned:
            reach = f"{RelationshipName.MEMBER_OF.value}|{RelationshipName.OWNS.value}"
            if role_clause:
                role_clause = f"AND (type(r) = '{RelationshipName.OWNS.value}' OR r.role = $role)"
        else:
            reach = RelationshipName.MEMBER_OF.value
        result = await self.execute_query(
            f"""
            MATCH (user:User {{uid: $user_uid}})-[r:{reach}]->(group:Group)
            WHERE group.is_active = true {role_clause}
            RETURN DISTINCT group
            ORDER BY datetime(group.created_at) DESC
            """,
            params,
        )
        if result.is_error:
            return Result.fail(result)
        # Mapped here, not at the service: from_neo4j_node is the same mapper get()
        # uses, so a membership listing and a by-UID read rebuild a Group the same
        # way — including ignoring properties the dataclass does not declare, which
        # a constructor splat rejects outright.
        return Result.ok(
            [from_neo4j_node(dict(record["group"]), Group) for record in (result.value or [])]
        )

    async def add_member(
        self,
        group_uid: str,
        user_uid: UserUID,
        joined_at: str,
        role: str = "student",
    ) -> Result[list[Neo4jProperties]]:
        """Create or update the MEMBER_OF relationship from user to group.

        ``MERGE`` makes this an upsert, so re-adding an existing member is
        idempotent. ``joined_at`` is set ``ON CREATE`` only: it records when
        this membership *began*, and re-stamping it on a duplicate add would
        rewrite history — the roster would show the wrong date, and anything
        reasoning about what a member could see at a past moment (the
        submission audience backfill) would treat an old membership as new.
        ``role`` is set unconditionally, since a promotion is a real change.
        """
        result = await self.execute_query(
            f"""
            MATCH (user:User {{uid: $user_uid}})
            MATCH (group:Group {{uid: $group_uid}})
            MERGE (user)-[r:{RelationshipName.MEMBER_OF}]->(group)
            ON CREATE SET r.joined_at = datetime($joined_at)
            SET r.role = $role
            RETURN true as success
            """,
            {
                "user_uid": user_uid,
                "group_uid": group_uid,
                "joined_at": joined_at,
                "role": role,
            },
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value or [])

    async def remove_member(
        self, group_uid: str, user_uid: UserUID
    ) -> Result[list[Neo4jProperties]]:
        """Delete MEMBER_OF relationship between user and group."""
        result = await self.execute_query(
            f"""
            MATCH (user:User {{uid: $user_uid}})-[r:{RelationshipName.MEMBER_OF}]->(group:Group {{uid: $group_uid}})
            DELETE r
            RETURN count(r) as deleted_count
            """,
            {"user_uid": user_uid, "group_uid": group_uid},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value or [])

    async def get_members(self, group_uid: str) -> Result[list[Neo4jProperties]]:
        """Get all members of a group with metadata.

        A member's name is the one a page shows: their display name, else their username
        (``title``), else their uid.
        """
        result = await self.execute_query(
            f"""
            MATCH (user:User)-[r:{RelationshipName.MEMBER_OF}]->(group:Group {{uid: $group_uid}})
            RETURN user.uid as user_uid,
                   coalesce(user.display_name, user.title, user.uid) as user_name,
                   r.role as role,
                   r.joined_at as joined_at
            ORDER BY datetime(r.joined_at)
            """,
            {"group_uid": group_uid},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value or [])

    async def get_member_count(self, group_uid: str) -> Result[int]:
        """Get current member count for a group."""
        result = await self.execute_query(
            f"""
            MATCH (user:User)-[:{RelationshipName.MEMBER_OF}]->(group:Group {{uid: $group_uid}})
            RETURN count(user) as member_count
            """,
            {"group_uid": group_uid},
        )
        if result.is_error:
            return Result.fail(result)
        records = result.value or []
        count = records[0]["member_count"] if records else 0
        return Result.ok(count)

    # ========================================================================
    # TEACHER REVIEW OPERATIONS (migrated from TeacherReviewService)
    # ========================================================================

    async def get_teacher_groups_with_stats(
        self, teacher_uid: str
    ) -> Result[list[Neo4jProperties]]:
        """Get teacher's groups with member, exercise, and pending feedback-request counts.

        ``pending_count`` reads ``SUBMITTED_TO_GROUP`` on an active group only
        (ADR-088 §2-§3): a deactivated group still lists, with nothing pending.
        """
        query = f"""
        MATCH (teacher:User {{uid: $teacher_uid}})-[:{RelationshipName.OWNS.value}]->(g:Group)
        OPTIONAL MATCH (member:User)-[:{RelationshipName.MEMBER_OF.value}]->(g)
        OPTIONAL MATCH (ex:Entity:Exercise)-[:{RelationshipName.SHARED_WITH_GROUP.value}]->(g)
        OPTIONAL MATCH (sub:Entity:UserEntry)-[:{RelationshipName.SUBMITTED_TO_GROUP.value}]->(g)
          WHERE sub.pipeline = $pipeline
            AND g.is_active = true
            AND NOT sub.status IN ['completed', 'archived']
        RETURN g.uid AS uid,
               g.name AS name,
               g.description AS description,
               g.is_active AS is_active,
               g.created_at AS created_at,
               count(DISTINCT member) AS member_count,
               count(DISTINCT ex) AS exercise_count,
               count(DISTINCT sub) AS pending_count
        ORDER BY datetime(created_at) DESC
        """
        return await self.execute_query(
            query, {"teacher_uid": teacher_uid, "pipeline": Pipeline.TEACHER_REVIEW.value}
        )

    async def get_group_detail(
        self, group_uid: str, teacher_uid: str
    ) -> Result[list[Neo4jProperties]]:
        """Get members of a teacher's group with their feedback-request progress.

        Counts ``SUBMITTED_TO_GROUP`` to this group only while it is active
        (ADR-088 §3); a deactivated group's members still list, with zero counts.
        """
        query = f"""
        MATCH (teacher:User {{uid: $teacher_uid}})-[:{RelationshipName.OWNS.value}]->(g:Group {{uid: $group_uid}})
        MATCH (member:User)-[r:{RelationshipName.MEMBER_OF.value}]->(g)
        OPTIONAL MATCH (member)-[:{RelationshipName.OWNS.value}]->(sub:Entity:UserEntry)
                      -[:{RelationshipName.SUBMITTED_TO_GROUP.value}]->(g)
          WHERE sub.pipeline = $pipeline AND g.is_active = true
        RETURN member.uid AS user_uid,
               coalesce(member.display_name, member.title, member.uid) AS user_name,
               r.role AS role,
               r.joined_at AS joined_at,
               count(DISTINCT sub) AS submission_count,
               count(DISTINCT CASE WHEN sub.status = 'completed' THEN sub.uid END) AS reviewed_count,
               count(DISTINCT CASE WHEN sub.status IN ['submitted', 'active', 'revision_requested'] THEN sub.uid END) AS pending_count
        ORDER BY datetime(joined_at)
        """
        return await self.execute_query(
            query,
            {
                "group_uid": group_uid,
                "teacher_uid": teacher_uid,
                "pipeline": Pipeline.TEACHER_REVIEW.value,
            },
        )

    async def get_or_create_default_group(
        self, teacher_uid: str, now: str
    ) -> Result[list[Neo4jProperties]]:
        """MERGE the admin's default group, creating it if it doesn't exist.

        Keyed by ``default_group_uid``; a group this creates carries
        ``is_default = true``, the property the co-membership rule reads (the
        predicate and its enumerating twin).
        Returns a record with group_uid.
        """
        query = f"""
        MATCH (teacher:User {{uid: $teacher_uid}})
        MERGE (teacher)-[:{RelationshipName.OWNS.value}]->(g:Group {{uid: $group_uid}})
        ON CREATE SET g.name = 'Default Group',
                      g.description = 'Auto-created default group',
                      g.is_active = true,
                      g.is_default = true,
                      g.created_at = datetime($now)
        RETURN g.uid AS group_uid
        """
        return await self.execute_query(
            query,
            {"teacher_uid": teacher_uid, "group_uid": default_group_uid(teacher_uid), "now": now},
        )

    async def ensure_group_member(
        self, user_uid: UserUID, group_uid: str, now: str
    ) -> Result[list[Neo4jProperties]]:
        """MERGE MEMBER_OF relationship — idempotent student enrolment in a group."""
        query = f"""
        MATCH (user:User {{uid: $user_uid}})
        MATCH (group:Group {{uid: $group_uid}})
        MERGE (user)-[r:{RelationshipName.MEMBER_OF.value}]->(group)
        ON CREATE SET r.joined_at = datetime($now), r.role = 'student'
        RETURN true AS success
        """
        return await self.execute_query(
            query, {"user_uid": user_uid, "group_uid": group_uid, "now": now}
        )


class LateralRelationshipBackend:
    """
    Backend for lateral relationship Cypher queries.

    Lateral relationships are cross-entity-type graph operations (BLOCKS, PREREQUISITE_FOR,
    ALTERNATIVE_TO, COMPLEMENTARY_TO, SIBLING, RELATED_TO). This backend encapsulates all
    Cypher queries, keeping LateralRelationshipService free of inline queries.

    Similar to NotificationBackend — uses raw Cypher via executor rather than
    UniversalNeo4jBackend, since it manages relationships between arbitrary entity
    types rather than CRUD on a single entity type.

    See: /docs/architecture/RELATIONSHIPS_ARCHITECTURE.md
    """

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self.executor = executor

    # ========================================================================
    # CRUD Methods (4)
    # ========================================================================

    async def create_relationship(
        self,
        source_uid: str,
        target_uid: str,
        relationship_type: RelationshipName,
        metadata: dict[str, Any],
        created_at: str,
    ) -> Result[list[Neo4jProperties]]:
        """MERGE a lateral relationship between two entities (upsert, idempotent).

        Both ends bind ``:Entity`` — the label every endpoint carries by the
        ``check_entities_exist`` contract; every writer and reader in this block
        binds the same way.

        ``created_at`` is stamped ``ON CREATE`` only, so re-asserting an existing
        edge refreshes its metadata without rewriting when the edge first
        appeared. It arrives as an ISO string from the service rather than a
        Cypher ``datetime()`` — see the note at its stamp site for why the
        representation is fixed.

        The row returns the *persisted* ``created_at`` alongside the edge, which
        is the candidate on a fresh edge and the original on a re-assert. The
        service needs that distinction to give a late-created inverse the
        forward edge's real timestamp rather than a fresh one.
        """
        return await self.executor.execute_query(
            f"""
            MATCH (source:Entity {{uid: $source_uid}})
            MATCH (target:Entity {{uid: $target_uid}})
            MERGE (source)-[r:{relationship_type}]->(target)
            ON CREATE SET r.created_at = $created_at
            SET r += $metadata
            RETURN r, r.created_at AS created_at
            """,
            {
                "source_uid": source_uid,
                "target_uid": target_uid,
                "metadata": metadata,
                "created_at": created_at,
            },
        )

    async def delete_relationship(
        self,
        source_uid: str,
        target_uid: str,
        relationship_type: RelationshipName,
    ) -> Result[list[Neo4jProperties]]:
        """Delete a lateral relationship. Returns deleted_count."""
        return await self.executor.execute_query(
            f"""
            MATCH (source:Entity {{uid: $source_uid}})-[r:{relationship_type}]->(target:Entity {{uid: $target_uid}})
            DELETE r
            RETURN count(r) as deleted_count
            """,
            {"source_uid": source_uid, "target_uid": target_uid},
        )

    async def create_inverse(
        self,
        source_uid: str,
        target_uid: str,
        relationship_type: RelationshipName,
        metadata: dict[str, Any],
        created_at: str,
    ) -> Result[list[Neo4jProperties]]:
        """MERGE the inverse edge for asymmetric types (upsert, idempotent).

        Same ``ON CREATE`` stamping as ``create_relationship`` — the inverse is a
        real edge a reader can land on, so it gets the same timestamp guarantee.
        """
        return await self.executor.execute_query(
            f"""
            MATCH (source:Entity {{uid: $source_uid}})
            MATCH (target:Entity {{uid: $target_uid}})
            MERGE (source)-[r:{relationship_type}]->(target)
            ON CREATE SET r.created_at = $created_at
            SET r += $metadata
            """,
            {
                "source_uid": source_uid,
                "target_uid": target_uid,
                "metadata": metadata,
                "created_at": created_at,
            },
        )

    async def delete_inverse(
        self,
        source_uid: str,
        target_uid: str,
        relationship_type: RelationshipName,
    ) -> Result[list[Neo4jProperties]]:
        """Delete inverse relationship for asymmetric types."""
        return await self.executor.execute_query(
            f"""
            MATCH (source:Entity {{uid: $source_uid}})-[r:{relationship_type}]->(target:Entity {{uid: $target_uid}})
            DELETE r
            """,
            {"source_uid": source_uid, "target_uid": target_uid},
        )

    # ========================================================================
    # Query Methods (6)
    # ========================================================================

    async def get_relationships(
        self,
        entity_uid: EntityUID,
        type_filter: str,
        pattern: str,
        user_uid: UserUID | None = None,
    ) -> Result[list[LateralRelationshipRow]]:
        """Get lateral relationships for an entity, targets scoped to the caller's audience.

        The anchor's reachability is the service's ownership gate; this filter
        covers the OTHER end (ADR-085 G4): a lateral edge can join an owned
        entity to ANY node, so the returned targets must themselves be in the
        caller's audience — the far-node predicate (``build_far_node_clause``)
        with the caller as the owner: a target the caller owns through any of the
        three ownership spellings (``user_uid``, ``owner_uid``, the ``OWNS`` edge —
        an Exercise carries no ``user_uid``), or shared content nobody owns that
        is published. A draft's title does not ride a lateral edge into a reader;
        the edge stays, so a republish restores it. With no user the caller owns
        nothing, so only published shared content survives — fail-closed.

        Args:
            entity_uid: Entity UID
            type_filter: Pipe-separated relationship types (e.g. "BLOCKS|PREREQUISITE_FOR")
            pattern: Direction pattern — one of "outgoing", "incoming", "both"
            user_uid: Requesting user; None keeps only published shared targets
        """
        from adapters.persistence.neo4j.query.cypher import build_far_node_clause

        if pattern == "outgoing":
            match_pattern = f"(entity:Entity)-[r:{type_filter}]->(related)"
        elif pattern == "incoming":
            match_pattern = f"(entity:Entity)<-[r:{type_filter}]-(related)"
        else:
            match_pattern = f"(entity:Entity)-[r:{type_filter}]-(related)"

        # The caller is the anchor's owner as far as this read is concerned (the
        # service admitted the anchor as the caller's own or as curriculum). A
        # null $user_uid is the one-element list [null]: it owns nothing and is
        # not the empty owner list that would stand for a shared anchor, so the
        # publication arm applies.
        audience_filter, audience_params = build_far_node_clause("related", "[$user_uid]")

        result = await self.executor.execute_query(
            f"""
            MATCH {match_pattern}
            WHERE entity.uid = $entity_uid
              AND {audience_filter}
            RETURN
                type(r) as relationship_type,
                related.uid as related_uid,
                related.title as related_title,
                properties(r) as metadata,
                CASE
                    WHEN startNode(r) = entity THEN 'outgoing'
                    ELSE 'incoming'
                END as direction
            ORDER BY relationship_type, related_title
            """,
            {"entity_uid": entity_uid, "user_uid": user_uid, **audience_params},
        )
        if result.is_error:
            return Result.fail(result)
        rows: list[LateralRelationshipRow] = [
            {
                "relationship_type": r["relationship_type"],
                "related_uid": r["related_uid"],
                "related_title": r["related_title"],
                "metadata": r["metadata"],
                "direction": r["direction"],
            }
            for r in result.value or []
        ]
        return Result.ok(rows)

    async def get_siblings(self, entity_uid: EntityUID) -> Result[list[SiblingRow]]:
        """Get sibling entities derived from hierarchy (same parent).

        "Same parent" is defined by the forward (parent→child) hierarchy edges:
        the six ``HAS_SUB*`` composition edges written by
        ``_HierarchyMixin.create_hierarchy_relationship``, plus ``HAS_STEP``
        (LearningPath→PathStep) and ``ORGANIZES`` (MOC composition). The inverse
        ``SUB*_OF`` edges are deliberately absent — they point child→parent, the
        wrong way round for this traversal.

        Both the anchor edge and the sibling edge are constrained to that set, so
        an unrelated edge into the entity (``BLOCKS``, ``OWNS``, …) cannot
        manufacture a false parent.
        """
        result = await self.executor.execute_query(
            """
            MATCH (parent)-[anchor]->(entity:Entity {uid: $entity_uid})
            MATCH (parent)-[r]->(sibling)
            WHERE sibling.uid <> $entity_uid
            AND type(anchor) IN ['HAS_SUBTASK', 'HAS_SUBGOAL', 'HAS_SUBHABIT',
                                 'HAS_SUBEVENT', 'HAS_SUBCHOICE',
                                 'HAS_SUBPRINCIPLE', 'HAS_STEP', 'ORGANIZES']
            AND type(r) IN ['HAS_SUBTASK', 'HAS_SUBGOAL', 'HAS_SUBHABIT',
                            'HAS_SUBEVENT', 'HAS_SUBCHOICE', 'HAS_SUBPRINCIPLE',
                            'HAS_STEP', 'ORGANIZES']
            RETURN
                sibling.uid as sibling_uid,
                sibling.title as sibling_title,
                type(r) as hierarchy_type,
                coalesce(r.order, r.sequence) as order
            ORDER BY coalesce(r.order, r.sequence), sibling.title
            """,
            {"entity_uid": entity_uid},
        )
        if result.is_error:
            return Result.fail(result)
        rows: list[SiblingRow] = [
            {
                "sibling_uid": r["sibling_uid"],
                "sibling_title": r["sibling_title"],
                "hierarchy_type": r["hierarchy_type"],
                "order": r["order"],
            }
            for r in result.value or []
        ]
        return Result.ok(rows)

    async def get_cousins(self, entity_uid: EntityUID) -> Result[list[CousinRow]]:
        """Get first-cousin entities (same grandparent, different parent).

        Uses the same forward hierarchy vocabulary as ``get_siblings`` — the
        "not a sibling" exclusion is only correct if both methods agree on what
        a parent edge is.
        """
        result = await self.executor.execute_query(
            """
            MATCH (grandparent)-[gp]->(parent1)-[p1]->(entity:Entity {uid: $entity_uid})
            MATCH (grandparent)-[gp2]->(parent2)-[p2]->(cousin)
            WHERE parent1 <> parent2
            AND cousin.uid <> $entity_uid
            AND all(rel IN [gp, p1, gp2, p2] WHERE type(rel) IN
                ['HAS_SUBTASK', 'HAS_SUBGOAL', 'HAS_SUBHABIT', 'HAS_SUBEVENT',
                 'HAS_SUBCHOICE', 'HAS_SUBPRINCIPLE', 'HAS_STEP', 'ORGANIZES'])
            AND NOT EXISTS {
                MATCH (parent1)-[s]->(cousin)
                WHERE type(s) IN
                    ['HAS_SUBTASK', 'HAS_SUBGOAL', 'HAS_SUBHABIT', 'HAS_SUBEVENT',
                     'HAS_SUBCHOICE', 'HAS_SUBPRINCIPLE', 'HAS_STEP', 'ORGANIZES']
            } // Not a sibling
            RETURN
                cousin.uid as cousin_uid,
                cousin.title as cousin_title,
                grandparent.uid as shared_ancestor_uid,
                grandparent.title as shared_ancestor_title
            ORDER BY cousin.title
            """,
            {"entity_uid": entity_uid},
        )
        if result.is_error:
            return Result.fail(result)
        rows: list[CousinRow] = [
            {
                "cousin_uid": r["cousin_uid"],
                "cousin_title": r["cousin_title"],
                "shared_ancestor_uid": r["shared_ancestor_uid"],
                "shared_ancestor_title": r["shared_ancestor_title"],
            }
            for r in result.value or []
        ]
        return Result.ok(rows)

    async def get_blocking_chain(
        self, entity_uid: EntityUID, user_uid: UserUID | None
    ) -> Result[list[BlockingChainRow]]:
        """Get the transitive blocking chain with depth levels, scoped to the caller.

        Every blocker on a chain, and every node between it and the anchor, is one
        the caller may see (``build_path_audience_clause``): a chain that runs
        through another user's entity, a ``User`` node or a draft is withheld whole.
        ``blocks_count`` counts only the blocked nodes the caller may see, so the
        figure names nothing the chain withholds. With no user only published
        shared content survives.
        """
        from adapters.persistence.neo4j.query.cypher import build_path_audience_clause

        on_path, params = build_path_audience_clause("nodes(path)[..-1]")
        blocked_seen, _ = build_path_audience_clause("[blocked]")
        result = await self.executor.execute_query(
            f"""
            MATCH path = (blocker)-[:BLOCKS*1..10]->(entity:Entity {{uid: $uid}})
            WHERE {on_path}
            WITH entity, blocker, path, length(path) as depth
            RETURN
                blocker.uid as uid,
                blocker.title as title,
                blocker.status as status,
                labels(blocker)[0] as entity_type,
                depth,
                COUNT {{
                    (blocker)-[:BLOCKS]->(blocked)
                    WHERE blocked = entity OR {blocked_seen}
                }} as blocks_count
            ORDER BY depth DESC
            """,
            {"uid": entity_uid, "user_uid": user_uid, **params},
        )
        if result.is_error:
            return Result.fail(result)
        rows: list[BlockingChainRow] = [
            {
                "uid": r["uid"],
                "title": r["title"],
                "status": r["status"],
                "entity_type": r["entity_type"],
                "depth": r["depth"],
                "blocks_count": r["blocks_count"],
            }
            for r in result.value or []
        ]
        return Result.ok(rows)

    async def get_alternatives_comparison(
        self, entity_uid: EntityUID, user_uid: UserUID | None
    ) -> Result[list[Neo4jProperties]]:
        """Get alternative entities with side-by-side comparison data.

        ALTERNATIVE_TO is symmetric, so the match is undirected and each entity
        sees the other as an alternative. The three comparison criteria are not
        symmetric, though: the create route authors them to describe the edge's
        END node, so they are only projected when the viewer is the edge's start
        node. Viewed from an end nobody authored criteria for, the grid says
        "N/A".

        One row per alternative. A pairing can be backed by two edges — the
        create route's ``MERGE`` is directed, so asserting the same pair from
        the far side adds a mirror rather than updating the original. Both edges
        match undirected, which would render the same alternative twice, once
        blank. Ordering by the describing edge and keeping the first collapses
        that, and gives each side the criteria authored about the other when
        both were authored.

        Each alternative is one the caller may see (``build_path_audience_clause``):
        the caller's own entity or published shared content — never another user's
        entity, a ``User`` node or a draft. With no user only published shared
        content survives.
        """
        from adapters.persistence.neo4j.query.cypher import build_path_audience_clause

        seen, params = build_path_audience_clause("[alternative]")
        return await self.executor.execute_query(
            f"""
            MATCH (entity:Entity {{uid: $uid}})-[rel:ALTERNATIVE_TO]-(alternative)
            WHERE {seen}
            WITH alternative, rel, startNode(rel).uid = $uid AS describes_alternative
            ORDER BY describes_alternative DESC
            WITH alternative,
                 head(collect({{rel: rel, describes: describes_alternative}})) AS chosen
            RETURN
                alternative.uid as uid,
                alternative.title as title,
                alternative.description as description,
                alternative.status as status,
                alternative.priority as priority,
                labels(alternative)[0] as entity_type,
                chosen.rel.comparison_criteria as comparison_criteria,
                chosen.rel.tradeoffs as tradeoffs,
                CASE WHEN chosen.describes THEN chosen.rel.timeframe END as timeframe,
                CASE WHEN chosen.describes THEN chosen.rel.difficulty END as difficulty,
                CASE WHEN chosen.describes THEN chosen.rel.resources END as resources
            """,
            {"uid": entity_uid, "user_uid": user_uid, **params},
        )

    async def get_relationship_graph(
        self,
        entity_uid: EntityUID,
        type_filter: str,
        depth: int,
        user_uid: UserUID | None,
    ) -> Result[list[RelationshipGraphRow]]:
        """Get the relationship graph in Vis.js Network format, scoped to the caller.

        Every node on a returned path past the center is one the caller may see
        (``build_path_audience_clause``) — the end node and each intermediate, which
        the edge list names by uid. A path through another user's entity, a ``User``
        node or a draft is withheld whole, whatever ``type_filter`` names. With no
        user only published shared content survives.
        """
        from adapters.persistence.neo4j.query.cypher import build_path_audience_clause

        on_path, params = build_path_audience_clause("nodes(path)[1..]")
        result = await self.executor.execute_query(
            f"""
            MATCH path = (center:Entity {{uid: $uid}})-[r:{type_filter}*1..{depth}]-(related)
            WHERE {on_path}
            WITH center, r, related, length(path) as depth_level
            RETURN DISTINCT
                center.uid as center_uid,
                center.title as center_title,
                labels(center)[0] as center_type,
                center.entity_type as center_entity_type,
                center.status as center_status,
                related.uid as related_uid,
                related.title as related_title,
                labels(related)[0] as related_type,
                related.entity_type as related_entity_type,
                related.status as related_status,
                [rel in r | {{
                    type: type(rel),
                    from: startNode(rel).uid,
                    to: endNode(rel).uid
                }}] as relationships,
                depth_level
            """,
            {"uid": entity_uid, "user_uid": user_uid, **params},
        )
        if result.is_error:
            return Result.fail(result)
        rows: list[RelationshipGraphRow] = [
            {
                "center_uid": r["center_uid"],
                "center_title": r["center_title"],
                "center_type": r["center_type"],
                "center_entity_type": r["center_entity_type"],
                "center_status": r["center_status"],
                "related_uid": r["related_uid"],
                "related_title": r["related_title"],
                "related_type": r["related_type"],
                "related_entity_type": r["related_entity_type"],
                "related_status": r["related_status"],
                "relationships": r["relationships"],
                "depth_level": r["depth_level"],
            }
            for r in result.value or []
        ]
        return Result.ok(rows)

    # ========================================================================
    # Validation Methods (5)
    # ========================================================================

    async def check_entity_exists(
        self,
        entity_uid: str,
        entity_types: Collection[EntityType] | None = None,
    ) -> Result[list[Neo4jProperties]]:
        """Count one entity — the anchor of a read — as present or not.

        ``entity_types`` narrows what counts as present: an entity whose
        ``entity_type`` is outside the set counts 0, like an absent one, so the
        caller cannot tell the two apart. ``None`` counts any entity. The aggregate always yields one
        row, so a missing entity is a count of 0, not an empty result.
        """
        return await self.executor.execute_query(
            """
            MATCH (entity:Entity {uid: $entity_uid})
            WHERE $entity_types IS NULL OR entity.entity_type IN $entity_types
            RETURN count(entity) as entity_count
            """,
            {
                "entity_uid": entity_uid,
                "entity_types": (
                    None if entity_types is None else sorted(t.value for t in entity_types)
                ),
            },
        )

    async def check_entities_exist(
        self,
        source_uid: str,
        target_uid: str,
    ) -> Result[list[Neo4jProperties]]:
        """Count each endpoint on its own, so the caller can name which one is missing.

        OPTIONAL on both: two plain MATCHes yield no row when either endpoint is
        absent, zeroing BOTH counts — a missing target would read as a missing
        source.
        """
        # :Entity throughout this validation block — lateral-relationship
        # endpoints are always entities.
        return await self.executor.execute_query(
            """
            OPTIONAL MATCH (source:Entity {uid: $source_uid})
            OPTIONAL MATCH (target:Entity {uid: $target_uid})
            RETURN count(source) as source_count, count(target) as target_count
            """,
            {"source_uid": source_uid, "target_uid": target_uid},
        )

    async def check_same_parent(
        self, source_uid: str, target_uid: str
    ) -> Result[list[Neo4jProperties]]:
        """Verify entities share the same parent."""
        return await self.executor.execute_query(
            """
            MATCH (parent)-[]->(source:Entity {uid: $source_uid})
            MATCH (parent)-[]->(target:Entity {uid: $target_uid})
            RETURN count(parent) as shared_parent_count
            """,
            {"source_uid": source_uid, "target_uid": target_uid},
        )

    async def check_same_depth(
        self, source_uid: str, target_uid: str
    ) -> Result[list[Neo4jProperties]]:
        """Verify entities are at the same hierarchical depth."""
        return await self.executor.execute_query(
            """
            MATCH path1 = (root)-[*]->(source:Entity {uid: $source_uid})
            WHERE NOT ()-[]->(root)
            WITH length(path1) as source_depth
            MATCH path2 = (root2)-[*]->(target:Entity {uid: $target_uid})
            WHERE NOT ()-[]->(root2)
            WITH source_depth, length(path2) as target_depth
            RETURN source_depth, target_depth
            LIMIT 1
            """,
            {"source_uid": source_uid, "target_uid": target_uid},
        )

    async def check_no_cycles(
        self,
        source_uid: str,
        target_uid: str,
        relationship_type: RelationshipName,
    ) -> Result[list[Neo4jProperties]]:
        """Check that creating this relationship won't create a circular dependency."""
        return await self.executor.execute_query(
            f"""
            MATCH (target:Entity {{uid: $target_uid}})-[:{relationship_type}*1..10]->(source:Entity {{uid: $source_uid}})
            RETURN count(*) as cycle_count
            """,
            {"source_uid": source_uid, "target_uid": target_uid},
        )


class NotificationBackend:
    """
    Backend for Notification nodes in Neo4j.

    Notifications are infrastructure, not domain entities — they use raw Cypher
    without BaseService/UniversalNeo4jBackend. This backend encapsulates all
    notification Cypher queries, keeping NotificationService free of inline queries.

    Graph pattern: (User)-[:HAS_NOTIFICATION]->(Notification)
    """

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self.executor = executor

    async def create_notification(
        self,
        params: Neo4jProperties,
    ) -> Result[list[Neo4jProperties]]:
        """Create a notification node and link to user via HAS_NOTIFICATION."""
        query = """
        MATCH (u:User {uid: $user_uid})
        CREATE (n:Notification {
            uid: $uid,
            user_uid: $user_uid,
            notification_type: $notification_type,
            title: $title,
            message: $message,
            source_uid: $source_uid,
            source_type: $source_type,
            read: false,
            created_at: datetime($now)
        })
        CREATE (u)-[:HAS_NOTIFICATION]->(n)
        RETURN n.uid as uid
        """
        return await self.executor.execute_query(query, params)

    async def get_unread_count(self, user_uid: UserUID) -> Result[list[Neo4jProperties]]:
        """Get count of unread notifications for a user."""
        query = """
        MATCH (u:User {uid: $user_uid})-[:HAS_NOTIFICATION]->(n:Notification {read: false})
        RETURN count(n) as count
        """
        return await self.executor.execute_query(query, {"user_uid": user_uid})

    async def get_notifications(
        self, user_uid: UserUID, limit: int, include_read: bool = True
    ) -> Result[list[NotificationRow]]:
        """Get notifications for a user, unread first."""
        read_filter = "" if include_read else "AND n.read = false"
        query = f"""
        MATCH (u:User {{uid: $user_uid}})-[:HAS_NOTIFICATION]->(n:Notification)
        WHERE n.user_uid = $user_uid {read_filter}
        RETURN n.uid as uid,
               n.notification_type as notification_type,
               n.title as title,
               n.message as message,
               n.source_uid as source_uid,
               n.source_type as source_type,
               n.read as read,
               n.created_at as created_at
        ORDER BY n.read ASC, datetime(n.created_at) DESC
        LIMIT $limit
        """
        result = await self.executor.execute_query(query, {"user_uid": user_uid, "limit": limit})
        if result.is_error:
            return Result.fail(result)
        rows: list[NotificationRow] = [
            cast("NotificationRow", dict(record)) for record in (result.value or [])
        ]
        return Result.ok(rows)

    async def mark_read(
        self, notification_uid: str, user_uid: UserUID
    ) -> Result[list[Neo4jProperties]]:
        """Mark a single notification as read."""
        query = """
        MATCH (u:User {uid: $user_uid})-[:HAS_NOTIFICATION]->(n:Notification {uid: $notification_uid})
        SET n.read = true
        RETURN n.uid as uid
        """
        return await self.executor.execute_query(
            query, {"user_uid": user_uid, "notification_uid": notification_uid}
        )

    async def mark_all_read(self, user_uid: UserUID) -> Result[list[Neo4jProperties]]:
        """Mark all notifications as read for a user."""
        query = """
        MATCH (u:User {uid: $user_uid})-[:HAS_NOTIFICATION]->(n:Notification {read: false})
        SET n.read = true
        RETURN count(n) as count
        """
        return await self.executor.execute_query(query, {"user_uid": user_uid})


class ReviewQueueBackend:
    """
    Backend for ReviewRequest node CRUD.

    ReviewRequest is a lightweight workflow marker — not an Entity subclass,
    not managed by UniversalNeo4jBackend. Uses raw Cypher via executor.

    See: /docs/architecture/REPORT_ARCHITECTURE.md
    """

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self.executor = executor

    #: The request row every read answers (``r`` bound to the :ReviewRequest).
    _REQUEST_ROW = """
            r.uid AS uid, r.user_uid AS user_uid, r.status AS status,
            r.time_period AS time_period, r.domains AS domains, r.message AS message,
            toString(r.created_at) AS created_at
    """

    async def create_review_request(
        self,
        user_uid: str,
        uid: str,
        time_period: str,
        domains: list[str],
        message: str,
        now: str,
    ) -> Result[list[Neo4jProperties]]:
        """Open a pending ReviewRequest for the user, unless they hold one already.

        The user node's write lock is taken before the pending request is looked for,
        so two requests sent at once open one between them. No row when the user
        does not exist.
        """
        requested = RelationshipName.REQUESTED.value
        return await self.executor.execute_query(
            f"""
            MATCH (u:User {{uid: $user_uid}})
            SET u.uid = u.uid
            WITH u
            OPTIONAL MATCH (u)-[:{requested}]->(held:ReviewRequest {{status: 'pending'}})
            WITH u, count(held) = 0 AS opens
            FOREACH (_ IN CASE WHEN opens THEN [1] ELSE [] END |
                CREATE (n:ReviewRequest {{
                    uid: $uid,
                    user_uid: $user_uid,
                    time_period: $time_period,
                    domains: $domains,
                    message: $message,
                    status: 'pending',
                    created_at: datetime($now)
                }})
                CREATE (u)-[:{requested}]->(n)
            )
            WITH u, opens
            MATCH (u)-[:{requested}]->(r:ReviewRequest {{status: 'pending'}})
            WITH r, opens ORDER BY datetime(r.created_at) ASC LIMIT 1
            RETURN {self._REQUEST_ROW}, opens AS created
            """,
            {
                "user_uid": user_uid,
                "uid": uid,
                "time_period": time_period,
                "domains": domains,
                "message": message,
                "now": now,
            },
        )

    async def get_pending_request(self, user_uid: str) -> Result[list[Neo4jProperties]]:
        """The user's pending ReviewRequest (the oldest, should there be two)."""
        return await self.executor.execute_query(
            f"""
            MATCH (:User {{uid: $user_uid}})-[:{RelationshipName.REQUESTED.value}]->
                  (r:ReviewRequest {{status: 'pending'}})
            WITH r ORDER BY datetime(r.created_at) ASC LIMIT 1
            RETURN {self._REQUEST_ROW}
            """,
            {"user_uid": user_uid},
        )

    async def is_pending_for(self, uid: str, user_uid: str) -> Result[bool]:
        """Whether the user made the ReviewRequest ``uid`` and it is still pending."""
        result = await self.executor.execute_query(
            f"""
            MATCH (:User {{uid: $user_uid}})-[:{RelationshipName.REQUESTED.value}]->
                  (r:ReviewRequest {{uid: $uid, status: 'pending'}})
            RETURN count(r) > 0 AS pending
            """,
            {"uid": uid, "user_uid": user_uid},
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        return Result.ok(bool(rows and rows[0].get("pending")))

    async def answer_review_request(
        self, uid: str, user_uid: str, report_uid: str, now: str
    ) -> Result[bool]:
        """Close the user's pending ReviewRequest with the ActivityReport that answers it.

        The request's lock is taken before its status is read, so of two reviews
        answering it at once only one closes it; the other answers False.
        """
        result = await self.executor.execute_query(
            f"""
            MATCH (:User {{uid: $user_uid}})-[:{RelationshipName.REQUESTED.value}]->
                  (r:ReviewRequest {{uid: $uid}})
            SET r.uid = r.uid
            WITH r WHERE r.status = 'pending'
            MATCH (report:ActivityReport {{uid: $report_uid}})
            SET r.status = 'answered', r.answered_at = datetime($now)
            CREATE (r)-[:{RelationshipName.ANSWERED_BY.value}]->(report)
            RETURN count(r) AS answered
            """,
            {"uid": uid, "user_uid": user_uid, "report_uid": report_uid, "now": now},
        )
        if result.is_error:
            return Result.fail(result)
        rows = result.value or []
        return Result.ok(bool(rows and rows[0].get("answered")))

    async def get_pending_reviews(self, limit: int = 20) -> Result[list[Neo4jProperties]]:
        """Get pending review requests with user context, ordered by created_at ASC."""
        return await self.executor.execute_query(
            f"""
            MATCH (u:User)-[:{RelationshipName.REQUESTED.value}]->(r:ReviewRequest {{status: 'pending'}})
            RETURN r.uid AS uid, r.user_uid AS user_uid, r.time_period AS time_period,
                   r.domains AS domains, r.message AS message,
                   toString(r.created_at) AS created_at,
                   u.title AS username
            ORDER BY datetime(r.created_at) ASC
            LIMIT $limit
            """,
            {"limit": limit},
        )
