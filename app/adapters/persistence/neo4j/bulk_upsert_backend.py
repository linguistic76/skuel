"""
Bulk Upsert Backend
===================

Bulk node upsert / constraint / delete Cypher for the ingestion pipeline, below
the hexagonal boundary (ADR-044). Relocated from ``core/ingestion/bulk_ingestion.py``
so that all graph writes — and the Cypher that generates them — live in the
adapter layer; the ingestion service orchestrates and calls this backend.

Like ``IngestionWriteBackend`` (its edge-write sibling), this backend uses the
raw ``AsyncDriver``/session API with **exception-based** error flow, because the
ingestion service and batch helpers already handle failures via
``try/except NEO4J_EXCEPTIONS``. It is intentionally STATELESS with respect to the
entity label: the label/base-label are passed per call (sourced from
``ENTITY_CONFIGS`` — trusted, never user input), so a single backend instance
serves every entity type and the per-label "constraints ensured once" bookkeeping
stays in the service.

GRAPH-NATIVE ARCHITECTURE (Pure Cypher — No APOC):
- Connection data becomes graph EDGES, never node properties. Property filtering
  happens in Python (``adapters.persistence.neo4j.batch_preparer.prepare_batch_items``) before
  the Cypher runs.
- Relationship targets are matched (``MATCH``), not merged, so missing targets are
  silently skipped instead of creating stub nodes; the edge is created on a later
  re-ingest once both endpoints exist.

See: core/ports/ingestion_protocols.py (BulkUpsertOperations),
     /docs/decisions/ADR-044-neo4j-committed-architectural-choice.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from adapters.persistence.neo4j.batch_preparer import UnsendableValueError, prepare_batch_items
from adapters.persistence.neo4j.cypher_executor import CypherExecutor, CypherTemplate
from adapters.persistence.neo4j.endpoint_queries import (
    build_reverse_delete,
    build_reverse_exists,
    build_uid_ordered_lock,
)
from adapters.persistence.neo4j.neo4j_mapper import UnknownFieldError, UnstorableValueError
from adapters.persistence.neo4j.timed_driver import neo4j_query_timeout
from core.ingestion.ingestion_types import IngestionResult, RelationshipConfig, UnstorableValue
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.utils.exception_types import NEO4J_EXCEPTIONS
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.timestamp_helpers import now_utc

if TYPE_CHECKING:
    from collections.abc import Mapping

    from neo4j import AsyncDriver, AsyncSession

logger = get_logger("skuel.adapters.bulk_upsert")

# Bulk ingestion gets a 10-minute server-side tx timeout (vs. the 120s default)
# — large vector-bearing entity batches + multi-MERGE relationship transactions
# need headroom but should still be bounded.
_BULK_INGESTION_TIMEOUT_SECONDS: float = 600.0

# Carries MERGE's create signal from the ON CREATE branch to the property write,
# which sits below it rather than inside it: the node's PRIOR status has to be
# read between the MERGE and the write that overwrites it (ADR-087 — the prior
# is read under the node's write-lock, never before the statement). The node
# upsert sets the marker to a token its call draws (``$create_marker``), and a
# node is created by this statement only when it holds that token: a property of
# this name a node already stores is some other value, and reads as a match. A
# second row naming a uid an earlier row of the statement created reads the same
# token, so every row reads that node as created. A match writes the marker too
# (``false``, or the token it already holds): that write is what takes a matched
# node's lock before its status and owners are read. The marker is removed in the
# same transaction and is never committed: the REMOVE takes it off every row's
# node. Named once because Cypher reads an unknown property as null rather than
# erroring, which would silently turn the flag into a constant. (Same device as
# ``IngestionWriteBackend``'s edge-writer marker.)
_CREATE_MARKER = "_ingest_new"


def _label_clause(entity_label: str, base_label: str | None) -> str:
    """Neo4j label clause for MERGE/CREATE, e.g. 'Entity:Task' or just 'Group'."""
    if base_label and base_label != entity_label:
        return f"{base_label}:{entity_label}"
    return entity_label


def _prior_statuses(
    # boundary: raw Neo4j records, one per RETURN column of whichever template
    # ran — the node upsert's ``uid``/``prior_status`` here, a relationship
    # template's ``uid``/``created`` rows elsewhere. Genuinely heterogeneous by
    # construction: ``execute_batch`` is generic over templates, so no TypedDict
    # can name one shape without claiming the others do not reach it.
    rows: list[dict[str, Any]],
) -> dict[str, str | None]:
    """Map ``uid`` → the status each node held BEFORE this upsert wrote to it.

    Reads the node template's rows (see :func:`build_node_upsert_template`).
    Rows without a ``uid`` key are skipped rather than assumed.
    """
    prior: dict[str, str | None] = {}
    for row in rows:
        uid = row.get("uid")
        if uid is None or row.get("refused"):
            continue
        status = row.get("prior_status")
        prior[str(uid)] = None if status is None else str(status)
    return prior


def _refused_uids(
    # boundary: raw Neo4j records — see ``_prior_statuses``.
    rows: list[dict[str, Any]],
) -> tuple[str, ...]:
    """The uids the node template refused to write (see :func:`build_node_upsert_template`)."""
    return tuple(sorted({str(row["uid"]) for row in rows if row.get("uid") and row.get("refused")}))


def _unstorable_by_uid(refusals: list[UnstorableValueError]) -> dict[str, UnstorableValue]:
    """Each refused entity's uid and the value that refused it (``prepare_batch_items``)."""
    return {
        str(refusal.uid): UnstorableValue(
            refusal.field,
            refusal.value,
            refusal.reason,
            names_no_field=isinstance(refusal, UnknownFieldError),
            no_answer_sends=isinstance(refusal, UnsendableValueError),
        )
        for refusal in refusals
    }


