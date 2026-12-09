"""
FormSubmissionDTO - Transfer Tier for FormSubmission
====================================================

Mutable DTO extending UserOwnedDTO with form submission fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.models.enum_field_registry import enum_fields_for
from core.models.enums.entity_enums import EntityType
from core.models.user_owned_dto import UserOwnedDTO


@dataclass
class FormSubmissionDTO(UserOwnedDTO):
    """Mutable DTO for FormSubmission entities."""

    # Honest leaf default (base EntityDTO requires entity_type — G6).
    entity_type: EntityType = field(default=EntityType.FORM_SUBMISSION, kw_only=True)

    # =========================================================================
    # FORM SUBMISSION FIELDS
    # =========================================================================
    form_template_uid: str | None = None
    form_data: dict[str, Any] | None = field(default=None)
    processed_content: str | None = None
    template_schema_hash: str | None = None

    # =========================================================================
    # SERIALIZATION
    # =========================================================================

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary using generic helper."""
        import json

        from core.models.dto_helpers import dto_to_dict

        data = dto_to_dict(
            self,
            enum_fields=["entity_type", "status", "domain", "visibility", "priority"],
            datetime_fields=["created_at", "updated_at"],
        )
        data["form_data"] = json.dumps(self.form_data) if self.form_data is not None else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FormSubmissionDTO:
        """Create DTO from dictionary (from database)."""
        from core.models.dto_helpers import dto_from_dict

        return dto_from_dict(
            cls,
            data,
            field_readers={"form_data": _read_optional_form_data},
            enum_fields=enum_fields_for(
                "entity_type", "status", "domain", "visibility", "priority"
            ),
            datetime_fields=["created_at", "updated_at"],
            list_fields=["tags"],
            dict_fields=["metadata"],
        )

    def __eq__(self, other: object) -> bool:
        """Equality based on UID."""
        if not isinstance(other, FormSubmissionDTO):
            return False
        return self.uid == other.uid


def _read_optional_form_data(value: object) -> dict[str, object] | None:
    """Read nullable form_data from a dict or JSON object string."""
    from core.models.dto_helpers import read_json_text

    decoded = read_json_text(value)
    if decoded is None:
        return None
    if not isinstance(decoded, dict):
        raise ValueError("Field 'form_data': stored JSON is not an object")
    return decoded
