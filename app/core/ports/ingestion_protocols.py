"""
Ingestion Protocols
====================

Protocols for the ingestion persistence layer (ADR-044). Three contracts:

- ``IngestionBackendOperations`` — ingestion audit trail + incremental state.
  Implementation: adapters/persistence/neo4j/ingestion_backend.py
- ``IngestionWriteOperations`` — entity/edge graph writes + existence checks.
  Implementation: adapters/persistence/neo4j/ingestion_write_backend.py
- ``BulkUpsertOperations`` — bulk node upsert / constraints / delete.
  Implementation: adapters/persistence/neo4j/bulk_upsert_backend.py

Consumers: UnifiedIngestionService, batch helpers, validator, IngestionTracker.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from core.utils.result_simplified import Result

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from core.ingestion.ingestion_types import (
        AuthoredEdge,
        IngestionHistoryEntry,
        IngestionResult,
        PostWriteRow,
        PostWriteRows,
        RelationshipConfig,
    )
    from core.models.enums.entity_enums import EntityType
    from core.models.enums.neo_labels import NeoLabel
    from core.models.relationship_names import RelationshipName
    from core.ports.query_types import EntityContentRow, RenameIdentityRow


@runtime_checkable
class IngestionBackendOperations(Protocol):
    """Backend operations for ingestion persistence.

    Covers two services:
    - IngestionHistoryService: audit trail for ingestion operations
    - IngestionTracker: incremental ingestion state (file hash/mtime)
    """

    # ================================================================
    # HISTORY — IngestionHistory node CRUD
    # ================================================================

    async def ensure_history_constraints(self) -> Result[list[dict[str, Any]]]: ...

    async def create_history_entry(
        self, params: dict[str, Any]
    ) -> Result[list[dict[str, Any]]]: ...

    async def update_history_entry(
        self, params: dict[str, Any]
    ) -> Result[list[dict[str, Any]]]: ...

    async def create_error_nodes(
        self, operation_id: str, errors: list[dict[str, Any]]
    ) -> Result[list[dict[str, Any]]]: ...

    async def get_history(self, limit: int, offset: int) -> Result[list[IngestionHistoryEntry]]:
        """One page of ingestion history, newest first, each entry with its errors."""
        ...

    async def get_history_entry(self, operation_id: str) -> Result[IngestionHistoryEntry | None]:
        """One ingestion operation with its errors; None when no operation has that id."""
        ...

    async def get_history_count(self) -> Result[list[dict[str, Any]]]: ...

    # ================================================================
    # TRACKER — IngestionMetadata node CRUD
    # ================================================================

    async def ensure_tracker_constraints(self) -> Result[list[dict[str, Any]]]: ...

    async def get_ingestion_metadata(self, paths: list[str]) -> Result[list[dict[str, Any]]]: ...

    async def get_ingestion_metadata_by_uids(self, uids: list[str]) -> Result[list[dict[str, Any]]]:
        """Tracker rows claiming any of ``uids`` (path, uid, fingerprint) — the
        uid-keyed prior a renamed file's new path has no row for."""
        ...

    async def update_ingestion_metadata(
        self, params: dict[str, Any]
    ) -> Result[list[dict[str, Any]]]: ...

    async def update_ingestion_metadata_batch(
        self, items: list[dict[str, Any]]
    ) -> Result[list[dict[str, Any]]]: ...

    async def mark_ingestion_metadata(
        self, path: str, file_mtime: float
    ) -> Result[list[dict[str, Any]]]:
        """Set the recorded mtime of one file's row and nothing else; a file with no
        row gets none."""
        ...

    async def delete_ingestion_metadata(self, paths: list[str]) -> Result[list[dict[str, Any]]]: ...

    async def get_tracked_files_under(self, path_prefix: str) -> Result[list[dict[str, Any]]]: ...

    async def get_entity_owner_uids(self, uids: list[str]) -> Result[list[dict[str, Any]]]: ...

    async def get_live_entity_uids(self, uids: list[str]) -> Result[list[dict[str, Any]]]: ...

    async def get_entity_contents(self, uids: list[str]) -> Result[list[EntityContentRow]]: ...

    async def get_rename_identities(self, uids: list[str]) -> Result[list[RenameIdentityRow]]:
        """Labels, owners and stored title of each node ``uids`` names — the title pass's read."""
        ...

    async def delete_entities_with_metadata(
        self, items: list[dict[str, str]]
    ) -> Result[list[dict[str, Any]]]: ...

    async def delete_edge_with_metadata(
        self, file_path: str, from_uid: str, to_uid: str, rel_type: RelationshipName
    ) -> Result[list[dict[str, Any]]]: ...


