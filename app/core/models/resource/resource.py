"""
Resource - Resource Domain Model
====================================

Frozen dataclass for resource entities (EntityType.RESOURCE).

Tier A (Raw Content): Independent curated content — books, talks, films, music.
Inherits common fields from Entity. Adds 7 resource-specific fields:
- Source (3): source_url, author, publisher
- Publication (2): publication_year, isbn
- Media (2): media_type, resource_duration_minutes

Resources are admin-curated shared content that feeds Askesis recommendations.
They do NOT carry learning/substance fields (those belong to Curriculum).

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from dataclasses import dataclass

from core.models.entity import Entity
from core.models.enums.entity_enums import EntityType


@dataclass(frozen=True, kw_only=True)
class Resource(Entity, entity_type=EntityType.RESOURCE):
    """
    Immutable domain model for resources (EntityType.RESOURCE).

    Tier A (Raw Content): Books, talks, films, music — independent curated
    content that feeds Askesis recommendations. Admin-created, publicly readable.

    Inherits common fields from Entity (identity, content, status, sharing,
    meta, embedding). Does NOT inherit learning/substance fields.
    """

    # =========================================================================
    # BODY
    # =========================================================================
    content: str | None = None  # The body of its vault file, kept whole on the node

    # =========================================================================
    # SOURCE
    # =========================================================================
    source_url: str | None = None  # URL to the original resource
    author: str | None = None  # Author / creator name
    publisher: str | None = None  # Publisher or platform

    # =========================================================================
    # PUBLICATION
    # =========================================================================
    publication_year: int | None = None  # Year published
    isbn: str | None = None  # ISBN for books

    # =========================================================================
    # MEDIA
    # =========================================================================
    media_type: str | None = None  # book, talk, film, music, article, podcast
    resource_duration_minutes: int | None = None  # Duration for time-based media

    # =========================================================================
    # RESOURCE-SPECIFIC METHODS
    # =========================================================================

    def get_summary(self, max_length: int = 200) -> str:
        """Get a summary of the resource."""
        text = self.description or self.content or ""
        if len(text) <= max_length:
            return text
        return text[: max_length - 3] + "..."

    def explain_existence(self) -> str:
        """Explain why this resource exists."""
        parts = []
        if self.author:
            parts.append(f"by {self.author}")
        if self.publisher:
            parts.append(f"published by {self.publisher}")
        if self.publication_year:
            parts.append(f"({self.publication_year})")
        attribution = " ".join(parts)
        base = self.title
        if attribution:
            base = f"{base} — {attribution}"
        return base

    @property
    def is_time_based(self) -> bool:
        """Check if this resource has a time duration (talk, film, podcast)."""
        return self.resource_duration_minutes is not None

    # =========================================================================
    # DISPLAY
    # =========================================================================

    def __str__(self) -> str:
        return f"Resource(uid={self.uid}, title='{self.title}', media_type={self.media_type})"

    def __repr__(self) -> str:
        return (
            f"Resource(uid='{self.uid}', title='{self.title}', "
            f"status={self.status}, media_type={self.media_type}, "
            f"author={self.author})"
        )
