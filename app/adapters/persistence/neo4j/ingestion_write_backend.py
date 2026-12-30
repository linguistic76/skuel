"""
Ingestion Write Backend
=======================

Entity/edge write Cypher for the ingestion pipeline, below the hexagonal
boundary. Distinct from ``IngestionBackend`` (which tracks ingestion *runs* via
the Result-based executor): this backend performs the actual graph writes/reads
during ingestion and intentionally uses the raw ``AsyncDriver.execute_query``
tuple API with **exception-based** error flow, matching how the ingestion
service and batch helpers already handle failures (try/except NEO4J_EXCEPTIONS).

Relationship types interpolated into queries are typed ``RelationshipName`` —
the enum is the injection-safety guarantee (MyPy rejects raw strings at the call
site). Node labels are still validated against ``ENTITY_CONFIGS`` by the caller —
never user input (the driver requires a ``LiteralString``, hence the pyright ignores).

See: /docs/decisions/ADR-044-neo4j-committed-architectural-choice.md
"""

from __future__ import annotations

from dataclasses import fields
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j.endpoint_queries import (
    NODE_LABELS_BATCH_QUERY,
    OWNER_UIDS_BATCH_QUERY,
    PUBLISHED_UIDS_BATCH_PARAMS,
    PUBLISHED_UIDS_BATCH_QUERY,
    build_reverse_delete,
    build_uid_ordered_lock,
)
from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    log_refusal,
    read_stored_fields,
)
from core.ingestion.ingestion_types import PostWriteRow, PostWriteRows
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityStatus
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.utils import timestamp_helpers
from core.utils.exception_types import NEO4J_EXCEPTIONS
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import is_instant_field, parse_stamp
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from collections.abc import Sequence

    from neo4j import AsyncDriver

    from core.ingestion.ingestion_types import AuthoredEdge
    from core.models.entity import Entity
    from core.models.enums.entity_enums import EntityType
    from core.models.type_hints import Neo4jProperties


# ``completion_date`` is a calendar day: ``substring(toString(…), 0, 10)`` is its
# ``YYYY-MM-DD`` whatever the property's storage type — ISO string or native
# temporal.
_DONE_DAY = "substring(toString(n.completion_date), 0, 10)"


# The day a ``created_at`` instant falls on in ``$zone``, and the ``YYYY-MM-DD``
# digits of an offset-less stamp. A stamp carries an offset when it is a native
# zoned temporal or a string ending in ``Z`` / ``±hh:mm``.
_CREATED_DAY_IN_ZONE = (
    "toString(date(datetime({datetime: datetime(n.created_at), timezone: $zone})))"
)
_CREATED_DIGITS_DAY = "substring(toString(n.created_at), 0, 10)"
_CREATED_HAS_OFFSET = (
    "(valueType(n.created_at) STARTS WITH 'ZONED' "
    "OR toString(n.created_at) =~ '.*(Z|[+-][0-9]{2}:[0-9]{2})$')"
)


def _created_day_cypher() -> str:
    """The calendar day the ``created_at`` instant falls on in ``$zone``, as an ISO date string.

    Read like ``timestamp_helpers.day_of``: a stamp with an offset names its
    instant, and its day is the zone's. An offset-less stamp is read on the
    stored clock (``STORED_INSTANT_CLOCK``): on UTC, the constant's value, it is
    read like any other instant; on the host's zone (``None``) its digits are
    the host's wall clock and its day is its own ``YYYY-MM-DD``.
    """
    if timestamp_helpers.STORED_INSTANT_CLOCK is None:
        return (
            f"CASE WHEN {_CREATED_HAS_OFFSET} THEN {_CREATED_DAY_IN_ZONE} "
            f"ELSE {_CREATED_DIGITS_DAY} END"
        )
    return _CREATED_DAY_IN_ZONE


def task_creation_due_date_cypher() -> str:
    """The task creation rule over a node bound as ``n`` (``Task.with_creation_due_date`` in Cypher).

    The ``created_at`` calendar day, or — on a COMPLETED node only — the
    ``completion_date`` day when that came first. The status guard is what keeps
    an open node with a leftover stamp (the shape the stamp-clear undoes, and it
    runs AFTER this rule in the vault door's pass) off the stale day; a node with
    no status property compares to null and takes the creation day. The result
    is the ISO date string every app writer stores for ``due_date``; ISO date
    strings compare correctly as strings. Every query that embeds it passes
    ``$completed_status`` (``EntityStatus.COMPLETED.value``) and ``$zone`` (the
    IANA name of the zone whose day the creation is on). Shared by the vault
    door's ``apply_task_creation_due_dates`` and
    ``scripts/backfill_task_creation_due_dates.py`` so the live rule and the
    history backfill cannot drift.
    """
    created_day = _created_day_cypher()
    return (
        f"CASE WHEN n.status = $completed_status AND n.completion_date IS NOT NULL "
        f"AND {_DONE_DAY} < {created_day} THEN {_DONE_DAY} ELSE {created_day} END"
    )


