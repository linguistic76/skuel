"""
Ingestion Backend
==================

Backend for ingestion audit trail and incremental state tracking.
Does NOT extend UniversalNeo4jBackend — takes a Neo4jQueryExecutor directly.

Migrates 12 execute_query calls:
- IngestionHistoryService (7 calls → 7 methods)
- IngestionTracker (5 calls → 5 methods)

See: /docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j.endpoint_queries import (
    NODE_LABELS_BATCH_QUERY,
    OWNER_UIDS_BATCH_QUERY,
)
from adapters.persistence.neo4j.query.cypher.crud_queries import build_content_subtree_delete
from core.ingestion.ingestion_types import IngestionHistoryEntry
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.models.type_hints import UserUID
from core.ports.query_types import EntityContentRow, RenameIdentityRow
from core.utils.error_boundary import safe_backend_operation
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import parse_stamp

if TYPE_CHECKING:
    from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor


def _metadata_map(raw: object) -> dict[str, Any] | None:  # boundary: stored JSON map
    """A node's ``metadata`` JSON as a map — ``{}`` when it has none, ``None`` when unreadable."""
    if raw is None:
        return {}
    try:
        parsed = json.loads(str(raw))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


class IngestionBackend:
    """Backend for ingestion persistence operations."""

    def __init__(self, executor: Neo4jQueryExecutor) -> None:
        self._executor = executor

    # ========================================================================
    # HISTORY — IngestionHistory node CRUD
    # ========================================================================

    async def ensure_history_constraints(self) -> Result[list[dict[str, Any]]]:
        """Create unique constraint on IngestionHistory.operation_id."""
        return await self._executor.execute_query(
            """
            CREATE CONSTRAINT IF NOT EXISTS
            FOR (ih:IngestionHistory)
            REQUIRE ih.operation_id IS UNIQUE
            """
        )

    async def create_history_entry(self, params: dict[str, Any]) -> Result[list[dict[str, Any]]]:
        """Create an IngestionHistory node."""
        return await self._executor.execute_query(
            """
            CREATE (ih:IngestionHistory {
                operation_id: $operation_id,
                operation_type: $operation_type,
                started_at: datetime($started_at),
                status: 'in_progress',
                user_uid: $user_uid,
                source_path: $source_path
            })
            RETURN ih.operation_id AS operation_id
            """,
            params,
        )

    async def update_history_entry(self, params: dict[str, Any]) -> Result[list[dict[str, Any]]]:
        """Update an IngestionHistory node with completion stats."""
        return await self._executor.execute_query(
            """
            MATCH (ih:IngestionHistory {operation_id: $operation_id})
            SET ih.completed_at = datetime($completed_at),
                ih.status = $status,
                ih.total_files = $total_files,
                ih.successful = $successful,
                ih.failed = $failed,
                ih.nodes_created = $nodes_created,
                ih.nodes_updated = $nodes_updated,
                ih.relationships_created = $relationships_created,
                ih.duration_seconds = $duration_seconds
            """,
            params,
        )

    async def create_error_nodes(
        self, operation_id: str, errors: list[dict[str, Any]]
    ) -> Result[list[dict[str, Any]]]:
        """Create IngestionError nodes linked to an IngestionHistory entry."""
        return await self._executor.execute_query(
            """
            MATCH (ih:IngestionHistory {operation_id: $operation_id})
            UNWIND $errors AS error
            CREATE (e:IngestionError {
                file: error.file,
                error: error.error,
                stage: error.stage,
                error_type: error.error_type,
                entity_type: error.entity_type,
                suggestion: error.suggestion
            })
            CREATE (ih)-[:HAD_ERROR]->(e)
            """,
            {"operation_id": operation_id, "errors": errors},
        )

    @safe_backend_operation("get_ingestion_history")
    async def get_history(self, limit: int, offset: int) -> Result[list[IngestionHistoryEntry]]:
        """One page of ingestion history, newest first, each entry with its errors."""
        found = await self._executor.execute_query(
            """
            MATCH (ih:IngestionHistory)
            OPTIONAL MATCH (ih)-[:HAD_ERROR]->(e:IngestionError)
            WITH ih, COLLECT(e) AS errors
            RETURN ih, errors
            ORDER BY datetime(ih.started_at) DESC
            SKIP $offset
            LIMIT $limit
            """,
            {"limit": limit, "offset": offset},
        )
        if found.is_error:
            return Result.fail(found)
        return Result.ok([_history_entry(record) for record in found.value])

    @safe_backend_operation("get_ingestion_history_entry")
    async def get_history_entry(self, operation_id: str) -> Result[IngestionHistoryEntry | None]:
        """One ingestion operation with its errors; None when no operation has that id."""
        found = await self._executor.execute_query(
            """
            MATCH (ih:IngestionHistory {operation_id: $operation_id})
            OPTIONAL MATCH (ih)-[:HAD_ERROR]->(e:IngestionError)
            WITH ih, COLLECT(e) AS errors
            RETURN ih, errors
            """,
            {"operation_id": operation_id},
        )
        if found.is_error:
            return Result.fail(found)
        return Result.ok(_history_entry(found.value[0]) if found.value else None)

    async def get_history_count(self) -> Result[list[dict[str, Any]]]:
        """Get total count of IngestionHistory entries."""
        return await self._executor.execute_query(
            """
            MATCH (ih:IngestionHistory)
            RETURN COUNT(ih) AS total
            """
        )

    # ========================================================================
    # TRACKER — IngestionMetadata node CRUD
    # ========================================================================

    async def ensure_tracker_constraints(self) -> Result[list[dict[str, Any]]]:
        """Create unique constraint on IngestionMetadata.file_path."""
        return await self._executor.execute_query(
            """
            CREATE CONSTRAINT ingestion_metadata_file_path IF NOT EXISTS
            FOR (s:IngestionMetadata) REQUIRE s.file_path IS UNIQUE
            """
        )

    async def get_ingestion_metadata(self, paths: list[str]) -> Result[list[dict[str, Any]]]:
        """Fetch ingestion metadata for given file paths.

        ``authored_edges`` is the file's frontmatter edge fingerprint (the
        ``rel_type|direction|target_uid`` keys stamped at its last ingest);
        null on a row stamped before the fingerprint existed.
        """
        return await self._executor.execute_query(
            """
            UNWIND $paths AS path
            MATCH (s:IngestionMetadata {file_path: path})
            RETURN s.file_path AS file_path,
                   s.content_hash AS content_hash,
                   s.file_mtime AS file_mtime,
                   s.last_ingested_at AS last_ingested_at,
                   s.entity_uid AS entity_uid,
                   s.authored_edges AS authored_edges
            """,
            {"paths": paths},
        )

    async def get_ingestion_metadata_by_uids(self, uids: list[str]) -> Result[list[dict[str, Any]]]:
        """Every tracker row claiming one of ``uids`` — its path and fingerprint.

        The uid-keyed read behind the moved-from prior: a renamed file's old
        row still carries the fingerprint under the same ``entity_uid`` until
        the stale-row cleanup removes it at the end of the sync.
        """
        return await self._executor.execute_query(
            """
            MATCH (s:IngestionMetadata)
            WHERE s.entity_uid IN $uids
            RETURN s.file_path AS file_path,
                   s.entity_uid AS entity_uid,
                   s.authored_edges AS authored_edges
            """,
            {"uids": uids},
        )

    async def update_ingestion_metadata(
        self, params: dict[str, Any]
    ) -> Result[list[dict[str, Any]]]:
        """Upsert ingestion metadata for a single file, fingerprint included.

        A null ``authored_edges`` keeps the fingerprint the row already has
        (a pending row written for a file whose edge pass did not run).
        """
        return await self._executor.execute_query(
            """
            MERGE (s:IngestionMetadata {file_path: $file_path})
            SET s.content_hash = $content_hash,
                s.file_mtime = $file_mtime,
                s.last_ingested_at = datetime(),
                s.entity_uid = $entity_uid,
                s.authored_edges = coalesce($authored_edges, s.authored_edges, [])
            """,
            params,
        )

    async def update_ingestion_metadata_batch(
        self, items: list[dict[str, Any]]
    ) -> Result[list[dict[str, Any]]]:
        """Batch upsert ingestion metadata for multiple files, fingerprints included."""
        return await self._executor.execute_query(
            """
            UNWIND $items AS item
            MERGE (s:IngestionMetadata {file_path: item.file_path})
            SET s.content_hash = item.content_hash,
                s.file_mtime = item.file_mtime,
                s.last_ingested_at = datetime(),
                s.entity_uid = item.entity_uid,
                s.authored_edges = coalesce(item.authored_edges, [])
            RETURN count(s) AS updated
            """,
            {"items": items},
        )

    async def mark_ingestion_metadata(self, path: str, file_mtime: float) -> Result[None]:
        """Set the recorded mtime of one file's row: matched, never made, and its
        entity, hash and fingerprint are left as they are."""
        result = await self._executor.execute_query(
            """
            MATCH (s:IngestionMetadata {file_path: $path})
            SET s.file_mtime = $file_mtime
            """,
            {"path": path, "file_mtime": file_mtime},
        )
        return Result.fail(result) if result.is_error else Result.ok(None)

    async def delete_ingestion_metadata(self, paths: list[str]) -> Result[list[dict[str, Any]]]:
        """Delete ingestion metadata for removed files."""
        return await self._executor.execute_query(
            """
            UNWIND $paths AS path
            MATCH (s:IngestionMetadata {file_path: path})
            DETACH DELETE s
            RETURN count(*) AS deleted
            """,
            {"paths": paths},
        )

    async def get_tracked_files_under(self, path_prefix: str) -> Result[list[dict[str, Any]]]:
        """List all tracked (file_path, entity_uid, content_hash) rows under a directory prefix.

        Used by deletion reconciliation: tracked files that no longer exist on
        disk are vault deletions to propagate. ``content_hash`` feeds the
        move-detection pre-pass — a gone row and a new file sharing a hash is
        a rename, not a delete+create — and ``authored_edges`` rides along so
        the re-keyed row keeps the file's edge fingerprint. The prefix must end
        with the path separator so /vault/a doesn't match /vault/abc.
        """
        return await self._executor.execute_query(
            """
            MATCH (s:IngestionMetadata)
            WHERE s.file_path STARTS WITH $path_prefix
            RETURN s.file_path AS file_path, s.entity_uid AS entity_uid,
                   s.content_hash AS content_hash,
                   s.authored_edges AS authored_edges
            """,
            {"path_prefix": path_prefix},
        )

    async def get_live_entity_uids(self, uids: list[str]) -> Result[list[dict[str, Any]]]:
        """Which of ``uids`` name a live node, across the three uid-bearing shapes.

        Mirrors the shapes ``delete_entities_with_metadata`` can delete
        (:Entity multi-label, :Group). Used by the move-detection
        pre-pass as its live-node guard: a stale tracker row whose uid names
        no node is not a move source — rewriting it would attach a
        hand-deleted entity's identity to the new path.
        """
        return await self._executor.execute_query(
            """
            UNWIND $uids AS uid
            OPTIONAL MATCH (e:Entity {uid: uid})
            OPTIONAL MATCH (g:Group {uid: uid})
            WITH uid, e, g
            WHERE e IS NOT NULL OR g IS NOT NULL
            RETURN uid AS uid
            """,
            {"uids": uids},
        )

    async def get_entity_contents(self, uids: list[str]) -> Result[list[EntityContentRow]]:
        """Last-ingested body and ``metadata.period_key`` of each live UserEntry among ``uids``.

        Feeds the move pre-pass's similarity matching (rename + edit in one
        sync): the gone row's node still holds the body as it was last
        ingested, which is compared against new files' resolved on-disk
        content — no extra fingerprint storage needed. :UserEntry only — the
        similarity pass bridges uid-less vault notes and nothing else, so any
        other node's row never similarity-matches (safe delete+create); the
        period lets the caller leave out a periodic note, whose uid derives from it.
        A returned row doubles as the live-node proof for its uid. Nodes
        with no ``content``, or whose metadata is not a JSON map, yield no row.
        """
        result = await self._executor.execute_query(
            f"""
            UNWIND $uids AS uid
            MATCH (e:{NeoLabel.ENTITY.value}:{NeoLabel.USER_ENTRY.value} {{uid: uid}})
            WHERE e.content IS NOT NULL AND trim(e.content) <> ''
            RETURN uid AS uid, e.content AS content, e.metadata AS metadata
            """,
            {"uids": uids},
        )
        if result.is_error:
            return Result.fail(result)
        # Narrow the raw Cypher rows at the adapter boundary — the query
        # guarantees uid and content, str() makes the guarantee explicit to MyPy.
        rows: list[EntityContentRow] = []
        for record in result.value or []:
            metadata = _metadata_map(record["metadata"])
            if metadata is None:
                continue
            period_key = metadata.get("period_key")
            rows.append(
                EntityContentRow(
                    uid=str(record["uid"]),
                    content=str(record["content"]),
                    period_key=str(period_key) if period_key is not None else None,
                )
            )
        return Result.ok(rows)

    async def get_rename_identities(self, uids: list[str]) -> Result[list[RenameIdentityRow]]:
        """Labels, owners and stored title of each node ``uids`` names.

        Feeds the move pre-pass's title pass (a personal Activity file renamed with
        its title unchanged): the labels and owners are read by the same two
        statements the link-edge guard and the per-file identity read use
        (``endpoint_queries``), so "owner" is spelled once — ``n.user_uid``,
        ``n.owner_uid`` and ``(:User)-[:OWNS]->(n)`` — and the title pass decides by
        the rule the parse keeps a tracked uid by. A uid naming no node yields no row.
        """
        labels_result = await self._executor.execute_query(NODE_LABELS_BATCH_QUERY, {"uids": uids})
        if labels_result.is_error:
            return Result.fail(labels_result)
        owners_result = await self._executor.execute_query(OWNER_UIDS_BATCH_QUERY, {"uids": uids})
        if owners_result.is_error:
            return Result.fail(owners_result)
        titles_result = await self._executor.execute_query(
            f"""
            UNWIND $uids AS uid
            MATCH (n:{NeoLabel.ENTITY.value} {{uid: uid}})
            RETURN uid AS uid, n.title AS title
            """,
            {"uids": uids},
        )
        if titles_result.is_error:
            return Result.fail(titles_result)
        owners = {str(r["uid"]): [str(o) for o in r["owners"]] for r in owners_result.value or []}
        titles = {str(r["uid"]): r["title"] for r in titles_result.value or []}
        rows: list[RenameIdentityRow] = []
        for record in labels_result.value or []:
            uid = str(record["uid"])
            title = titles.get(uid)
            rows.append(
                RenameIdentityRow(
                    uid=uid,
                    labels=[str(label) for label in record["labels"]],
                    owners=owners.get(uid, []),
                    title=title if isinstance(title, str) else None,
                )
            )
        return Result.ok(rows)

    async def get_entity_owner_uids(self, uids: list[str]) -> Result[list[dict[str, Any]]]:
        """Owner for each user-owned node among ``uids``.

        Covers every uid-bearing shape ``delete_entities_with_metadata`` can
        delete (Kody #522): :Entity carries ``user_uid``, :Group carries
        ``owner_uid`` (stamped from the uploading user — see
        ``owner_uid_from_user_uid`` in ingestion config). Ownerless nodes (SHARED curriculum, by design) yield no
        row. Used by deletion reconciliation to refuse cross-owner deletes: a
        tracked node owned by a different user than the syncing vault's owner
        is skipped, not deleted.
        """
        return await self._executor.execute_query(
            """
            UNWIND $uids AS uid
            OPTIONAL MATCH (e:Entity {uid: uid})
            OPTIONAL MATCH (g:Group {uid: uid})
            WITH uid, coalesce(e.user_uid, g.owner_uid) AS owner_uid
            WHERE owner_uid IS NOT NULL
            RETURN uid AS uid, owner_uid AS user_uid
            """,
            {"uids": uids},
        )

    async def delete_entities_with_metadata(
        self, items: list[dict[str, str]]
    ) -> Result[list[dict[str, Any]]]:
        """Delete vault-removed entities, their content subtree, and tracking rows.

        Each item carries {file_path, entity_uid}. Matches the entity across the
        two uid-bearing node shapes ingestion can create (:Entity multi-label,
        :Group). The entity's chunk subtree — its Content and ContentChunks, and a
        canon-shelved Resource's ReferenceChunks — is deleted leaf-first before it
        (``build_content_subtree_delete``), so no deleted material is left in the
        chunk regeneration scans or either vector index. Missing entities (already
        deleted by hand) still get their metadata row cleaned up.

        A deleted note takes its ``EXTRACTED_FROM`` edges with it (DETACH), so
        every Task tracked from it by a 🆔-bearing edge is stamped first —
        ``retired_vault_id``, ``retired_source_line`` (the edge's base),
        ``vault_line_retired_at`` — in this same statement: the R4 grace
        record, the same one a line deleted from a surviving note leaves
        (``retire_extracted_from_links``). Consolidating a week (paste its
        lines into the next note, delete the old one) then re-links instead
        of leaving the tasks edge-less; a line that never reappears is judged
        by the end-of-sync sweep.

        Each row also carries ``goal_uids``: the goals a deleted task or event
        contributed to (``CONTRIBUTES_TO_GOAL``), and ``supported_goal_uids``: the goals
        a deleted habit supported (``SUPPORTS_GOAL``), both read before the DETACH takes
        the edges, so the caller can announce the goals that lost it.
        """
        return await self._executor.execute_query(
            f"""
            UNWIND $items AS item
            MATCH (s:IngestionMetadata {{file_path: item.file_path}})
            OPTIONAL MATCH (e:Entity {{uid: item.entity_uid}})
            OPTIONAL MATCH (g:Group {{uid: item.entity_uid}})
            {build_content_subtree_delete("e")}
            WITH DISTINCT item, s, e, g
            OPTIONAL MATCH (t:Task)-[x:EXTRACTED_FROM]->(e)
            WHERE x.vault_id IS NOT NULL
            SET t.retired_vault_id = x.vault_id,
                t.retired_source_line = x.source_line,
                t.vault_line_retired_at = datetime()
            WITH DISTINCT item, s, e, g
            WITH item, s, e, g,
                 CASE WHEN e IS NULL THEN []
                      ELSE [(e)-[:{RelationshipName.CONTRIBUTES_TO_GOAL.value}]->(goal:{NeoLabel.GOAL.value}) | goal.uid]
                 END AS goal_uids,
                 CASE WHEN e:{NeoLabel.HABIT.value}
                      THEN [(e)-[:{RelationshipName.SUPPORTS_GOAL.value}]->(goal:{NeoLabel.GOAL.value}) | goal.uid]
                      ELSE []
                 END AS supported_goal_uids
            DETACH DELETE e, g, s
            RETURN item.file_path AS file_path, item.entity_uid AS entity_uid, goal_uids,
                   supported_goal_uids
            """,
            {"items": items},
        )

    async def delete_edge_with_metadata(
        self, file_path: str, from_uid: str, to_uid: str, rel_type: RelationshipName
    ) -> Result[list[dict[str, Any]]]:
        """Delete the relationship a vault-removed Edge YAML created, plus its tracking row.

        ``rel_type`` is a ``RelationshipName`` — the enum type makes the
        interpolation injection-safe, mirroring ``IngestionWriteBackend.ingest_edge``.
        A missing relationship (already removed by hand) still cleans up the
        metadata row. Both ends bind ``:Entity``, as ``ingest_edge`` bound them.
        """
        return await self._executor.execute_query(
            f"""
            MATCH (s:IngestionMetadata {{file_path: $file_path}})
            OPTIONAL MATCH (a:Entity {{uid: $from_uid}})-[r:{rel_type}]->(b:Entity {{uid: $to_uid}})
            DELETE r
            WITH DISTINCT s
            DETACH DELETE s
            RETURN $file_path AS file_path
            """,
            {"file_path": file_path, "from_uid": from_uid, "to_uid": to_uid},
        )