@runtime_checkable
class IngestionWriteOperations(Protocol):
    """Entity/edge graph writes and existence checks for the ingestion pipeline.

    Exception-based (raises ``NEO4J_EXCEPTIONS``), matching how the ingestion
    service and batch helpers already handle failures. ``rel_type`` is a
    ``RelationshipName`` and ``label`` a ``NeoLabel`` — the enums are the
    injection-safety guarantee for the interpolated Cypher.
    """

    async def ingest_edge(
        self, from_uid: str, to_uid: str, rel_type: RelationshipName, props: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Upsert an edge between two existing nodes; return the matched rows.

        Two behavioural guarantees an implementation must honour, neither
        visible in the signature: a ``created_at`` key in ``props`` is a
        *creation* stamp (written once, when the edge first appears — every
        other key is refreshed on every write), and the returned ``created``
        flag distinguishes a newly created edge from a re-asserted one.
        """
        ...

    async def get_node_labels_batch(self, uids: list[str]) -> Result[dict[str, list[str]]]:
        """uid -> labels for each uid that names a node (absent = names nothing).

        One of the three reads the link-edge guard admits a vault file's
        frontmatter targets by (``core/services/mixins/link_edge_guard.py``) —
        Result-shaped so the guard can fail closed on a failed read.
        """
        ...

    async def get_owner_uids_batch(self, uids: list[str]) -> Result[dict[str, list[str]]]:
        """uid -> owning user uids for each owned node (absent = owned by nobody).

        Reads all three spellings of ownership — ``user_uid``, ``owner_uid`` and
        the ``:OWNS`` edge — as the domain backends' read of the same name does.
        """
        ...

    async def get_published_uids_batch(self, uids: list[str]) -> Result[frozenset[str]]:
        """The uids that name a published node (absent = names nothing, or a draft).

        The third read the link-edge guard admits by — a frontmatter target nobody
        owns must be published — as the domain backends' read of the same name does.
        """
        ...

    async def get_user_roles_batch(self, uids: list[str]) -> Result[dict[str, str]]:
        """uid -> role for each uid that names a ``:User`` (absent = names no user).

        The read an exercise file's ``teacher`` is admitted by (ADR-091 S3) —
        Result-shaped so the admission fails closed on a failed read.
        """
        ...

    async def create_group_ownership(self, owner_uid: str, group_uid: str) -> int:
        """Assert the owner's ``:OWNS`` edge onto a persisted Group (idempotent)
        and return how many edges the write touched — 0 means the owner has no
        ``:User`` node and the file must fail (ADR-086 § 1 door 5)."""
        ...

    async def find_existing_uids_for_label(self, label: NeoLabel, uids: list[str]) -> list[str]: ...

    async def resolve_path_suffixes(
        self, suffixes: list[str], root_prefix: str | None
    ) -> list[dict[str, Any]]: ...

    async def refresh_moc_organizes(
        self, source_uid: str, target_uids: list[str], protected_target_uids: list[str]
    ) -> int: ...

    async def delete_authored_edges(self, source_uid: str, edges: Sequence[AuthoredEdge]) -> int:
        """Delete exactly ``edges`` — each addressed by type, direction relative
        to the source, and target uid — and return how many were deleted.

        The frontmatter retraction primitive: the caller passes the edges a
        file authored at its previous ingest but omits from its current
        frontmatter. An edge
        of the same type to a target still declared, or to a target the file
        never named, is out of reach by construction. An edge already gone
        (removed by hand) is not an error.
        """
        ...

    async def clear_completion_stamps(self, field_name: str, uids: list[str]) -> int:
        """Drop the domain completion stamp from each named entity; return how many lost it.

        The vault door's stamp-clear (ADR-087): an entity the door leaves NOT
        completed must not keep a completion stamp, whose invariant is "non-null
        exactly when the entity is completed" — whether the file was edited out
        of ``completed`` or authored open beside a leftover stamp line.

        Conditional on the entity still being uncompleted when the write lands:
        the caller's verdict comes from a prior status read earlier, and an app
        writer may have completed the entity since. An entity that is currently
        completed keeps its stamp — the clear is a no-op exactly when the verdict
        has been overtaken. ``field_name`` comes
        from ``core.services.completion_stamp.COMPLETION_FIELDS`` — enum-keyed
        and trusted, never user input. An entity whose stamp is already absent
        is not an error.
        """
        ...

    async def apply_task_creation_due_dates(self, uids: list[str]) -> int:
        """Date each named undated Task by the creation rule; return how many were dated.

        The vault door's copy of ``Task.with_creation_due_date``: a task created
        with neither ``due_date`` nor ``scheduled_date`` is due the day it is
        created (its ``created_at`` day, or, on a completed task, an earlier
        ``completion_date``). The bulk upsert never builds a ``Task``, so the
        caller names every Task uid the batch persisted and the write's own
        guard selects the undated ones — a new file authored without dates, or a
        re-sync that dropped its last date line (the vault's equivalent of the
        app's refusal to clear the last date). A node an app writer has dated
        since is a no-op; a node with no ``created_at`` is left alone.
        """
        ...

    async def read_post_write_rows[R: PostWriteRow](
        self, entity_type: EntityType, row_class: type[R], uids: list[str]
    ) -> Result[PostWriteRows[R]]:
        """Read each named entity as ``row_class``: the fields one of the door's events reads.

        The post-write read the ingest door's completion and reopen events are built
        from (ADR-087): the upsert MERGES properties, so a file that declares only
        ``status`` still leaves the stored due date and elapsed duration on the node,
        and an event built from the file fragment would report neither. ``row_class``
        is one of the post-write rows in ``core.ingestion.ingestion_types``; each of
        its fields is read as ``entity_type``'s model declares it. An entity whose
        node holds a value one of those fields refuses, or no ``user_uid``, has no row
        and is named in ``unread_uids``; the others are read. A uid with no node is in
        neither, which is how the caller tells "gone" from "unread".
        """
        ...


@runtime_checkable
class BulkUpsertOperations(Protocol):
    """Bulk node upsert / delete Cypher for ingestion (ADR-044).

    Stateless w.r.t. entity label — the ``entity_label``/``base_label`` are passed
    per call (sourced from ``ENTITY_CONFIGS``, trusted), so a single backend
    instance serves every entity type.

    Uniqueness constraints are NOT this backend's job: they are created at
    startup by ``Neo4jAdapter`` bootstrap + ``Neo4jSchemaManager``.

    ``already_named`` is, by entity uid and then by relationship field, the targets the
    entity's file already named at its last ingest
    (``authored_edges.already_named_targets``): a link to one is not written where the
    link it would take the place of has been written since. Every caller hands it, empty
    where no earlier ingest is on record.
    """

    async def upsert_nodes(
        self,
        entity_label: str,
        base_label: str | None,
        entities: list[dict[str, Any]],
        relationship_config: dict[str, RelationshipConfig],
        batch_size: int = 500,
        *,
        entity_class: type,
    ) -> Result[IngestionResult]: ...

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
    ) -> Result[IngestionResult]: ...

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
    ) -> Result[IngestionResult]: ...