def build_node_upsert_template(
    entity_label: str,
    base_label: str | None,
) -> CypherTemplate:
    """
    Build the node-only upsert template (phase 1 of the two-phase ingest).

    Uses pre-filtered ``item._node_props`` for node storage — connection keys
    are excluded in Python (``batch_preparer``) so relationship sources never
    leak onto the node as properties.

    Returns one row per item carrying ``uid`` and the node's **prior status** —
    the status the node held before this ingest overwrote it, read between the
    ``MERGE`` and the property write and therefore under the node's write-lock
    (ADR-087: a status transition is decided BY the write, never before it).
    That prior is what lets the vault door tell a genuine completion from a
    ``--force`` re-ingest of an already-completed file, and a reopen from an
    ordinary edit. ``null`` for a node this batch created — a create has no
    prior status.

    **The write never changes a node's owner.** The node's owners before the
    write — the ``:OWNS`` edges and the ``user_uid`` / ``owner_uid`` properties,
    the three spellings ``get_owner_uids_batch`` reads — are read under the same
    lock, and a node that already has an owner other than the row's own (a
    ``user_uid`` for an Entity, an ``owner_uid`` for a Group, none for shared
    curriculum) takes no write: no property, no ``:OWNS`` edge. The row comes back
    ``refused`` for the caller to report against its file. Doing it in the
    statement, not in a read before it, is what keeps two syncs racing on one uid
    from both deciding the node is theirs. A node nobody owns is written; a node
    this row creates has no prior owner.

    For ``:Entity``-based labels the template also writes the owner edge: every
    row it writes with a ``user_uid`` gets its ``(User)-[:OWNS]->(entity)`` edge
    (property == :OWNS owner, ADR-086). The owner is ``MATCH``ed, not ``MERGE``d,
    so an unknown user is silently skipped — same no-stub semantics as
    relationship targets, made loud by ``_refuse_unknown_owners``. Carve-outs hold
    by construction: file-ingested exercises are ownerless curriculum content
    (the validator forces ``scope: curriculum`` and no ``user_uid``), and
    Group ownership is popped to ``owner_uid`` before this template runs —
    a Group's ``:OWNS`` edge is the single-file door's second statement,
    whose MERGE count fails the file on an unknown owner (ADR-086 § 1 door 5).
    """
    label_clause = _label_clause(entity_label, base_label)
    owns_clause = ""
    if base_label == "Entity":
        owns_clause = """
// Owner edge — user_uid property implies :OWNS (edge props mirror the CRUD
// create door's :OWNS edge shape — ADR-086; timestamps are Python-side ISO
// strings, matching the existing OWNS edge storage format). A refused row has
// another owner and gets no edge.
WITH item, props, n, prior_status, refused
CALL (n, props, refused) {
  WITH n, props.user_uid AS _owner_uid, refused
  WHERE _owner_uid IS NOT NULL AND NOT refused
  MATCH (owner:User {uid: _owner_uid})
  MERGE (owner)-[_owns:OWNS]->(n)
    ON CREATE SET
      _owns.created_at = $owns_timestamp,
      _owns.last_accessed = $owns_timestamp,
      _owns.access_count = 0,
      _owns.is_active = true
}"""
    template_str = f"""
// Bulk node upsert (Pure Cypher - No APOC) — phase 1, edges come later
UNWIND $items AS item
WITH item, item._node_props AS props
MERGE (n:{label_clause} {{uid: item.uid}})
  ON CREATE SET n.{_CREATE_MARKER} = $create_marker
  ON MATCH SET n.{_CREATE_MARKER} =
    CASE WHEN n.{_CREATE_MARKER} = $create_marker THEN $create_marker ELSE false END
// The prior status is read here — after the MERGE takes the node's write-lock,
// before the property write overwrites it (ADR-087). The create/match branches
// therefore live in the FOREACHes below rather than on the MERGE. A created node
// holds only its uid and the marker, so both branches merge `props` onto it; they
// differ in the stamp: created_at for a created node, updated_at for a matched one.
WITH item, props, n, n.status AS prior_status,
     coalesce(n.{_CREATE_MARKER} = $create_marker, false) AS created,
     [_o IN COLLECT {{ MATCH (_prior:User)-[:OWNS]->(n) RETURN _prior.uid }}
            + [n.user_uid, n.owner_uid] WHERE _o IS NOT NULL] AS prior_owners
// The owner gate (docstring): a node someone else owns takes no write. It reads
// the owners alone, never the marker: a node this statement created has none.
WITH item, props, n, prior_status, created,
     any(_o IN prior_owners
        WHERE _o <> coalesce(props.user_uid, props.owner_uid, '')) AS refused
// Two rows may name one uid, and both then read the node as created by this
// statement: the created branch merges, so the second row keeps what the first
// wrote, and the node takes its created_at once. A created node holds both
// stamps, whether or not the row carries one.
FOREACH (_ IN CASE WHEN created AND NOT refused THEN [1] ELSE [] END |
  SET n += props,
      n.created_at = coalesce(props.created_at, n.created_at, toString(datetime())),
      n.updated_at = coalesce(props.updated_at, n.updated_at, datetime()))
FOREACH (_ IN CASE WHEN created OR refused THEN [] ELSE [1] END |
  SET n += props,
      n.updated_at = datetime())
REMOVE n.{_CREATE_MARKER}
{owns_clause}
RETURN item.uid AS uid, prior_status, refused
"""
    return CypherTemplate(
        name=f"{entity_label.lower()}_node_upsert",
        template=template_str,
        description=f"Node-only bulk upsert for {entity_label}",
    )


