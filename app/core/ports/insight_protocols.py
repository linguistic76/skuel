"""
Insight Protocols — Event-Driven Insight Persistence
====================================================

Protocol Responsibilities
--------------------------
    InsightBackendOperations — Persistence-layer operations consumed by
                               InsightStore (typed against self.backend).

Insights are graph nodes, not an EntityType, over the
``(User)-[:HAS_INSIGHT]->(Insight)-[:ABOUT_ENTITY]->(Entity)`` shape. The four reads
of whole insights answer ``PersistedInsight`` models, built in the adapter (ADR-092
D6); the counts, stats and writes answer their records.

**Why the other rows are ``dict[str, Any]`` — tier C, and tier B was tested first.**
The ``Any`` policy ranks "use a specific type" above "permanent boundary", so
``Neo4jProperties`` was tried on every signature here and failed across the
consumer files: a record's values are Cypher-alias results, and ``Neo4jValue``
cannot describe every one. These are flat projections and *could* carry
TypedDicts — but a TypedDict return with no ``processor`` is an unchecked claim
(SoC arc PR 6, Codex round 3): a renamed Cypher alias would still type-check and
read as zero. Each such signature therefore carries a ``# boundary:`` marker naming
the row it actually returns, which is also the alias contract with the Cypher.

Implementation: adapters/persistence/neo4j/insight_backend.py
See: /docs/patterns/ANY_USAGE_POLICY.md
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from core.models.insight.persisted_insight import (
    ActiveInsightFilter,
    InsightField,
    PersistedInsight,
)
from core.utils.result_simplified import Result


@runtime_checkable
class InsightBackendOperations(Protocol):
    """Backend operations consumed by InsightStore.

    Signatures are lifted from ``InsightBackend`` itself, not from a wider
    protocol — the ISP slice is exactly the eleven methods the store calls.
    """

    # ── CRUD ──────────────────────────────────────────────────────────────

    async def create_insight(
        self,
        params: dict[str, Any],  # boundary: 17 Cypher params, JSON fields pre-serialized
    ) -> Result[list[dict[str, Any]]]:  # boundary: one record, {uid}
        """Create an Insight node with User and Entity relationships."""
        ...

    async def get(self, uid: str, user_uid: str) -> Result[PersistedInsight | None]:
        """A single insight by UID, only when owned by the requesting user (ADR-085 G6)."""
        ...

    async def get_active_insights(
        self,
        user_uid: str,
        match: ActiveInsightFilter,
        limit: int,
        offset: int,
    ) -> Result[list[PersistedInsight]]:
        """One page of a user's active insights that ``match`` selects, highest impact first."""
        ...

    async def count_active_insights(
        self, user_uid: str, match: ActiveInsightFilter
    ) -> Result[list[dict[str, Any]]]:  # boundary: one record, {total}
        """Count every active insight of a user that ``match`` selects (no row cap)."""
        ...

    async def get_insights_for_entity(
        self,
        entity_uid: str,
        user_uid: str,
        include_dismissed: bool,
    ) -> Result[list[PersistedInsight]]:
        """Get insights related to a specific entity."""
        ...

    # ── Status updates ────────────────────────────────────────────────────

    async def dismiss_insight(
        self, uid: str, user_uid: str, notes: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: one record, {uid}
        """Mark an insight as dismissed."""
        ...

    async def mark_actioned(
        self, uid: str, user_uid: str, notes: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: one record, {uid}
        """Mark an insight as actioned."""
        ...

    # ── Maintenance ───────────────────────────────────────────────────────

    async def cleanup_expired(
        self,
    ) -> Result[list[dict[str, Any]]]:  # boundary: one record, {deleted_count}
        """Delete expired insights."""
        ...

    # ── Query / analytics ─────────────────────────────────────────────────

    async def get_insight_history(
        self,
        user_uid: str,
        history_type: str,
        limit: int,
    ) -> Result[list[PersistedInsight]]:
        """Get dismissed or actioned insights for the history page."""
        ...

    async def get_insight_stats(
        self, user_uid: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: one record, 6 counts + {domains}
        """Get aggregate statistics about a user's insights."""
        ...

    async def count_active_insights_by(
        self, user_uid: str, field: InsightField
    ) -> Result[list[dict[str, Any]]]:  # boundary: {value, count} per row
        """Count a user's whole active set, one row per value of ``field`` (no row cap)."""
        ...

    async def dismiss_active_insights_matching(
        self, user_uid: str, field: InsightField, value: str
    ) -> Result[list[dict[str, Any]]]:  # boundary: one record, {dismissed_count}
        """Dismiss every active insight of a user whose ``field`` equals ``value``, in one write."""
        ...


__all__ = ["InsightBackendOperations"]
