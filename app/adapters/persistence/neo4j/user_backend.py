"""
User Backend - Dedicated Identity Management
============================================

Specialized backend for User entity persistence and retrieval.

**Architectural Rationale (November 4, 2025):**

User is NOT an activity domain - it's the foundation/identity layer that all domains reference.

Unlike activity domains (Task, Goal, Habit), User:
- Is created via factory functions (create_user)
- Delegates rich state to UserContext (not stored in User itself)
- Focuses on identity persistence, not activity CRUD

Therefore, User uses a dedicated backend instead of UniversalNeo4jBackend:
- UniversalNeo4jBackend → Activity domains (requires DomainModelProtocol)
- UserBackend → Identity/foundation (User-specific operations)

This is similar to how Reports uses a specialized approach (meta-service, not domain).

See Also:
- CLAUDE.md §2.11 Domain Architecture Categories
- /docs/architecture/UNIFIED_USER_ARCHITECTURE.md
- /docs/USER_MODEL_ARCHITECTURE.md
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from neo4j import AsyncDriver
from neo4j.exceptions import ClientError, ConstraintError

from adapters.persistence.neo4j._dual_track_checkin_store import atomic_append_checkin
from adapters.persistence.neo4j._learning_state_mixin import (
    LOCK_LEARNER,
    to_mastered_write_rows,
)
from adapters.persistence.neo4j.neo4j_mapper import (
    from_neo4j_node,
    to_neo4j_node,
    to_neo4j_patch,
)
from adapters.persistence.neo4j.query.cypher.crud_queries import build_content_subtree_delete
from adapters.persistence.neo4j.session_runner import Neo4jSessionRunner
from adapters.persistence.neo4j.user_context_queries import FOCUS_KINDS, FocusKind
from core.models.enums.curriculum_enums import EnrollmentStatus
from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.models.type_hints import FilterValue, UserUID
from core.models.user import User, UserPreferences
from core.ports.query_types import FocusState, MasteredWriteRow
from core.utils.error_boundary import safe_backend_operation
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import now_utc
from core.utils.uid_generator import UIDGenerator

logger = get_logger(__name__)

# Append-only User properties, written EXCLUSIVELY by the atomic check-in appends
# (`atomic_append_dual_track_checkin` / `atomic_append_knowledge_checkin`, ADR-030).
# `create_user`, the one write that serializes the whole model, leaves them out; the
# first append creates the property.
_APPEND_ONLY_FIELDS: frozenset[str] = frozenset({"dual_track_checkins", "knowledge_checkins"})


# The server's answer when a statement reaches for a node another transaction deleted
# while this one waited on its lock.
_ENTITY_NOT_FOUND = "Neo.ClientError.Statement.EntityNotFound"


def _focus_state_read(label: NeoLabel) -> str:
    """The clauses that end every focus statement: ``t``'s standing with ``u``'s focus.

    Reads the thing's status, whether a focus may hold it, and the thing the user's
    focus edge of this label reaches while that thing's status is one a focus may
    hold. After a write in the same statement it reads what that write left.
    """
    return f"""OPTIONAL MATCH (u)-[:{RelationshipName.FOCUSES_ON.value}]->(f:{label.value})
        WHERE f.status IN $statuses
        RETURN t.uid AS uid, t.status AS status, t.status IN $statuses AS eligible,
               f.uid AS focus_uid, f.title AS focus_title
        LIMIT 1"""


def _focus_kind(entity_type: EntityType) -> Result[FocusKind]:
    """The kind of thing a focus edge may reach, or a validation error for any other."""
    kind = FOCUS_KINDS.get(entity_type)
    if kind is None:
        return Result.fail(
            Errors.validation(
                f"A focus is a task or a goal, not a {entity_type.value}", field="entity_type"
            )
        )
    return Result.ok(kind)


class UserBackend(Neo4jSessionRunner):
    """
    Dedicated backend for User identity management.

    Focuses on identity operations:
    - User creation (identity establishment)
    - User retrieval (by UID, username, email)
    - User updates (profile changes, preferences)
    - User deletion (account removal)

    Does NOT handle:
    - Activity domain CRUD (handled by domain-specific backends)
    - Rich context building (handled by UserService → UserContext)
    - Statistical aggregation (handled by ProfileHubData)

    Error boundary: every public method is wrapped in @safe_backend_operation,
    which converts Neo4j exceptions to Result.fail(Errors.database(...)).
    """

    def __init__(self, driver: AsyncDriver) -> None:
        """
        Initialize User backend.

        Args:
            driver: Neo4j async driver
        """
        self.driver = driver
        self.label = "User"
        self.logger = logger

    # ========================================================================
    # PRIVATE HELPERS
    # ========================================================================

    async def _get_user_by(self, prop: str, value: str) -> Result[User | None]:
        """
        Fetch a single user matching one node property.

        THE shared body of the get_user_by_{uid,username,email} triple.
        ``prop`` is a backend-internal literal ("uid" / "title" / "email"),
        never caller input — injection-safe. Exceptions propagate to the
        caller's @safe_backend_operation decorator.
        """
        query = f"""
        MATCH (u:{self.label} {{{prop}: $value}})
        RETURN u
        """

        record = await self._run_single(query, {"value": value})

        if not record:
            return Result.ok(None)
        return Result.ok(from_neo4j_node(dict(record["u"]), User))

    async def _merge_user_edge(
        self,
        user_uid: UserUID,
        target_uid: str,
        rel_type: str,
        set_clause: str,
        params: dict[str, Any],
        target_label: str = "Entity",
    ) -> bool:
        """
        MERGE a ``(User)-[rel_type]->(target)`` edge and apply a SET clause.

        THE shared body of the unconditional user-edge writers (ENROLLED_IN /
        INTERESTED_IN / BOOKMARKED). The two learning-state writers author their
        own queries: MASTERED must also retire the IN_PROGRESS edge, and
        IN_PROGRESS must not be written over an existing MASTERED. ``rel_type``,
        ``set_clause`` and ``target_label`` are backend-internal literals
        (injection-safe); every value inside ``set_clause`` is parameterized.

        Returns True when the edge was merged, False when a MATCH found no
        user/target node — callers translate False into their own error
        surface. Exceptions propagate to the caller's @safe_backend_operation
        decorator.
        """
        query = f"""
        MATCH (u:User {{uid: $user_uid}})
        MATCH (t:{target_label} {{uid: $target_uid}})
        MERGE (u)-[r:{rel_type}]->(t)
        SET {set_clause}
        RETURN r
        """

        record = await self._run_single(
            query, {"user_uid": user_uid, "target_uid": target_uid, **params}
        )

        return record is not None

    # ========================================================================
    # IDENTITY OPERATIONS - UserOperations Protocol
    # ========================================================================

    @safe_backend_operation("create_user")
    async def create_user(self, user: User) -> Result[User]:
        """
        Create a new user identity.

        A username or email another account holds is refused by its uniqueness
        constraint, and answered as a validation error naming that field — the
        same answer sign-up gives when its own lookup finds the name taken.

        Args:
            user: User domain model (frozen dataclass)

        Returns:
            Result[User]: Created user or error
        """
        # Convert User to Neo4j properties. Append-only fields are managed solely
        # via atomic_append_dual_track_checkin, never seeded by a whole-model write.
        user_dict = {
            k: v for k, v in to_neo4j_node(user, User).items() if k not in _APPEND_ONLY_FIELDS
        }

        query = f"""
        CREATE (u:{self.label})
        SET u = $properties
        RETURN u
        """

        try:
            record = await self._run_single(query, {"properties": user_dict})
        except ConstraintError as e:
            return await self._taken(user, e)

        if not record:
            return Result.fail(
                Errors.database(operation="create_user", message="Failed to create user node")
            )

        # Convert back to User domain model
        created_user = from_neo4j_node(dict(record["u"]), User)
        self.logger.info(f"Created user identity: {created_user.uid}")
        return Result.ok(created_user)

    @safe_backend_operation("get_user_by_uid")
    async def get_user_by_uid(self, user_uid: UserUID) -> Result[User | None]:
        """
        Get user by UID.

        Args:
            user_uid: User's unique identifier

        Returns:
            Result[User | None]: User if found, None otherwise
        """
        return await self._get_user_by("uid", user_uid)

    async def _taken(self, user: User, refusal: ConstraintError) -> Result[User]:
        """The field another account holds, as sign-up names it — or the refusal itself."""
        for field, prop, value, message in (
            ("username", "title", user.title, "This username is unavailable"),
            ("email", "email", user.email, "An account with this email already exists"),
        ):
            holder = await self._get_user_by(prop, value) if value else None
            if holder is not None and holder.is_ok and holder.value is not None:
                return Result.fail(Errors.validation(message=message, field=field))
        return Result.fail(Errors.database(operation="create_user", message=str(refusal)))

    @safe_backend_operation("get_user_by_username")
    async def get_user_by_username(self, username: str) -> Result[User | None]:
        """
        Get user by username.

        The User model stores the username in ``title`` (``create_user``:
        a generated uid, ``title=username``; the admin API's user rows answer
        ``username`` from ``user.title``). Matching a ``username`` node property here
        found nothing for any sign-up-created account — that property never
        existed outside one legacy admin node (migrated 2026-06-12).

        Args:
            username: Username to search for

        Returns:
            Result[User | None]: User if found, None otherwise
        """
        return await self._get_user_by("title", username)

    @safe_backend_operation("get_user_by_email")
    async def get_user_by_email(self, email: str) -> Result[User | None]:
        """
        Get user by email address.

        Used by graph-native authentication for login.

        Args:
            email: Email address to search for

        Returns:
            Result[User | None]: User if found, None otherwise
        """
        return await self._get_user_by("email", email)

    @safe_backend_operation("rewrite_preferences_under_lock")
    async def rewrite_preferences_under_lock(
        self,
        user_uid: UserUID,
        plan: Callable[[UserPreferences], UserPreferences],
        *,
        active_at: datetime,
    ) -> Result[User | None]:
        """Rewrite a user's preferences from the preferences read under the node's lock.

        Lock, read, plan and write are one explicit transaction. Its first statement
        writes a sentinel, which takes the node's write-lock before the read, so two
        saves for one user serialize and the later one plans from what the earlier one
        wrote. The write sets ``preferences`` and the ``last_active_at`` stamp alone: a
        field another writer changed meanwhile (the password hash, the role,
        ``is_active``, the display name) keeps the value that writer gave it.

        Both are serialized by ``to_neo4j_patch``, the rule ``create_user`` stores
        them through, so a rewrite stores the shape every reader already parses. An
        exception raised by ``plan`` rolls the transaction back, sentinel included.

        Args:
            user_uid: The user whose preferences change.
            plan: Pure: the stored preferences → the preferences to store.
            active_at: The ``last_active_at`` stamp the save writes beside them.

        Returns:
            The user as written, or ``None`` when no user has ``user_uid``.
        """
        lock_query = f"""
        MATCH (u:{self.label} {{uid: $uid}})
        SET u.`_pref_lock` = $lock_token
        RETURN u
        """
        write_query = f"""
        MATCH (u:{self.label} {{uid: $uid}})
        SET u += $updates
        REMOVE u.`_pref_lock`
        RETURN u
        """
        async with (
            self.driver.session() as session,
            await session.begin_transaction() as tx,
        ):
            locked = await (
                await tx.run(lock_query, {"uid": user_uid, "lock_token": uuid4().hex})
            ).single()
            if locked is None:
                await tx.rollback()
                return Result.ok(None)
            current = from_neo4j_node(dict(locked["u"]), User)
            updates = to_neo4j_patch(
                {"preferences": plan(current.preferences), "last_active_at": active_at},
                User,
                uid=user_uid,
            )
            written = await (
                await tx.run(write_query, {"uid": user_uid, "updates": updates})
            ).single()
            if written is None:
                # The node was locked above, so it cannot have gone; a write that
                # returned no row still proves nothing was written, and must not
                # commit the sentinel.
                await tx.rollback()
                return Result.ok(None)
        return Result.ok(from_neo4j_node(dict(written["u"]), User))

    @safe_backend_operation("reactivate_user")
    async def reactivate_user(self, user_uid: UserUID) -> Result[User | None]:
        """Set the account's ``is_active`` back to true, and nothing else.

        Deactivation is ``SessionBackend.deactivate_user_and_revoke_sessions``;
        reactivation revokes nothing, so it is the one property.

        Returns:
            The user as written, or ``None`` when no user has ``user_uid``.
        """
        query = f"""
        MATCH (u:{self.label} {{uid: $uid}})
        SET u.is_active = true
        RETURN u
        """
        record = await self._run_single(query, {"uid": user_uid})
        if not record:
            return Result.ok(None)
        return Result.ok(from_neo4j_node(dict(record["u"]), User))

    @safe_backend_operation("set_display_name")
    async def set_display_name(self, user_uid: UserUID, display_name: str) -> Result[User | None]:
        """Set the account's ``display_name``, and nothing else.

        The caller has trimmed and checked the name. No other property is written,
        so a field another writer changes meanwhile keeps that writer's value.

        Returns:
            The user as written, or ``None`` when no user has ``user_uid``.
        """
        query = f"""
        MATCH (u:{self.label} {{uid: $uid}})
        SET u.display_name = $display_name
        RETURN u
        """
        record = await self._run_single(query, {"uid": user_uid, "display_name": display_name})
        if not record:
            return Result.ok(None)
        return Result.ok(from_neo4j_node(dict(record["u"]), User))

    @safe_backend_operation("atomic_append_dual_track_checkin")
    async def atomic_append_dual_track_checkin(
        self,
        user_uid: UserUID,
        snapshot: dict[str, Any],
        history_limit: int,
        dimension: str,
    ) -> Result[bool]:
        """Atomically append a user-level dual-track check-in snapshot (ADR-030).

        Node-lock-serialized so two near-simultaneous check-ins for the SAME user
        can't lose a snapshot (the read-modify-write of the JSON ``dual_track_checkins``
        log runs under a Neo4j node write-lock). User-level dims are keyed by
        ``dimension`` (productivity/engagement/decision_quality) within the
        ``dict[str, list[dict]]`` log on the ``:User`` node — concurrent appends to
        different dimensions are still serialized on the same node, both retained.

        Backend: ``_dual_track_checkin_store.atomic_append_checkin`` (dimension-keyed).

        Args:
            user_uid: User UID.
            snapshot: ``DualTrackResult.to_checkin_snapshot`` dict.
            history_limit: Max snapshots retained per dimension (oldest dropped).
            dimension: ``DualTrackDimension`` value the snapshot belongs to.

        Returns:
            Result[bool]: True if appended, NotFound if the user does not exist.
        """
        appended = await atomic_append_checkin(
            self.driver,
            label=self.label,
            uid=user_uid,
            snapshot=snapshot,
            history_limit=history_limit,
            dimension=dimension,
        )
        if not appended:
            return Result.fail(Errors.not_found(resource="User", identifier=user_uid))
        return Result.ok(True)

    @safe_backend_operation("atomic_append_knowledge_checkin")
    async def atomic_append_knowledge_checkin(
        self,
        user_uid: UserUID,
        snapshot: dict[str, Any],
        history_limit: int,
        ku_uid: str,
    ) -> Result[bool]:
        """Atomically append a Knowledge dual-track check-in snapshot (ADR-030).

        The Knowledge dimension is per-(user, Ku). A Ku is SHARED/public curriculum,
        so its mastery check-ins live on the ``:User`` node keyed by ``ku_uid`` within
        the ``knowledge_checkins`` ``dict[str, list[dict]]`` log — a separate property
        from ``dual_track_checkins`` so the open-ended per-Ku keys never collide with
        the three fixed user-level dimensions.

        Node-lock-serialized so two near-simultaneous mastery check-ins for the SAME
        (user, Ku) can't lose a snapshot (the read-modify-write of the JSON log runs
        under a Neo4j node write-lock).

        Backend: ``_dual_track_checkin_store.atomic_append_checkin`` (key=``ku_uid``,
        property=``knowledge_checkins``).

        Args:
            user_uid: User UID.
            snapshot: ``DualTrackResult.to_checkin_snapshot`` dict.
            history_limit: Max snapshots retained per Ku (oldest dropped).
            ku_uid: The Ku the mastery self-rating belongs to.

        Returns:
            Result[bool]: True if appended, NotFound if the user does not exist.
        """
        appended = await atomic_append_checkin(
            self.driver,
            label=self.label,
            uid=user_uid,
            snapshot=snapshot,
            history_limit=history_limit,
            dimension=ku_uid,
            property_name="knowledge_checkins",
        )
        if not appended:
            return Result.fail(Errors.not_found(resource="User", identifier=user_uid))
        return Result.ok(True)

    @safe_backend_operation("delete_user")
    async def delete_user(self, user_uid: UserUID) -> Result[bool]:
        """
        Soft-delete the User node: stamp ``deleted_at``, scrub PII, preserve graph.

        The node + every OWNS-linked entity (UserEntry, Task, Goal, Habit, ...)
        are kept so teachers can still render historical submissions and
        analytics stay intact. Login is blocked via ``is_active=false``, which
        sign-in (``GraphAuthService.sign_in``) and the per-request session check
        (``SessionBackend.validate_session_token``) both refuse, and every live
        session is revoked in the SAME statement — per-request validation
        anchors on the live User's ``is_active``, but sweeping ``is_valid``
        here keeps deletion+logout one commit with no interleaving window.

        For GDPR right-to-erasure (wipe the node + cascade over OWNS), use
        ``hard_delete_user`` instead — admin-gated separate path.

        Args:
            user_uid: UID of user to soft-delete

        Returns:
            Result[bool]: True if the user was marked deleted, False if the
            UID did not match an existing user.
        """
        now_iso = datetime.now(UTC).isoformat()
        query = f"""
        MATCH (u:{self.label} {{uid: $uid}})
        SET u.is_active = false,
            u.deleted_at = datetime($now),
            u.email = null,
            u.display_name = 'Deleted User',
            u.password_hash = ''
        WITH u
        OPTIONAL MATCH (u)-[:HAS_SESSION]->(s:Session)
        WHERE s.is_valid = true
        SET s.is_valid = false
        RETURN count(DISTINCT u) as deleted_count
        """

        record = await self._run_single(
            query,
            {
                "uid": user_uid,
                "now": now_iso,
            },
        )

        deleted = record["deleted_count"] > 0 if record else False

        if deleted:
            self.logger.info(f"Soft-deleted user identity: {user_uid}")
        else:
            self.logger.warning(f"User not found for soft-delete: {user_uid}")

        return Result.ok(deleted)

    @safe_backend_operation("hard_delete_user")
    async def hard_delete_user(self, user_uid: UserUID) -> Result[int]:
        """
        GDPR right-to-erasure: delete the user + every OWNS-linked entity.

        Destroys the User node and cascades through every :OWNS edge, removing
        the user's UserEntry / Task / Goal / Habit / ... nodes as well — each
        with its chunk subtree (a UserEntry's Content and chunks, leaf-first) —
        plus every :Session node, every :ReviewRequest they made and every
        :AuthEvent logged for the account (each carries its uid, email and IP
        address), in the same transaction (an orphaned session carrying the
        erased uid must not outlive the account). An auth event is the
        account's when it is linked to it or carries its email: a failed
        sign-in for an email no account held yet has the email and no uid, and
        nothing joins it to the account once the User node is gone. An account
        that holds no email (a soft-deleted one) has only its linked events to
        take. The account's presence edges go with the User node; the shared
        :Month nodes they pointed at stay.
        Use only when
        compliance requires full erasure — the default account closure path
        is ``delete_user`` (soft-delete, keeps history).

        The service layer MUST gate this on ``UserRole.ADMIN`` before calling;
        the backend does not re-check role (it has no user context).

        Args:
            user_uid: UID of user to erase

        Returns:
            Result[int]: Total nodes deleted (user + every OWNS-linked entity).
            0 when the UID does not match an existing user.
        """
        # Session nodes ride along: DETACH DELETE u alone would orphan them
        # with their user_uid property intact — and a validation query that
        # didn't anchor on the User would keep resolving those tokens after
        # the account is erased. Erasure means the sessions go too.
        # Review requests go too: each carries the user's uid and their own message.
        # So do the account's auth events: uid, email and IP address. The
        # ones matched by email alone are read while the User node still
        # holds it; a null email matches none.
        query = f"""
        MATCH (u:{self.label} {{uid: $uid}})
        OPTIONAL MATCH (u)-[:HAS_SESSION]->(sess:Session)
        OPTIONAL MATCH (u)-[:{RelationshipName.REQUESTED.value}]->(asked:ReviewRequest)
        WITH u, collect(DISTINCT sess) + collect(DISTINCT asked) AS trailing_nodes
        OPTIONAL MATCH (u)-[:{RelationshipName.HAD_AUTH_EVENT.value}]->(logged:AuthEvent)
        WITH u, trailing_nodes, collect(DISTINCT logged) AS logged_nodes
        OPTIONAL MATCH (mailed:AuthEvent)
        WHERE mailed.email = u.email AND NOT mailed IN logged_nodes
        WITH u, trailing_nodes, logged_nodes, collect(DISTINCT mailed) AS mailed_nodes
        WITH u, trailing_nodes + logged_nodes + mailed_nodes AS trailing_nodes
        OPTIONAL MATCH (u)-[:OWNS]->(owned)
        WITH u, trailing_nodes, collect(DISTINCT owned) AS owned_nodes
        WITH u, trailing_nodes, owned_nodes, size(owned_nodes) AS owned_count
        CALL (owned_nodes) {{
            UNWIND owned_nodes AS n
            {build_content_subtree_delete("n")}
        }}
        DETACH DELETE u
        FOREACH (n IN owned_nodes | DETACH DELETE n)
        FOREACH (n IN trailing_nodes | DETACH DELETE n)
        RETURN owned_count + 1 AS deleted_count
        """

        record = await self._run_single(query, {"uid": user_uid})

        deleted_count: int = record["deleted_count"] if record else 0

        if deleted_count > 0:
            self.logger.warning(
                f"Hard-deleted user {user_uid}: {deleted_count} nodes erased "
                f"(user + {deleted_count - 1} owned entities)"
            )
        else:
            self.logger.warning(f"User not found for hard-delete: {user_uid}")

        return Result.ok(deleted_count)

    # ========================================================================
    # LEARNING & PROGRESS TRACKING
    # ========================================================================
    # These methods manage User-Knowledge relationships in the graph

    @safe_backend_operation("record_knowledge_mastery")
    async def record_knowledge_mastery(
        self,
        user_uid: UserUID,
        knowledge_uid: str,
        mastery_score: float,
        practice_count: int = 1,
        confidence_level: float = 0.8,
    ) -> Result[MasteredWriteRow]:
        """
        Record user's mastery of a knowledge unit.

        Creates/updates (User)-[:MASTERED]->(Knowledge) relationship.

        Args:
            user_uid: User UID
            knowledge_uid: Knowledge unit UID
            mastery_score: Mastery level (0.0-1.0)
            practice_count: Number of practice sessions
            confidence_level: Confidence in mastery assessment

        Returns:
            Result[MasteredWriteRow]: the stored score and ``was_mastered`` —
            whether the edge existed before this write, decided by the
            ``MERGE`` under its lock (``_LearningStateMixin.mark_mastered``
            explains), so the publisher's transition flag survives two
            concurrent first writes
        """
        # Not _merge_user_edge: mastering a KU must also retire its IN_PROGRESS
        # edge (the state progression is VIEWED → IN_PROGRESS → MASTERED, and
        # the IN_PROGRESS readers would otherwise keep counting a mastered KU as
        # actively studied). Mirrors UserProgressBackend.record_mastery. The
        # learner is locked first (LOCK_LEARNER), as by every learner-state write.
        record = await self._run_single(
            f"""
            MATCH (u:User {{uid: $user_uid}})
            {LOCK_LEARNER}
            MATCH (t:Entity {{uid: $target_uid}})
            MERGE (u)-[r:MASTERED]->(t)
            ON CREATE SET r.transition = true
            ON MATCH SET r.transition = false
            SET r.mastery_score = $mastery_score,
                r.practice_count = $practice_count,
                r.confidence_level = $confidence_level,
                r.last_practiced = datetime()
            WITH u, t, r, NOT r.transition AS was_mastered
            REMOVE r.transition
            WITH u, t, r, was_mastered
            OPTIONAL MATCH (u)-[ip:IN_PROGRESS]->(t)
            DELETE ip
            RETURN r.mastery_score AS mastery_score, was_mastered
            """,
            {
                "user_uid": user_uid,
                "target_uid": knowledge_uid,
                "mastery_score": mastery_score,
                "practice_count": practice_count,
                "confidence_level": confidence_level,
            },
        )
        if record is None:
            return Result.fail(
                Errors.database(
                    operation="record_knowledge_mastery",
                    message="Failed to create mastery relationship",
                )
            )

        self.logger.info(f"Recorded mastery: {user_uid} → {knowledge_uid} ({mastery_score:.2f})")
        return Result.ok(to_mastered_write_rows([dict(record)])[0])

    @safe_backend_operation("record_knowledge_progress")
    async def record_knowledge_progress(
        self,
        user_uid: UserUID,
        knowledge_uid: str,
        progress: float,
        time_invested_minutes: int = 0,
        difficulty_rating: float | None = None,
    ) -> Result[bool]:
        """
        Record user's progress on a knowledge unit.

        Creates/updates (User)-[:IN_PROGRESS]->(Knowledge) relationship, unless
        the user has already MASTERED it — mastery is the terminal state of the
        VIEWED → IN_PROGRESS → MASTERED progression, so a late progress update
        (e.g. a sub-threshold /api/pathways/progress call on a step whose KUs are
        already mastered) must not demote it back into active study. Skipping is
        success, not failure.

        Args:
            user_uid: User UID
            knowledge_uid: Knowledge unit UID
            progress: Progress value (0.0-1.0)
            time_invested_minutes: Time spent learning (minutes)
            difficulty_rating: User's perceived difficulty (0.0-1.0)

        Returns:
            Result[bool]: Success status
        """
        # Not _merge_user_edge: the write is conditional on the absence of
        # MASTERED, which that shared body cannot express.
        #
        # Property shape matches UserProgressBackend.record_progress (the other
        # IN_PROGRESS writer): started_at is create-only, so coalesce preserves
        # the first one; last_accessed is what every IN_PROGRESS reader sorts on.
        # difficulty_rating coalesces the other way — the param is optional (the
        # pathways progress route omits it), and a bare SET of NULL would REMOVE
        # a rating the other writer stored on the same shared edge.
        record = await self._run_single(
            f"""
            MATCH (u:User {{uid: $user_uid}})
            {LOCK_LEARNER}
            MATCH (t:Entity {{uid: $target_uid}})
            OPTIONAL MATCH (u)-[mastered:MASTERED]->(t)
            FOREACH (_ IN CASE WHEN mastered IS NULL THEN [1] ELSE [] END |
                MERGE (u)-[r:IN_PROGRESS]->(t)
                SET r.progress = $progress,
                    r.started_at = coalesce(r.started_at, datetime()),
                    r.time_invested_minutes =
                        coalesce(r.time_invested_minutes, 0) + $time_invested_minutes,
                    r.difficulty_rating = coalesce($difficulty_rating, r.difficulty_rating),
                    r.last_accessed = datetime()
            )
            RETURN mastered IS NOT NULL AS skipped
            """,
            {
                "user_uid": user_uid,
                "target_uid": knowledge_uid,
                "progress": progress,
                "time_invested_minutes": time_invested_minutes,
                "difficulty_rating": difficulty_rating,
            },
        )
        if record is None:
            return Result.fail(
                Errors.database(
                    operation="record_knowledge_progress",
                    message="Failed to create learning relationship",
                )
            )

        if record["skipped"]:
            self.logger.info(f"Skipped progress (already mastered): {user_uid} → {knowledge_uid}")
        else:
            self.logger.info(f"Recorded progress: {user_uid} → {knowledge_uid} ({progress})")
        return Result.ok(True)

    @safe_backend_operation("get_user_mastery")
    async def get_user_mastery(
        self,
        user_uid: UserUID,
        concept_uid: str,
    ) -> Result[float]:
        """
        Get user's mastery level for a knowledge concept.

        Args:
            user_uid: User UID
            concept_uid: Knowledge unit UID

        Returns:
            Result[float]: Mastery score (0.0-1.0), or 0.0 if not found
        """
        query = """
        MATCH (u:User {uid: $user_uid})-[r:MASTERED]->(k:Entity {uid: $concept_uid})
        RETURN r.mastery_score as mastery_score
        """

        record = await self._run_single(
            query,
            {"user_uid": user_uid, "concept_uid": concept_uid},
        )

        if not record:
            # No mastery recorded means 0.0 mastery
            return Result.ok(0.0)

        mastery_score: float = record["mastery_score"]
        return Result.ok(mastery_score)

    @safe_backend_operation("enroll_in_learning_path")
    async def enroll_in_learning_path(
        self,
        user_uid: UserUID,
        learning_path_uid: str,
        target_completion: str | None = None,
        weekly_time_commitment: int = 300,
        motivation_note: str = "",
    ) -> Result[bool]:
        """
        Enroll user in a learning path.

        Creates (User)-[:ENROLLED_IN]->(LearningPath) relationship.

        Args:
            user_uid: User UID
            learning_path_uid: Learning path UID
            target_completion: Target completion date (ISO format)
            weekly_time_commitment: Minutes per week committed
            motivation_note: User's motivation for enrolling

        Returns:
            Result[bool]: True when this call created the enrollment, False
            when the user was already enrolled (the edge's fields are
            refreshed either way)

        A repeat enroll in a path the learner has completed refreshes the
        commitment fields and keeps the enrollment ``completed``: the
        completion is the progress recount's verdict, and the list card offers
        Enroll on every path.
        """
        # Not _merge_user_edge: the publisher of LearningPathStarted needs to
        # know whether THIS call created the enrollment (a repeat enroll is not
        # a start), and the helper reports existence only. The MERGE sets a
        # marker in its ON CREATE / ON MATCH branch, under its lock, and the
        # statement removes it before returning — the same shape as the
        # MASTERED writers' was_mastered. The learner is locked first
        # (LOCK_LEARNER), as by every learner-state write.
        record = await self._run_single(
            f"""
            MATCH (u:User {{uid: $user_uid}})
            {LOCK_LEARNER}
            MATCH (lp:LearningPath {{uid: $learning_path_uid}})
            MERGE (u)-[r:ENROLLED_IN]->(lp)
            ON CREATE SET r.transition = true
            ON MATCH SET r.transition = false
            SET r.enrolled_at = coalesce(r.enrolled_at, datetime()),
                r.target_completion = $target_completion,
                r.weekly_time_commitment = $weekly_time_commitment,
                r.motivation_note = $motivation_note,
                r.status = CASE WHEN r.status = $completed THEN r.status ELSE $active END
            WITH r, r.transition AS newly_enrolled
            REMOVE r.transition
            RETURN newly_enrolled
            """,
            {
                "user_uid": user_uid,
                "learning_path_uid": learning_path_uid,
                "target_completion": target_completion or now_utc().isoformat(),
                "weekly_time_commitment": weekly_time_commitment,
                "motivation_note": motivation_note,
                "active": EnrollmentStatus.ACTIVE.value,
                "completed": EnrollmentStatus.COMPLETED.value,
            },
        )
        if record is None:
            # MERGE only fails to produce a row when a MATCH found nothing —
            # the LP (or user) doesn't exist, not a database outage.
            return Result.fail(
                Errors.not_found(resource="LearningPath", identifier=learning_path_uid)
            )

        self.logger.info(f"Enrolled user in path: {user_uid} → {learning_path_uid}")
        return Result.ok(bool(record["newly_enrolled"]))

    @safe_backend_operation("complete_learning_path")
    async def complete_learning_path(
        self,
        user_uid: UserUID,
        learning_path_uid: str,
        completion_score: float = 1.0,
        feedback_rating: int | None = None,
    ) -> Result[bool]:
        """
        Mark learning path as completed.

        Updates (User)-[:ENROLLED_IN]->(LearningPath) relationship.

        Args:
            user_uid: User UID
            learning_path_uid: Learning path UID
            completion_score: Final completion score (0.0-1.0)
            feedback_rating: User's rating of the path (1-5)

        Returns:
            Result[bool]: Success status
        """
        query = """
        MATCH (u:User {uid: $user_uid})-[r:ENROLLED_IN]->(lp:LearningPath {uid: $learning_path_uid})
        SET r.status = $completed,
            r.completed_at = datetime(),
            r.completion_score = $completion_score,
            r.feedback_rating = $feedback_rating
        RETURN r
        """

        record = await self._run_single(
            query,
            {
                "user_uid": user_uid,
                "learning_path_uid": learning_path_uid,
                "completion_score": completion_score,
                "feedback_rating": feedback_rating,
                "completed": EnrollmentStatus.COMPLETED.value,
            },
        )

        if not record:
            return Result.fail(
                Errors.not_found(
                    resource="Enrollment",
                    identifier=f"{user_uid} → {learning_path_uid}",
                )
            )

        self.logger.info(f"Completed learning path: {user_uid} → {learning_path_uid}")
        return Result.ok(True)

    @safe_backend_operation("express_interest_in_knowledge")
    async def express_interest_in_knowledge(
        self,
        user_uid: UserUID,
        knowledge_uid: str,
        interest_score: float = 0.8,
        interest_source: str = "discovery",
        priority: str = "medium",
        notes: str = "",
    ) -> Result[bool]:
        """
        Record user's interest in a knowledge unit.

        Creates (User)-[:INTERESTED_IN]->(Knowledge) relationship.

        Args:
            user_uid: User UID
            knowledge_uid: Knowledge unit UID
            interest_score: Interest level (0.0-1.0)
            interest_source: Source of interest (discovery, goal, recommendation, manual)
            priority: Priority level (high, medium, low)
            notes: Optional notes about the interest

        Returns:
            Result[bool]: Success status
        """
        merged = await self._merge_user_edge(
            user_uid,
            knowledge_uid,
            "INTERESTED_IN",
            """r.interest_score = $interest_score,
            r.interest_source = $interest_source,
            r.priority = $priority,
            r.notes = $notes,
            r.expressed_at = datetime()""",
            {
                "interest_score": interest_score,
                "interest_source": interest_source,
                "priority": priority,
                "notes": notes,
            },
        )
        if not merged:
            return Result.fail(
                Errors.database(
                    operation="express_interest_in_knowledge",
                    message="Failed to create interest relationship",
                )
            )

        self.logger.info(f"Expressed interest: {user_uid} → {knowledge_uid} ({interest_score})")
        return Result.ok(True)

    @safe_backend_operation("bookmark_knowledge")
    async def bookmark_knowledge(
        self,
        user_uid: UserUID,
        knowledge_uid: str,
        bookmark_reason: str = "reference",
        tags: list[str] | None = None,
        reminder_date: str | None = None,
    ) -> Result[bool]:
        """
        Bookmark a knowledge unit for later review.

        Creates (User)-[:BOOKMARKED]->(Knowledge) relationship.

        Args:
            user_uid: User UID
            knowledge_uid: Knowledge unit UID
            bookmark_reason: Reason for bookmarking (reference, review_later, important)
            tags: Optional list of tags for categorization
            reminder_date: Optional reminder date (ISO format)

        Returns:
            Result[bool]: Success status
        """
        merged = await self._merge_user_edge(
            user_uid,
            knowledge_uid,
            "BOOKMARKED",
            """r.bookmarked_at = datetime(),
            r.bookmark_reason = $bookmark_reason,
            r.tags = $tags,
            r.reminder_date = $reminder_date""",
            {
                "bookmark_reason": bookmark_reason,
                "tags": tags or [],
                "reminder_date": reminder_date,
            },
        )
        if not merged:
            return Result.fail(
                Errors.database(
                    operation="bookmark_knowledge",
                    message="Failed to create bookmark",
                )
            )

        self.logger.info(f"Bookmarked: {user_uid} → {knowledge_uid}")
        return Result.ok(True)

    # ========================================================================
    # CONVERSATION TRACKING
    # ========================================================================

    @safe_backend_operation("add_conversation_message")
    async def add_conversation_message(
        self,
        user_uid: UserUID,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> Result[bool]:
        """
        Add a message to user's conversation history.

        Creates a ConversationMessage node linked to User.

        Args:
            user_uid: User UID
            role: Message role (user, assistant, system)
            content: Message content
            metadata: Optional metadata

        Returns:
            Result[bool]: Success status
        """
        import json

        message_uid = UIDGenerator.generate_random_uid("msg")
        # Neo4j node properties cannot be maps; serialize metadata as a JSON string.
        metadata_json: str | None = json.dumps(metadata) if metadata else None

        query = """
        MATCH (u:User {uid: $user_uid})
        CREATE (m:ConversationMessage {
            uid: $message_uid,
            role: $role,
            content: $content,
            timestamp: datetime(),
            metadata: $metadata_json
        })
        CREATE (u)-[:HAS_MESSAGE]->(m)
        RETURN m
        """

        record = await self._run_single(
            query,
            {
                "user_uid": user_uid,
                "message_uid": message_uid,
                "role": role,
                "content": content,
                "metadata_json": metadata_json,
            },
        )

        if not record:
            return Result.fail(
                Errors.database(
                    operation="add_conversation_message",
                    message="Failed to create message",
                )
            )

        self.logger.info(f"Added conversation message: {user_uid} ({role})")
        return Result.ok(True)

    # ========================================================================
    # QUERY HELPERS - Additional lookups
    # ========================================================================

    @safe_backend_operation("find_by")
    async def find_by(self, **filters: FilterValue) -> Result[list[User]]:
        """
        Find users by field filters.

        Args:
            **filters: Field filters (e.g., email="test@example.com") — passed
                to the driver as query parameters, so driver primitives only

        Returns:
            Result[list[User]]: Matching users
        """
        # Build WHERE clause from filters
        where_clauses = [f"u.{key} = ${key}" for key in filters]
        where_str = " AND ".join(where_clauses) if where_clauses else "1=1"

        query = f"""
        MATCH (u:{self.label})
        WHERE {where_str}
        RETURN u
        """

        async with self.driver.session() as session:
            result = await session.run(query, filters)
            records = [record async for record in result]

        users = [from_neo4j_node(dict(record["u"]), User) for record in records]
        return Result.ok(users)

    @safe_backend_operation("get_active_learners")
    async def get_active_learners(
        self, since_hours: int = 24, limit: int = 100
    ) -> Result[list[User]]:
        """
        Get users active in learning within time window.

        Args:
            since_hours: Hours to look back
            limit: Maximum users to return

        Returns:
            Result[list[User]]: Active learners
        """
        query = """
        WITH datetime() - duration({hours: $hours}) AS cutoff
        MATCH (u:User)-[r:IN_PROGRESS|MASTERED]->(k:Entity)
        // One IN_PROGRESS edge can carry BOTH stamps — last_accessed
        // (record_knowledge_progress, UserProgressBackend) and last_activity_at
        // (_learning_state_mixin) — and MASTERED carries last_practiced. Each is
        // tested separately: a coalesce would pick the first non-null and hide a
        // newer stamp behind a stale one. NULL comparisons are simply not true.
        WHERE r.last_accessed >= cutoff
           OR r.last_activity_at >= cutoff
           OR r.last_practiced >= cutoff
        WITH DISTINCT u
        RETURN u
        ORDER BY datetime(u.last_active_at) DESC
        LIMIT $limit
        """

        async with self.driver.session() as session:
            result = await session.run(query, {"hours": since_hours, "limit": limit})
            records = [record async for record in result]

        users = [from_neo4j_node(dict(record["u"]), User) for record in records]
        return Result.ok(users)

    # ========================================================================
    # FOCUS — the one task and the one goal the user focuses on
    # ========================================================================

    @safe_backend_operation("move_focus")
    async def move_focus(
        self, user_uid: UserUID, entity_uid: str, entity_type: EntityType, set_at: datetime
    ) -> Result[FocusState | None]:
        """Point the user's ``FOCUSES_ON`` edge of this kind at one of their own things.

        One statement, decided by the write: it takes the user node's exclusive lock
        (``LOCK_LEARNER``: the User node first, then the entity and its edges — the
        order every learner-state write takes), matches the thing through the user's
        ``OWNS`` edge under the kind's label and takes its lock too, so the status
        read next is the status the write is decided by, and — when that status is
        one a focus may hold (``FOCUS_KINDS``) — deletes the user's focus edges to
        every other node of that label and merges this one, stamping ``set_at`` when
        the edge is created. Two moves for one user wait on the one lock, so each
        reads the other's edge and the user is left with one.

        Answers the state the statement leaves, read under the same lock: the thing
        is the focus, or — ``eligible`` false — it is owned but not in such a status
        and nothing was written. ``None`` when nothing of that kind is owned by the
        user under the uid, which is also the answer when the thing is deleted while
        this statement waits for it.
        """
        kind = _focus_kind(entity_type)
        if kind.is_error:
            return Result.fail(kind)
        label, statuses = kind.value
        query = f"""
        MATCH (u:{NeoLabel.USER.value} {{uid: $user_uid}})
        {LOCK_LEARNER}
        MATCH (u)-[:{RelationshipName.OWNS.value}]->(t:{NeoLabel.ENTITY.value}:{label.value} {{uid: $entity_uid}})
        SET t.uid = t.uid
        WITH u, t, t.status IN $statuses AS eligible
        OPTIONAL MATCH (u)-[old:{RelationshipName.FOCUSES_ON.value}]->(other:{label.value})
        WHERE eligible AND other <> t
        DELETE old
        WITH DISTINCT u, t, eligible
        FOREACH (_ IN CASE WHEN eligible THEN [1] ELSE [] END |
            MERGE (u)-[r:{RelationshipName.FOCUSES_ON.value}]->(t)
            ON CREATE SET r.set_at = $set_at
        )
        WITH u, t
        {_focus_state_read(label)}
        """
        return await self._focus_state(
            query,
            {
                "user_uid": user_uid,
                "entity_uid": entity_uid,
                "statuses": list(statuses),
                "set_at": set_at,
            },
        )

    @safe_backend_operation("clear_focus")
    async def clear_focus(
        self, user_uid: UserUID, entity_uid: str, entity_type: EntityType
    ) -> Result[FocusState | None]:
        """Delete the user's ``FOCUSES_ON`` edge to this thing, under the user's lock.

        Only the edge to this uid: a focus that has moved to another thing since the
        page was rendered stays. Answers the state the statement leaves, read under
        the same lock; ``None`` when nothing of that kind is owned by the user under
        the uid.
        """
        kind = _focus_kind(entity_type)
        if kind.is_error:
            return Result.fail(kind)
        label, statuses = kind.value
        query = f"""
        MATCH (u:{NeoLabel.USER.value} {{uid: $user_uid}})
        {LOCK_LEARNER}
        MATCH (u)-[:{RelationshipName.OWNS.value}]->(t:{NeoLabel.ENTITY.value}:{label.value} {{uid: $entity_uid}})
        OPTIONAL MATCH (u)-[r:{RelationshipName.FOCUSES_ON.value}]->(t)
        DELETE r
        WITH DISTINCT u, t
        {_focus_state_read(label)}
        """
        return await self._focus_state(
            query, {"user_uid": user_uid, "entity_uid": entity_uid, "statuses": list(statuses)}
        )

    @safe_backend_operation("get_focus_state")
    async def get_focus_state(
        self, user_uid: UserUID, entity_uid: str, entity_type: EntityType
    ) -> Result[FocusState | None]:
        """Read one of the user's own things and their focus of its kind.

        The thing is matched through the user's ``OWNS`` edge under the kind's label;
        the focus is the thing their ``FOCUSES_ON`` edge of that label reaches, while
        its status is one a focus may hold (``FOCUS_KINDS``) — the rule the context
        reads it by. ``None`` when the uid names nothing of that kind the user owns.
        """
        kind = _focus_kind(entity_type)
        if kind.is_error:
            return Result.fail(kind)
        label, statuses = kind.value
        query = f"""
        MATCH (u:{NeoLabel.USER.value} {{uid: $user_uid}})
              -[:{RelationshipName.OWNS.value}]->(t:{NeoLabel.ENTITY.value}:{label.value} {{uid: $entity_uid}})
        {_focus_state_read(label)}
        """
        return await self._focus_state(
            query, {"user_uid": user_uid, "entity_uid": entity_uid, "statuses": list(statuses)}
        )

    async def _focus_state(
        self,
        query: str,
        params: dict[str, Any],  # boundary: Cypher parameters
    ) -> Result[FocusState | None]:
        """Run a focus statement that ends with ``_focus_state_read`` and shape its row.

        ``None`` for no row, and for a thing deleted under a statement that waited
        for it: the server ends that statement with ``EntityNotFound``, or lets it
        read the deleted node as one with no properties (no ``uid``). Either is the
        same answer — nothing of that kind is the user's under the uid.
        """
        try:
            record = await self._run_single(query, params)
        except ClientError as error:
            if error.code != _ENTITY_NOT_FOUND:
                raise
            return Result.ok(None)
        if record is None or record["uid"] is None:
            return Result.ok(None)
        entity_uid = params["entity_uid"]
        status = record["status"]
        focus_uid = record["focus_uid"]
        is_focus = focus_uid == entity_uid
        elsewhere = focus_uid is not None and not is_focus
        return Result.ok(
            FocusState(
                uid=entity_uid,
                status=None if status is None else str(status),
                eligible=bool(record["eligible"]),
                is_focus=is_focus,
                other_uid=str(focus_uid) if elsewhere else None,
                other_title=str(record["focus_title"]) if elsewhere else None,
            )
        )