def _replacing(rel_type: str) -> RelationshipName | None:
    """``rel_type`` as the registry's name when an edge of it takes the place of
    another link between the same two nodes (``RelationshipName.replaces_reverse``)."""
    try:
        name = RelationshipName(rel_type)
    except ValueError:
        return None
    return name if name.replaces_reverse() is not None else None


def build_relationship_template(
    entity_label: str,
    base_label: str | None,
    config: dict[str, RelationshipConfig],
) -> CypherTemplate:
    """
    Build the relationships-only template (phase 2 of the two-phase ingest).

    ``MATCH``es the already-upserted source node, then one ``CALL`` subquery per
    relationship field ``MATCH``es existing targets and ``MERGE``s the edge.
    ``MATCH`` (not ``MERGE``) on targets avoids stub nodes with incomplete labels.
    Running relationships strictly AFTER every node batch (all entity types) means
    same-sync forward references resolve — under incremental sync there is no
    "later re-ingest" for an unchanged file, so edges dropped on first contact
    would otherwise be dropped forever.

    Returns one row per source node: ``uid`` and ``created`` — per field, in
    ``config``'s order, the targets whose edge this write CREATED (MERGE's own
    ``ON CREATE`` signal, carried on a marker that is removed before commit). A
    target whose edge was already there is not in it, so a re-ingest of an unchanged
    file, or a ``--force`` one, creates nothing. Each subquery aggregates, so it
    yields one row whatever its targets match, and a missing target leaves the
    other fields alone.

    A file that names a pair a grounding pass inferred (``inferred``,
    ``KnowledgeGroundingBackend``) makes it the file's link: its inference stamp is
    removed, as the owner's guarded link write does (``build_guarded_link_query``).
    The pair is not created — grounding credited it when it inferred it.

    A field whose edge takes the place of another link between the same two nodes
    (``RelationshipName.replaces_reverse``) deletes that link for each target it
    merges. The statement then opens by taking the write lock of every source and
    target those fields name, across the whole batch, in uid order
    (``build_uid_ordered_lock``) — the order the app's doors take them in.
    A target the file already named at its last ingest (``item.already_named``) is not
    written while that other link is there: the link was written since, by an app door or
    by the other end's file, and the file's older line does not undo it. The condition is
    read under the lock, so a door's write that lands first is seen.

    Fields with ``order_property`` persist the YAML list index onto the edge
    (0-based, refreshed on every ingest so vault reorderings propagate). Fields with
    ``create_properties`` give an edge they create those properties, read from
    ``$create_properties_{index}`` (:func:`relationship_template_params`); an edge
    already there keeps its own. Zero APOC dependency.
    """
    rel_clauses = []
    created_columns = []
    replacing_fields = []

    for index, (field_name, rel_info) in enumerate(config.items()):
        rel_type = rel_info["rel_type"]
        target_label = rel_info["target_label"]
        direction = rel_info.get("direction", "outgoing")  # Default to outgoing
        order_property = rel_info.get("order_property")
        create_set = (
            f", _r += $create_properties_{index}" if rel_info.get("create_properties") else ""
        )
        column = f"_created_{index}"
        created_columns.append(column)

        # Edge direction determines the semantic meaning of the relationship.
        # OUTGOING (n)-[:TYPE]->(target) is the default (prerequisites, enables);
        # INCOMING (n)<-[:TYPE]-(target) points back to n.
        replacing = _replacing(rel_type)
        if direction == "incoming":
            rel_pattern = f"(n)<-[_r:{rel_type}]-(target)"
            source, far = "target", "n"
        else:  # outgoing or bidirectional
            rel_pattern = f"(n)-[_r:{rel_type}]->(target)"
            source, far = "n", "target"
        reverse_delete = unless_moved = ""
        if replacing is not None:
            replacing_fields.append(field_name)
            reverse_delete = f"\n  {build_reverse_delete(replacing, source, far)}"
            unless_moved = (
                f"\n  WHERE NOT (_target_uid IN coalesce(item.already_named.`{field_name}`, [])"
                f" AND {build_reverse_exists(replacing, source, far)})"
            )

        if order_property:
            targets = """  UNWIND range(0, size(_target_uids) - 1) AS _idx
  WITH n, _target_uids[_idx] AS _target_uid, _idx"""
            carried = "target, _r, _idx"
            order_line = f"\n  SET _r.`{order_property}` = _idx"
            heading = f"{field_name} relationships ({direction}, ordered by list index)"
        else:
            targets = "  UNWIND _target_uids AS _target_uid"
            carried = "target, _r"
            order_line = ""
            heading = f"{field_name} relationships ({direction})"
        rel_clauses.append(f"""
// Handle {heading}
CALL (n, item) {{
  WITH n, coalesce(item.`{field_name}`, []) AS _target_uids
{targets}
  MATCH (target:{target_label} {{uid: _target_uid}}){unless_moved}
  MERGE {rel_pattern}
    ON CREATE SET _r.{_CREATE_MARKER} = true{create_set}{reverse_delete}
  WITH {carried}, coalesce(_r.{_CREATE_MARKER}, false) AS _created
  REMOVE _r.{_CREATE_MARKER}
  FOREACH (_ IN CASE WHEN coalesce(_r.inferred, false) THEN [1] ELSE [] END |
    REMOVE _r.inferred, _r.confidence, _r.grounded_at){order_line}
  RETURN collect(CASE WHEN _created THEN target.uid END) AS {column}
}}""")

    label_clause = _label_clause(entity_label, base_label)
    ordered_lock = ""
    if replacing_fields:
        named = "".join(f" + coalesce(_item.`{name}`, [])" for name in replacing_fields)
        lock = build_uid_ordered_lock(
            f"reduce(_uids = [], _item IN $items | _uids + [_item.uid]{named})"
        )
        ordered_lock = f"\n// One lock order for the links that take another's place\n{lock}"
    template_str = f"""
// Bulk relationship creation (Pure Cypher - No APOC) — phase 2, nodes exist{ordered_lock}
UNWIND $items AS item
MATCH (n:{label_clause} {{uid: item.uid}})
{"".join(rel_clauses)}
RETURN n.uid AS uid, [{", ".join(created_columns)}] AS created
"""

    return CypherTemplate(
        name=f"{entity_label.lower()}_relationships",
        template=template_str,
        description=f"Create relationships for {entity_label}",
    )