def _moment(value: object, field_name: str) -> datetime | None:
    """A stored ingestion stamp (an ISO string or a temporal) as a datetime; None if absent."""
    if value is None:
        return None
    stamp = parse_stamp(value)
    if not isinstance(stamp, datetime):
        raise ValueError(f"IngestionHistory.{field_name} holds {value!r}, not a moment")
    return stamp


def _history_entry(record: dict[str, Any]) -> IngestionHistoryEntry:  # boundary: {ih, errors}
    """A stored ``:IngestionHistory`` node and its ``:IngestionError`` nodes as an entry."""
    ih = dict(record["ih"])
    started_at = _moment(ih["started_at"], "started_at")
    if started_at is None:
        raise ValueError("IngestionHistory.started_at is absent")
    return IngestionHistoryEntry(
        operation_id=ih["operation_id"],
        operation_type=ih["operation_type"],
        started_at=started_at,
        completed_at=_moment(ih.get("completed_at"), "completed_at"),
        status=ih["status"],
        user_uid=UserUID(ih["user_uid"]),
        source_path=ih["source_path"],
        stats={
            "total_files": ih.get("total_files", 0),
            "successful": ih.get("successful", 0),
            "failed": ih.get("failed", 0),
            "nodes_created": ih.get("nodes_created", 0),
            "nodes_updated": ih.get("nodes_updated", 0),
            "relationships_created": ih.get("relationships_created", 0),
            "duration_seconds": ih.get("duration_seconds", 0.0),
        },
        errors=[
            {
                "file": e["file"],
                "error": e["error"],
                "stage": e["stage"],
                "error_type": e.get("error_type", "unknown"),
                "entity_type": e.get("entity_type"),
                "suggestion": e.get("suggestion"),
            }
            for e in record["errors"]
            if e is not None
        ],
    )
