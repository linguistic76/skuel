"""
Entity Timestamp Mixin
======================

Provides ``update_properties()``, the timestamp property dict of a raw-dict update.

Services Using This Mixin:
- TranscriptionService — ``update_properties()`` for transcript status updates

See Also:
    - docs/patterns/entity_timestamp_mixin.md
"""

from core.utils.timestamp_helpers import now_utc


class EntityTimestampMixin:
    """Mixin providing the timestamp property dict of a Neo4j update."""

    @staticmethod
    def update_properties() -> dict[str, str]:
        """
        Create update timestamp properties dict for Neo4j updates.

        Returns:
            Dict with ``updated_at``, an aware UTC ISO string.

        Example::

            updates = {"title": new_title, **self.update_properties()}
        """
        return {"updated_at": now_utc().isoformat()}