def relationship_template_params(
    config: dict[str, RelationshipConfig],
) -> dict[str, dict[str, float | str]]:
    """The parameters :func:`build_relationship_template`'s statement reads besides its
    items: each field's ``create_properties``, as ``create_properties_{index}``."""
    return {
        f"create_properties_{index}": dict(rel_info["create_properties"])
        for index, rel_info in enumerate(config.values())
        if rel_info.get("create_properties")
    }


def _created_targets(
    # boundary: raw Neo4j records — the relationship template's ``uid``/``created``
    # rows (see ``_prior_statuses`` for why ``execute_batch`` rows are untyped).
    rows: list[dict[str, Any]],
    fields: list[str],
) -> dict[str, dict[str, tuple[str, ...]]]:
    """``uid`` → field → the targets whose edge the template created, in file order.

    ``created`` lists one entry per field in ``fields``' order (the order the template
    was built in). A field that created nothing is absent, as is a node that created
    nothing. Two rows for one uid (two files naming it) are merged, each target once.
    """
    created: dict[str, dict[str, tuple[str, ...]]] = {}
    for row in rows:
        uid = row.get("uid")
        if uid is None:
            continue
        per_field = created.setdefault(str(uid), {})
        for field_name, targets in zip(fields, row.get("created") or [], strict=True):
            merged = dict.fromkeys([*per_field.get(field_name, ()), *map(str, targets)])
            if merged:
                per_field[field_name] = tuple(merged)
        if not per_field:
            del created[str(uid)]
    return created