# Carries MERGE's create/match signal from the ON CREATE / ON MATCH branches to
# the RETURN, then is removed in the same transaction — it is never committed,
# and must stay that way: ``properties(r)`` is projected wholesale into the JSON
# response of all 9 domains' lateral GET routes, and every lateral type is
# edge-YAML ingestible, so a surviving marker would become part of that contract.
# Named once because Cypher reads an unknown property as null rather than
# erroring, which would silently turn the flag back into a constant.
_CREATE_MARKER = "_merge_created"


class IngestionWriteBackend:
    """Raw-driver Cypher for ingestion entity/edge writes and existence checks."""

    def __init__(self, driver: AsyncDriver) -> None:
        self._driver = driver

    async def ingest_edge(
        self, from_uid: str, to_uid: str, rel_type: RelationshipName, props: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """MERGE a ``rel_type`` edge between two existing nodes; return matched rows.

        An upsert: re-ingesting an edge refreshes its properties rather than
        adding a second one. ``created_at`` in ``props`` is treated as a
        *creation* stamp — applied ``ON CREATE`` only, so re-syncing a vault does
        not overwrite when the edge first appeared. Every other key is refreshed
        on every write. Same shape as the lateral-relationship edge writer.

        The returned ``created`` flag is ``MERGE``'s own signal rather than an
        inference from the data. It used to compare ``r.created_at`` against the
        value the preceding ``SET`` had just written, so it was always ``true``
        and a re-ingested edge reported itself as newly created.

        Empty result means one or both endpoints name no entity — absent, or a
        node that is not an ``:Entity`` (a ``:User``, a ``:Group``). ``rel_type`` is a
        ``RelationshipName`` — the enum type makes the interpolation injection-safe
        (MyPy rejects raw strings at the call site).

        A type that takes the place of another link between the same two nodes
        (``RelationshipName.replaces_reverse``) deletes that link as it merges its
        own, after taking both nodes' write locks in uid order
        (``build_uid_ordered_lock``) — the order the app's doors take them in.
        """
        # The stamp is applied ON CREATE, so it must not also ride along in the
        # map re-applied on every write — `+=` would undo the guarantee.
        refreshed = {key: value for key, value in props.items() if key != "created_at"}

        # Both ends are bound to :Entity. An Edge file joins two entities, and
        # every edge that records who owns, sees or belongs to something has a
        # :User or a :Group end — so binding both ends refuses that whole family
        # without naming one of its types, and a refused end matches nothing,
        # exactly as a missing one does.
        if rel_type.replaces_reverse() is None:
            ordered_lock = ""
        else:
            ordered_lock = build_uid_ordered_lock("[$from_uid, $to_uid]")
        query = f"""
        {ordered_lock}
        MATCH (a:{NeoLabel.ENTITY.value} {{uid: $from_uid}})
        MATCH (b:{NeoLabel.ENTITY.value} {{uid: $to_uid}})
        MERGE (a)-[r:{rel_type}]->(b)
          ON CREATE SET r.created_at = $created_at, r.{_CREATE_MARKER} = true
          ON MATCH SET r.{_CREATE_MARKER} = false
        WITH a, b, r, r.{_CREATE_MARKER} AS created
        SET r += $props
        REMOVE r.{_CREATE_MARKER}
        {build_reverse_delete(rel_type, "a", "b")}
        RETURN a.uid AS from_uid, b.uid AS to_uid, type(r) AS rel_type, created
        """
        records, _, _ = await self._driver.execute_query(  # pyright: ignore[reportArgumentType, reportCallIssue]
            query,
            from_uid=from_uid,
            to_uid=to_uid,
            props=refreshed,
            created_at=props.get("created_at"),
        )
        return list(records)

    async def get_node_labels_batch(self, uids: list[str]) -> Result[dict[str, list[str]]]:
        """uid -> labels for each uid that names a node; the link-edge guard's kind read.

        Result-shaped, unlike this backend's writes, because the guard it serves
        (``core/services/mixins/link_edge_guard.py``) decides fail-closed on a
        failed read rather than raising. The Cypher is shared with the domain
        backends (``endpoint_queries``).
        """
        try:
            records, _, _ = await self._driver.execute_query(NODE_LABELS_BATCH_QUERY, uids=uids)
        except NEO4J_EXCEPTIONS as e:
            return Result.fail(Errors.database("get_node_labels_batch", str(e)))
        return Result.ok({str(r["uid"]): list(r["labels"]) for r in records})

    async def get_owner_uids_batch(self, uids: list[str]) -> Result[dict[str, list[str]]]:
        """uid -> owning user uids for each OWNED node; the link-edge guard's owner read.

        All three spellings of ownership are read (``endpoint_queries``); a node
        nobody owns is absent. Result-shaped for the reason ``get_node_labels_batch`` is.
        """
        try:
            records, _, _ = await self._driver.execute_query(OWNER_UIDS_BATCH_QUERY, uids=uids)
        except NEO4J_EXCEPTIONS as e:
            return Result.fail(Errors.database("get_owner_uids_batch", str(e)))
        return Result.ok({str(r["uid"]): list(r["owners"]) for r in records})

    async def get_published_uids_batch(self, uids: list[str]) -> Result[frozenset[str]]:
        """The uids that name a published node; the link-edge guard's publication read.

        Published is ``build_publication_clause`` (``endpoint_queries``); a uid that
        names no node or names a draft is absent. Result-shaped for the reason
        ``get_node_labels_batch`` is.
        """
        try:
            records, _, _ = await self._driver.execute_query(
                PUBLISHED_UIDS_BATCH_QUERY, uids=uids, **PUBLISHED_UIDS_BATCH_PARAMS
            )
        except NEO4J_EXCEPTIONS as e:
            return Result.fail(Errors.database("get_published_uids_batch", str(e)))
        return Result.ok(frozenset(str(r["uid"]) for r in records))

    async def get_user_roles_batch(self, uids: list[str]) -> Result[dict[str, str]]:
        """uid -> role for each uid that names a ``:User``; the exercise-teacher read.

        A uid that names no user is absent. A user with no role reads as an empty
        string, which no role check admits. Result-shaped for the reason
        ``get_node_labels_batch`` is.
        """
        try:
            records, _, _ = await self._driver.execute_query(
                """
                UNWIND $uids AS uid
                MATCH (u:User {uid: uid})
                RETURN u.uid AS uid, coalesce(u.role, '') AS role
                """,
                uids=uids,
            )
        except NEO4J_EXCEPTIONS as e:
            return Result.fail(Errors.database("get_user_roles_batch", str(e)))
        return Result.ok({str(r["uid"]): str(r["role"]) for r in records})

    async def create_group_ownership(self, owner_uid: str, group_uid: str) -> int:
        """MERGE the (User)-[:OWNS]->(Group) edge; return how many edges the
        statement touched (ADR-053, ADR-086 § 1 door 5).

        Both nodes are ``MATCH``ed, never invented, so an owner with no
        ``:User`` node (or a Group that never persisted) yields 0 — the
        caller's signal to fail the file rather than report a property-only
        Group that no ``:OWNS`` traversal can reach.
        """
        records, _, _ = await self._driver.execute_query(
            """
            MATCH (u:User {uid: $owner_uid})
            MATCH (g:Group {uid: $group_uid})
            MERGE (u)-[:OWNS]->(g)
            RETURN count(*) AS edges
            """,
            owner_uid=owner_uid,
            group_uid=group_uid,
        )
        return int(records[0]["edges"]) if records else 0

    async def find_existing_uids_for_label(self, label: NeoLabel, uids: list[str]) -> list[str]:
        """Return the subset of ``uids`` that exist as ``:label`` nodes.

        ``label`` is derived from ENTITY_CONFIGS (trusted), not user input.
        """
        records, _, _ = await self._driver.execute_query(  # pyright: ignore[reportArgumentType, reportCallIssue]
            f"UNWIND $uids AS uid MATCH (n:{label} {{uid: uid}}) RETURN n.uid AS uid",
            uids=list(uids),
        )
        return [r["uid"] for r in records]

    async def resolve_path_suffixes(
        self, suffixes: list[str], root_prefix: str | None
    ) -> list[dict[str, Any]]:
        """Resolve vault note path suffixes to entity uids via IngestionMetadata.

        The tracker stores canonical absolute paths, so a link target like
        ``/0design/delmad.md`` resolves with ``ENDS WITH``. ``root_prefix``
        scopes matches to one vault (a personal MOC must not resolve into the
        content vault on a shared basename). Edge-file rows (``edge:``-prefixed
        uid slot) are excluded — they map to relationships, not nodes.

        May return multiple rows per suffix (same basename in two folders);
        the caller picks a deterministic winner.
        """
        records, _, _ = await self._driver.execute_query(
            """
            UNWIND $suffixes AS suffix
            MATCH (s:IngestionMetadata)
            WHERE s.file_path ENDS WITH suffix
              AND ($root_prefix IS NULL OR s.file_path STARTS WITH $root_prefix)
              AND NOT s.entity_uid STARTS WITH 'edge:'
            RETURN suffix, s.entity_uid AS entity_uid, s.file_path AS file_path
            """,
            suffixes=list(suffixes),
            root_prefix=root_prefix,
        )
        return [dict(r) for r in records]

    async def refresh_moc_organizes(
        self, source_uid: str, target_uids: list[str], protected_target_uids: list[str]
    ) -> int:
        """Make ``target_uids`` (in order) the source's outgoing ORGANIZES edges.

        The one write of the MOC edge pass: stale edges (targets no longer
        linked in the body) are deleted, surviving/new edges are MERGEd, and
        ``order`` is refreshed from list position (0-based — same contract as
        the rel-config ``order_property`` machinery). An empty ``target_uids``
        drops every non-protected outgoing ORGANIZES edge (an emptied MOC
        body). Targets that don't exist as :Entity nodes are silently skipped
        by the MATCH — the caller decides whether unresolved links warrant
        warnings.

        ``protected_target_uids`` — edges to these targets are spared from the
        stale-delete: a file can author ORGANIZES through BOTH the
        ``organizes:`` frontmatter field (rel-config) and ``moc: true`` body
        links; the MOC refresh must not erase the frontmatter-authored set.
        An edge that an Edge file authors (its tracker row names it) is spared
        too: that file draws it once, and only its own deletion takes it away.

        Returns the number of body-link ORGANIZES edges now present.
        """
        records, _, _ = await self._driver.execute_query(
            """
            MATCH (n:Entity {uid: $source_uid})
            OPTIONAL MATCH (row:IngestionMetadata)
            WHERE row.entity_uid STARTS WITH $edge_file_prefix
            WITH n, collect(row.entity_uid) AS edge_files
            OPTIONAL MATCH (n)-[stale:ORGANIZES]->(t:Entity)
            WHERE NOT t.uid IN $target_uids AND NOT t.uid IN $protected_uids
              AND NOT $edge_file_prefix + t.uid IN edge_files
            DELETE stale
            WITH DISTINCT n
            UNWIND range(0, size($target_uids) - 1) AS idx
            MATCH (target:Entity {uid: $target_uids[idx]})
            MERGE (n)-[r:ORGANIZES]->(target)
            SET r.order = idx
            RETURN count(r) AS edges
            """,
            source_uid=source_uid,
            target_uids=list(target_uids),
            protected_uids=list(protected_target_uids),
            # An Edge file's row names its edge ``edge:{from}|{type}|{to}``.
            edge_file_prefix=f"edge:{source_uid}|{RelationshipName.ORGANIZES.value}|",
        )
        return int(records[0]["edges"]) if records else 0

    async def delete_authored_edges(self, source_uid: str, edges: Sequence[AuthoredEdge]) -> int:
        """Delete exactly ``edges`` from/to the source node; return the count deleted.

        The one write of the frontmatter retraction pass. Each edge is matched
        by its type, its direction relative to the source, and its target uid,
        so an edge of the same type to any other target — or one an app door
        wrote to a target the file still declares — cannot be reached. The type
        arrives as a ``RelationshipName`` and is compared as a parameter
        (``type(r) = edge.rel_type``), never interpolated. The target is any
        node — an ``:Entity``, or the ``:User`` an exercise's ``teacher`` names.
        A missing edge simply matches nothing.
        """
        if not edges:
            return 0
        records, _, _ = await self._driver.execute_query(
            """
            UNWIND $edges AS edge
            MATCH (s:Entity {uid: $source_uid})-[r]-(t)
            WHERE t.uid = edge.target_uid
              AND type(r) = edge.rel_type
              AND (
                (edge.direction = 'outgoing' AND startNode(r) = s)
                OR (edge.direction = 'incoming' AND endNode(r) = s)
              )
            DELETE r
            RETURN count(*) AS deleted
            """,
            source_uid=source_uid,
            edges=[
                {
                    "rel_type": edge.rel_type.value,
                    "direction": edge.direction,
                    "target_uid": edge.target_uid,
                }
                for edge in edges
            ],
        )
        return int(records[0]["deleted"]) if records else 0

    async def clear_completion_stamps(self, field_name: str, uids: list[str]) -> int:
        """REMOVE ``field_name`` from each named entity; return how many were cleared.

        The vault door's stamp-clear (ADR-087): an entity the door leaves NOT
        completed must not keep a completion stamp behind, because the invariant
        the stamp carries is "non-null exactly when the entity is completed" — a
        stranded ``completion_date`` reads to every consumer as a task that is
        still done. Two shapes reach here: a file edited ``status: completed`` →
        ``status: in_progress``, and a file authored open beside a leftover
        ``completion_date:`` line, which strands a stamp on its very first
        ingest with no transition to be seen.

        **Conditional on the entity still being uncompleted.** The caller decided
        this entity is not completed from the prior status the upsert read plus
        what the file declares, but the write happens later — at end-of-sync for
        the directory door, which is a wide window — and an app writer may have
        completed the entity in between, stamping it through the guarded write.
        An unconditional ``REMOVE`` would delete that fresh stamp and leave a
        completed entity with none, which is the exact state this whole contract
        exists to prevent. So the condition travels to the write: only an entity
        that is *not currently completed* loses its stamp, which makes the clear
        a no-op precisely when the caller's verdict has been overtaken.

        ``coalesce`` matters — a status property that is ABSENT is one of the
        shapes this clears (a file whose ``status:`` line is empty writes null,
        and ``SET n += props`` deletes the property), and a bare
        ``n.status <> $completed`` would evaluate to null there and skip exactly
        the row it must clear.

        ``field_name`` is a value of ``core.services.completion_stamp.COMPLETION_FIELDS``
        (enum-keyed, trusted — never user input), which is what makes the
        interpolation safe; the driver requires a ``LiteralString``, hence the
        ignores. An entity whose stamp is already absent matches nothing and is
        not an error.
        """
        if not uids:
            return 0
        records, _, _ = await self._driver.execute_query(  # pyright: ignore[reportArgumentType, reportCallIssue]
            f"""
            UNWIND $uids AS uid
            MATCH (n:Entity {{uid: uid}})
            WHERE coalesce(n.status, '') <> $completed_status
              AND n.{field_name} IS NOT NULL
            REMOVE n.{field_name}
            RETURN count(n) AS cleared
            """,
            uids=list(uids),
            completed_status=EntityStatus.COMPLETED.value,
        )
        return int(records[0]["cleared"]) if records else 0

    async def apply_task_creation_due_dates(self, uids: list[str]) -> int:
        """SET the creation-rule ``due_date`` on each named undated Task; return how many.

        The vault door's copy of ``Task.with_creation_due_date``: a task created
        with neither ``due_date`` nor ``scheduled_date`` is due the day it is
        created — the ``created_at`` day, or, on a completed task, an earlier
        ``completion_date`` (a historical ``✅`` line was lived on the day it
        was done; an open task's leftover stamp is not consulted). The bulk upsert
        never builds a ``Task``, so the rule the service create primitive applies
        on the entity is applied here on the node, by the same expression the
        history backfill writes (``task_creation_due_date_cypher``). The creation
        day is the current zone's — the vault owner's, under the sync's zone
        scope.

        **The guard is the selector.** The caller names every Task uid the batch
        persisted — creates and re-syncs alike — and the ``IS NULL`` guards pick
        the rows: a dated node is a no-op, an undated one (a new file authored
        without dates, or a re-sync that dropped its last date line) is dated on
        its creation day. The write happens later than the upsert — at
        end-of-sync for the directory door — so a task an app writer dated in
        between is a no-op too. A node with no ``created_at`` has no day to
        derive and is left alone.

        The interpolated ``task_creation_due_date_cypher()`` is Cypher
        *structure* — an expression over ``n``'s own properties, code-owned, no
        request data reaches it — which is what makes it safe where a value must
        be a driver parameter (the ``uids`` are).
        """
        if not uids:
            return 0
        rule = task_creation_due_date_cypher()
        records, _, _ = await self._driver.execute_query(  # pyright: ignore[reportArgumentType, reportCallIssue]
            f"""
            UNWIND $uids AS uid
            MATCH (n:{NeoLabel.TASK.value} {{uid: uid}})
            WHERE n.due_date IS NULL AND n.scheduled_date IS NULL
              AND n.created_at IS NOT NULL
            SET n.due_date = {rule} // noqa: CYP003 - a code-owned expression over the node's own properties (task_creation_due_date_cypher), not a value; see docstring
            RETURN count(n) AS dated
            """,
            uids=list(uids),
            completed_status=EntityStatus.COMPLETED.value,
            zone=str(current_zone()),
        )
        return int(records[0]["dated"]) if records else 0

    async def read_post_write_rows[R: PostWriteRow](
        self, entity_type: EntityType, row_class: type[R], uids: list[str]
    ) -> Result[PostWriteRows[R]]:
        """Read each named entity as ``row_class``: the fields one of the door's events reads.

        The post-write read the ingest door's completion and reopen events are built
        from (ADR-087). The upsert MERGES properties, so what a file declares is only
        part of what the node ends up holding — a file that changes nothing but
        ``status`` leaves the stored due date and elapsed duration standing, and an
        event built from the file fragment alone would report neither.

        The row's field names are the projection (``row_class`` is one of the rows in
        ``core.ingestion.ingestion_types`` — code-owned, never user input, which is
        what makes the interpolation safe; the driver requires a ``LiteralString``,
        hence the ignores). Each is read as the field of that name on
        ``entity_type``'s model (``_post_write_row``). A node one of those fields
        refuses, or one with no ``user_uid``, has no row and is named in
        ``unread_uids``; the others are read. A uid with no node is in neither, and a
        uid named twice is read once.
        """
        if not uids:
            return Result.ok(PostWriteRows({}))
        projection = ", ".join(f".{row_field.name}" for row_field in fields(row_class))
        try:
            records, _, _ = await self._driver.execute_query(  # pyright: ignore[reportArgumentType, reportCallIssue]
                f"""
                UNWIND $uids AS uid
                MATCH (n:Entity {{uid: uid}})
                RETURN uid, n{{{projection}}} AS props
                """,
                uids=list(dict.fromkeys(uids)),
            )
        except NEO4J_EXCEPTIONS as e:
            return Result.fail(Errors.database("read_post_write_rows", str(e)))
        model_class = ENTITY_TYPE_CLASS_MAP[entity_type]
        rows: dict[str, R] = {}
        unread: list[str] = []
        for record in records:
            uid = str(record["uid"])
            try:
                rows[uid] = _post_write_row(row_class, model_class, {**record["props"], "uid": uid})
            except UnreadableStoredValueError:
                unread.append(uid)
        return Result.ok(PostWriteRows(rows, tuple(unread)))


def _post_write_row[R: PostWriteRow](
    row_class: type[R],
    model_class: type[Entity],
    props: Neo4jProperties,
) -> R:
    """One projected node as ``row_class``, each field read as ``model_class`` declares it.

    A property the node does not hold is ``None`` in the row, where the model takes
    its default. ``user_uid`` is required.

    The mapper decides whether a value is readable. Where a readable value is text in
    a date field, the row holds the day the event is announced on:

    - a moment field that holds a calendar day (a date-only string, the form the
      vault door stores an authored day in) is that day, where the model reads its
      midnight on the stored clock; text of a day's length that names no day
      (``2026W10T10``) is no stamp, as ``parse_stamp`` reads it;
    - a day field that holds longer text is the day its first ten characters name,
      or no day when they name none, where the model reads the moment and takes its
      day (``2026-03-01T24:00:00`` is March 1 here and March 2 there).

    Raises:
        UnreadableStoredValueError: a value its field's type refuses, or no
            ``user_uid``; logged at ERROR.
    """
    names = [row_field.name for row_field in fields(row_class)]
    stored = read_stored_fields(props, model_class, names)
    if "user_uid" not in stored:
        refusal = UnreadableStoredValueError(
            model_class, props.get("uid"), "user_uid", None, "is absent, and the row requires it"
        )
        log_refusal(refusal)
        raise refusal
    # boundary: one value per row field, each read as its own field's type
    values: dict[str, Any] = {name: stored.get(name) for name in names}
    for name in names:
        stored_text = props.get(name)
        if not isinstance(stored_text, str):
            continue
        if is_instant_field(model_class, name):
            stamp = parse_stamp(stored_text)
            if not isinstance(stamp, datetime):
                values[name] = stamp
        elif isinstance(values[name], date):
            values[name] = _leading_day(stored_text)
    return row_class(**values)


def _leading_day(text: str) -> date | None:
    """The day the first ten characters of ``text`` name, or ``None`` when they name none."""
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None
