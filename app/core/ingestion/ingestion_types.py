"""
Ingestion Cross-Boundary Types
==============================

The ingestion types that cross the hexagonal boundary (ADR-044), among them:

- ``RelationshipConfig`` — passed INTO the bulk-upsert backend by the ingestion
  service / ``config.py`` to describe how YAML connection fields become edges.
- ``IngestionResult`` — returned OUT of the backend to the service as the
  per-operation statistics payload.
- ``IngestionHistoryEntry`` — one recorded ingestion operation, built by the
  backend's history reads from the stored ``:IngestionHistory`` node.

They live in core so the ``core/ports`` protocol and its
``adapters/persistence/neo4j`` implementation can share the contract without the
service layer importing the adapter. The Cypher that consumes/produces them
lives below the boundary in ``adapters/persistence/neo4j/bulk_upsert_backend.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, NamedTuple, TypedDict

from core.models.relationship_names import RelationshipName
from core.models.type_hints import UserUID


class RelationshipConfig(TypedDict, total=False):
    """
    Configuration for a single relationship type in graph-native ingestion.

    Maps a flattened YAML connection field (e.g. ``connections.requires``) to the
    edge it should create.

    Fields:
        rel_type: Neo4j relationship type (e.g., "REQUIRES_KNOWLEDGE")
        target_label: Neo4j label for target nodes (e.g., "Entity")
        direction: Edge direction relative to the source node:
            - "incoming": creates ``(n)<-[:TYPE]-(target)``
            - "outgoing": creates ``(n)-[:TYPE]->(target)`` [default]
            - "both": creates bidirectional edges
        order_property: When set, the YAML list order is persisted onto each
            edge as this property (0-based index, refreshed on re-ingest) —
            sourced from the registry's ``order_by_property`` (e.g. HAS_STEP
            ``sequence``, ORGANIZES ``order``). The vault list IS the ordering;
            dropping it would lose authored sequence.
        create_properties: Properties an edge this field CREATES is given, from the
            registry's ``create_properties`` (e.g. SUPPORTS_GOAL ``weight`` and
            ``essentiality``), so a vault-written link is the one the app's doors write.
            An edge already there keeps its own.
    """

    rel_type: str
    target_label: str
    direction: Literal["incoming", "outgoing", "both"]
    order_property: str
    create_properties: dict[str, float | str]


# The two edge patterns the relationship template writes, relative to the
# file's own node: ``outgoing`` = (source)-[:T]->(target), ``incoming`` =
# (source)<-[:T]-(target). A field declared ``both`` is written as outgoing.
EdgeDirection = Literal["incoming", "outgoing"]


class AuthoredEdge(NamedTuple):
    """One edge a file's frontmatter authored, addressed the way the retraction
    primitive deletes it — type, direction relative to the source, target uid.

    The ``rel_type`` is a ``RelationshipName``: the enum is what guarantees a
    fingerprint key decoded from the graph names a type the registry knows.
    """

    rel_type: RelationshipName
    direction: EdgeDirection
    target_uid: str


class UnstorableValue(NamedTuple):
    """A file's value its field's type cannot read, refused before anything is written.

    The write refuses what every later read of the node would refuse, so a file that
    authors one (``due_date: soon``, a bare ``tags: work``) or a key no field reads
    (``category:`` on a habit, whose field is ``habit_category``) is reported against
    its field and left for its author to fix, and the rest of its batch is written.
    """

    field: str
    value: object  # boundary: the value as authored, of whatever type it was
    reason: str
    #: The file authored a key that names no field of its type (``field`` is the
    #: first; ``reason`` names every one, each with the field it most likely meant).
    names_no_field: bool = False


@dataclass
class IngestionResult:
    """Results from a bulk ingestion operation."""

    total_processed: int
    nodes_created: int
    #: Nodes that already existed and took this write. Together with
    #: ``nodes_created`` it is every node written — what a sync reports as
    #: ingested; a node the upsert refused is in neither.
    nodes_updated: int
    relationships_created: int
    errors: list[str]
    duration_ms: float | None = None
    nodes_deleted: int = 0
    relationships_deleted: int = 0
    #: uid → the status each upserted node held BEFORE this write, read under
    #: the node's write-lock (ADR-087). ``None`` for a node the write created.
    #: Empty for every operation that is not a node upsert.
    prior_status_by_uid: dict[str, str | None] = field(default_factory=dict)
    #: uids the upsert refused to write: each names a node owned by someone other
    #: than the row's owner, and the write never changes a node's owner. Absent
    #: from ``prior_status_by_uid`` — nothing was written to transition.
    refused_uids: tuple[str, ...] = ()
    #: uid → the value its file holds that no read of its node could read back
    #: (``UnstorableValue``): nothing was written for it, so it is absent from
    #: ``prior_status_by_uid`` too.
    unstorable_by_uid: dict[str, UnstorableValue] = field(default_factory=dict)
    #: source uid → relationship field → the targets whose edge this write CREATED:
    #: no edge of the field's type joined them before. A link already there is not
    #: in it, so an unchanged re-ingest reports none. Empty for every operation that
    #: writes no frontmatter edge.
    created_targets: dict[str, dict[str, tuple[str, ...]]] = field(default_factory=dict)

    @property
    def success_rate(self) -> float:
        """Calculate success rate as percentage."""
        if self.total_processed == 0:
            return 0.0
        return ((self.total_processed - len(self.errors)) / self.total_processed) * 100


@dataclass
class IngestionHistoryEntry:
    """Record of an ingestion operation."""

    operation_id: str
    operation_type: str  # "file" | "directory" | "vault" | "bundle"
    started_at: datetime
    completed_at: datetime | None
    status: str  # "in_progress" | "completed" | "failed"
    user_uid: UserUID
    source_path: str
    stats: dict[str, Any]  # IngestionStats/IncrementalStats as dict
    errors: list[dict[str, Any]]  # IngestionError dicts