class BulkUpsertBackend:
    """Raw-driver bulk node upsert / constraint / delete Cypher (ADR-044).

    Stateless w.r.t. entity label — label/base-label are passed per call, so one
    instance serves all entity types. Implements ``BulkUpsertOperations``.
    """

    def __init__(self, driver: AsyncDriver) -> None:
        self._driver = driver
        self.logger = logger

    async def upsert_nodes(
        self,
        entity_label: str,
        base_label: str | None,
        entities: list[dict[str, Any]],
        relationship_config: dict[str, RelationshipConfig],
        batch_size: int = 500,
        *,
        entity_class: type,
    ) -> Result[IngestionResult]:
        """Node-only upsert (phase 1) — connection fields filtered off the node.

        Refuses the whole batch when an owner it names has no ``:User`` node —
        see :meth:`_refuse_unknown_owners` (ADR-086 door 2 hardening).

        An entity holding a value its field's type cannot read — read as
        ``entity_class``, the class its node is read as — is not written;
        it comes back in ``unstorable_by_uid`` for its file to be reported, and the
        rest of the batch is written.
        """
        template = build_node_upsert_template(entity_label, base_label)
        items, refusals = prepare_batch_items(
            entities, entity_class, rel_config=relationship_config
        )
        unstorable = _unstorable_by_uid(refusals)
        if not items:
            return Result.ok(
                IngestionResult(
                    total_processed=len(entities),
                    nodes_created=0,
                    nodes_updated=0,
                    relationships_created=0,
                    errors=[],
                    unstorable_by_uid=unstorable,
                )
            )

        with neo4j_query_timeout(_BULK_INGESTION_TIMEOUT_SECONDS):
            async with self._driver.session() as session:
                executor = CypherExecutor(session, dict)

                refusal = await self._refuse_unknown_owners(session, base_label, items)
                if refusal is not None:
                    return refusal

                result = await executor.execute_batch(
                    template=template,
                    items=items,
                    batch_size=batch_size,
                    extra_params={
                        "entity_label": entity_label,
                        # OWNS edge ON CREATE timestamp — iso string to match
                        # the CRUD path's edge property format (writer decides
                        # storage type; existing OWNS edges store iso strings).
                        "owns_timestamp": now_utc().isoformat(),
                        # The value a node this call creates holds until the
                        # statement removes it (``_CREATE_MARKER``).
                        "create_marker": uuid4().hex,
                    },
                )

                if result.is_error:
                    return Result.fail(result)

                stats = result.value
                prior_status_by_uid = _prior_statuses(stats.get("rows", []))
                nodes_created = int(stats.get("nodes_created", 0))
                return Result.ok(
                    IngestionResult(
                        total_processed=len(entities),
                        nodes_created=nodes_created,
                        # Every node the statement wrote was either created by
                        # its MERGE or already there. The written nodes are the
                        # keys of the prior-status map — a refused row wrote
                        # nothing, and a uid named twice is one node — so the
                        # ones that already existed are the rest.
                        nodes_updated=len(prior_status_by_uid) - nodes_created,
                        relationships_created=0,
                        errors=[],
                        prior_status_by_uid=prior_status_by_uid,
                        refused_uids=_refused_uids(stats.get("rows", [])),
                        unstorable_by_uid=unstorable,
                    )
                )

    async def _refuse_unknown_owners(
        self,
        session: AsyncSession,
        base_label: str | None,
        # boundary: prepared batch items are genuinely heterogeneous — a uid
        # string, the nested ``_node_props`` map, and one flattened list per
        # connection key. This is the type ``prepare_batch_items`` returns and
        # ``upsert_nodes``/``execute_batch`` already declare; narrowing it here
        # alone would be a cast asserting a shape nothing produces.
        items: list[dict[str, Any]],
    ) -> Result[IngestionResult] | None:
        """Refuse the batch when an owner it names has no ``:User`` node.

        The invariant every write door owes is ``user_uid`` property ==
        ``:OWNS`` owner (ADR-086). The upsert template holds it for a KNOWN
        owner, but its owner ``MATCH`` sits in a row-preserving unit subquery
        *after* the node persists — so an unknown owner used to yield a
        property-only node while the ingest reported success. That orphan is
        invisible to every ``:OWNS``-traversing read (MEGA-QUERY,
        ``get_user_entities``, the GDPR cascade) and the only signal was an
        integration test.

        This is the loud half of the no-stub choice: the door still never
        ``MERGE``s a ``:User`` — it refuses instead of inventing one. The
        batch's owner set is normally a single descriptor-resolved owner, so a
        miss means the whole batch would land orphaned; refusing all of it is
        the honest verdict, and it names the owner so the cause (a deleted
        user, a stale vault descriptor, a mistyped ``SKUEL_DEFAULT_USER_UID``)
        is diagnosable from the error alone.

        Scoped to ``:Entity`` batches keyed on ``_node_props.user_uid`` —
        exactly what the template's owns clause reads, so the check cannot
        drift from the write it guards. Group's ``owner_uid`` is popped before
        this template runs (its owner is checked by the Group door's own edge
        write — the MERGE count, ADR-086 § 1 door 5) and ownerless curriculum
        names no owner at all; both yield an empty owner set and skip the
        query entirely.

        The check is a pre-flight, not a lock: a user deleted between it and the
        upsert still yields the old property-only node. Closing that window
        would mean gating the node write on the owner ``MATCH``, which drops
        the row from the stream instead — a silent under-write, worse than the
        shape it replaces. The residual window is covered where it always was,
        from the other side: the June-2026 repair migration and
        ``tests/integration/test_owner_only_ownership_invariant.py``.

        The refusal is a DATABASE-category error on purpose, matching door 1's
        unknown-owner refusal (``_crud_mixin._create_node``, "owner ... must be
        an existing User"): the ingestion report files VALIDATION-category
        failures under *ignored-with-reason*, and a refused batch is a failure
        the sync must show, not a file it chose to skip.

        Returns:
            A failed Result to return from the caller, or None to proceed.
        """
        if base_label != "Entity":
            return None

        owner_uids = sorted(
            {
                str(owner)
                for item in items
                if (owner := item.get("_node_props", item).get("user_uid"))
            }
        )
        if not owner_uids:
            return None

        # This lookup runs on the raw session, outside CypherExecutor — which is
        # what converts NEO4J_EXCEPTIONS into a Result for the batch write below.
        # Without this guard a driver timeout or disconnect would raise straight
        # out of a method whose signature promises a Result, and ingest_directory
        # branches on ``result.is_ok`` with no try/except around the call. The
        # conversion is also fail-CLOSED by construction: an owner set we could
        # not verify returns a failure, so the batch never runs.
        try:
            result = await session.run(
                f"""
                UNWIND $owner_uids AS owner_uid
                OPTIONAL MATCH (u:{NeoLabel.USER.value} {{uid: owner_uid}})
                WITH owner_uid, u
                WHERE u IS NULL
                RETURN collect(owner_uid) AS missing
                """,
                {"owner_uids": owner_uids},
            )
            record = await result.single()
        except NEO4J_EXCEPTIONS as e:
            self.logger.error(f"Owner pre-flight failed, refusing the batch: {e}")
            return Result.fail(
                Errors.database(
                    "upsert_nodes",
                    f"Could not verify the batch's owner(s) {owner_uids} against the "
                    f"graph ({e}); refusing rather than persisting entities whose "
                    "ownership edge may never be written (ADR-086).",
                )
            )
        missing = list(record["missing"]) if record else []
        if not missing:
            return None

        self.logger.error(
            f"Ingestion refused: {len(missing)} owner(s) named by this batch have no "
            f"User node — {missing}"
        )
        return Result.fail(
            Errors.database(
                "upsert_nodes",
                f"Ingestion refused — owner(s) {missing} have no :User node, so the "
                f"{len(items)} entities in this batch would persist with a user_uid "
                "nobody owns (ADR-086: user_uid property == :OWNS owner). Create the "
                "user, or correct the vault descriptor / SKUEL_DEFAULT_USER_UID that "
                "named it.",
            )
        )

    async def create_relationships(
        self,
        entity_label: str,
        base_label: str | None,
        entities: list[dict[str, Any]],
        relationship_config: dict[str, RelationshipConfig],
        batch_size: int = 500,
        *,
        entity_class: type,
        already_named: Mapping[str, Mapping[str, list[str]]],
    ) -> Result[IngestionResult]:
        """Relationships-only pass (phase 2) — every node batch already ran.

        Runs ``batch_size`` items per transaction. A batch that fails ends the pass:
        the batches before it are committed, so the result carries what they created
        (``created_targets``) with the failure in ``errors`` — the caller credits what
        was written and retries the rest, whose edges the retry then creates.

        ``entities`` are the ones phase 1 wrote. One phase 1 refused as unstorable is
        a caller's mistake, reported in ``errors`` and given no edges. ``already_named``
        is each one's targets of its last ingest, by uid and field
        (:func:`build_relationship_template` says what they decide).
        """
        if not relationship_config:
            return Result.ok(
                IngestionResult(
                    total_processed=len(entities),
                    nodes_created=0,
                    nodes_updated=0,
                    relationships_created=0,
                    errors=[],
                )
            )

        template = build_relationship_template(entity_label, base_label, relationship_config)

        with neo4j_query_timeout(_BULK_INGESTION_TIMEOUT_SECONDS):
            async with self._driver.session() as session:
                executor = CypherExecutor(session, dict)
                items, refusals = prepare_batch_items(
                    entities, entity_class, rel_config=relationship_config
                )
                for item in items:
                    item["already_named"] = already_named.get(str(item["uid"]), {})
                # boundary: the template's uid/created rows (see ``_created_targets``)
                rows: list[dict[str, Any]] = []
                relationships_created = 0
                errors: list[str] = [str(refusal) for refusal in refusals]
                for start in range(0, len(items), batch_size):
                    result = await executor.execute_batch(
                        template=template,
                        items=items[start : start + batch_size],
                        batch_size=batch_size,
                        extra_params={
                            "entity_label": entity_label,
                            **relationship_template_params(relationship_config),
                        },
                    )
                    if result.is_error:
                        errors.append(str(result.expect_error()))
                        break
                    rows.extend(result.value.get("rows", []))
                    relationships_created += result.value.get("relationships_created", 0)

                return Result.ok(
                    IngestionResult(
                        total_processed=len(entities),
                        nodes_created=0,
                        nodes_updated=0,
                        relationships_created=relationships_created,
                        errors=errors,
                        created_targets=_created_targets(rows, list(relationship_config)),
                    )
                )

    async def upsert_with_relationships(
        self,
        entity_label: str,
        base_label: str | None,
        entities: list[dict[str, Any]],
        relationship_config: dict[str, RelationshipConfig],
        batch_size: int = 500,
        *,
        entity_class: type,
        already_named: Mapping[str, Mapping[str, list[str]]],
    ) -> Result[IngestionResult]:
        """Upsert entities, then create their graph edges (two-phase).

        Nodes land before any edge Cypher runs, so references between entities
        of the same call resolve (the single-file door's shape). Directory
        ingest calls the two phases itself so relationships run after EVERY
        type's node batch — see ``core/services/ingestion/batch.py``. A relationship
        pass that failed is reported as ``create_relationships`` reports it: what it
        created, with the failure in ``errors``.
        """
        nodes_result = await self.upsert_nodes(
            entity_label,
            base_label,
            entities,
            relationship_config,
            batch_size,
            entity_class=entity_class,
        )
        if nodes_result.is_error:
            return nodes_result

        # A refused row's node is someone else's, and an unstorable one was never
        # written: neither file's edges are this write's to make.
        refused = set(nodes_result.value.refused_uids) | set(nodes_result.value.unstorable_by_uid)
        written = [entity for entity in entities if str(entity.get("uid")) not in refused]
        rels_result = await self.create_relationships(
            entity_label,
            base_label,
            written,
            relationship_config,
            batch_size,
            entity_class=entity_class,
            already_named=already_named,
        )
        if rels_result.is_error:
            return rels_result

        nodes = nodes_result.value
        return Result.ok(
            IngestionResult(
                total_processed=len(entities),
                nodes_created=nodes.nodes_created,
                nodes_updated=nodes.nodes_updated,
                relationships_created=rels_result.value.relationships_created,
                errors=rels_result.value.errors,
                # The prior statuses belong to phase 1; phase 2 writes only edges.
                prior_status_by_uid=nodes.prior_status_by_uid,
                refused_uids=nodes.refused_uids,
                unstorable_by_uid=nodes.unstorable_by_uid,
                created_targets=rels_result.value.created_targets,
            )
        )
