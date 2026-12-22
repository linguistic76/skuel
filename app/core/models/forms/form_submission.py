"""
FormSubmission - User Response to a FormTemplate
=================================================

Frozen dataclass for user-submitted form data. Extends UserOwnedEntity
(not Submission) — stores structured JSON, not uploaded files.

Hierarchy:
    Entity (11 fields)
    └── UserOwnedEntity(Entity) +2 fields (user_uid, priority)
        └── FormSubmission(UserOwnedEntity) +5 fields

See: /docs/user-guides/form-submissions.md
"""

from dataclasses import dataclass
from typing import Any

from core.models.enums.entity_enums import EntityType
from core.models.user_owned_entity import UserOwnedEntity


@dataclass(frozen=True, kw_only=True)
class FormSubmission(UserOwnedEntity, entity_type=EntityType.FORM_SUBMISSION):
    """
    Immutable domain model for form submissions (EntityType.FORM_SUBMISSION).

    Stores structured form data as a dict, linked to a FormTemplate
    via RESPONDS_TO_FORM relationship.

    User-owned: requires user_uid.
    """

    # =========================================================================
    # FORM SUBMISSION FIELDS
    # =========================================================================
    form_template_uid: str | None = None
    # Who wrote it: the submitter, stamped by the submit door.
    created_by: str | None = None
    form_data: dict[str, Any] | None = None
    processed_content: str | None = None  # Flattened text for search/embedding
    template_schema_hash: str | None = None  # SHA-256 of template schema at submit time

    # =========================================================================
    # QUERIES
    # =========================================================================

    def has_data(self) -> bool:
        """Check if this submission has form data."""
        return self.form_data is not None and len(self.form_data) > 0

    # =========================================================================
    # DISPLAY
    # =========================================================================

    def __str__(self) -> str:
        return (
            f"FormSubmission(uid={self.uid}, title='{self.title}', "
            f"template={self.form_template_uid})"
        )

    def __repr__(self) -> str:
        return (
            f"FormSubmission(uid='{self.uid}', user_uid='{self.user_uid}', "
            f"form_template_uid='{self.form_template_uid}', status={self.status})"
        )
