"""
PrincipleTemplate — PS-Owned Principle Spawn Blueprint
=======================================================

Frozen dataclass for principle templates (EntityType.PRINCIPLE_TEMPLATE).
PS-owned via ``HAS_PRINCIPLE_TEMPLATE``. Spawns a Principle instance when the
owning PS is engaged.

PrincipleTemplate is Layer 0 in spawn order — no cross-template references.

Excludes per-user state (current_alignment, alignment_history, last_review_date,
adopted_date) since those track student adoption of the principle
and are populated on the spawned Principle, not authored on the template.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.models.entity import Entity
from core.models.enums.entity_enums import EntityType
from core.models.enums.principle_enums import (
    PrincipleCategory,
    PrincipleSource,
    PrincipleStrength,
)
from core.models.principle.principle_types import PrincipleExpression


@dataclass(frozen=True, kw_only=True)
class PrincipleTemplate(Entity, entity_type=EntityType.PRINCIPLE_TEMPLATE):
    """Immutable domain model for principle templates (EntityType.PRINCIPLE_TEMPLATE)."""

    # =========================================================================
    # STATEMENT
    # =========================================================================
    statement: str | None = None

    # =========================================================================
    # CLASSIFICATION
    # =========================================================================
    principle_category: PrincipleCategory | None = None
    principle_source: PrincipleSource | None = None
    strength: PrincipleStrength | None = None

    # =========================================================================
    # PHILOSOPHICAL CONTEXT
    # =========================================================================
    tradition: str | None = None
    original_source: str | None = None
    personal_interpretation: str | None = None

    # =========================================================================
    # EXPRESSIONS & APPLICATIONS
    # =========================================================================
    expressions: tuple[PrincipleExpression, ...] = ()
    key_behaviors: tuple[str, ...] = ()

    # =========================================================================
    # CONFLICTS & TENSIONS (authoring-time hints; cloned to instance)
    # =========================================================================
    potential_conflicts: tuple[str, ...] = ()
    conflicting_principles: tuple[str, ...] = ()
    resolution_strategies: tuple[str, ...] = ()

    # =========================================================================
    # AUTHORING REFLECTION (template-side narrative)
    # =========================================================================
    origin_story: str | None = None
    evolution_notes: str | None = None

    # =========================================================================
    # DISPLAY
    # =========================================================================

    def __str__(self) -> str:
        return (
            f"PrincipleTemplate(uid={self.uid}, title='{self.title}', "
            f"category={self.principle_category})"
        )

    def __repr__(self) -> str:
        return (
            f"PrincipleTemplate(uid='{self.uid}', title='{self.title}', "
            f"status={self.status}, principle_category={self.principle_category})"
        )
