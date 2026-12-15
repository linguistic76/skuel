"""
Conversion Helpers Mixin
========================

Provides the user_uid validation helper. A backend read hands a service the
model, so the mixin converts nothing.

REQUIRES (Mixin Dependencies):
    - None - This is a foundational mixin with no dependencies

PROVIDES (Methods for Other Mixins):
    - _validate_required_user_uid: Validate presence of user_uid
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models.type_hints import UserUID
from core.utils.result_simplified import Errors, Result


class ConversionHelpersMixin:
    """
    Mixin providing the validation helper.

    It reads no attribute of the composing class.
    """

    # ========================================================================
    # VALIDATION
    # ========================================================================

    def _validate_required_user_uid(self, user_uid: UserUID | None, operation: str) -> Result[None]:
        """
        Validate that user_uid is present for an operation.

        Common pattern across all Activity domain create methods.

        Args:
            user_uid: The user UID to validate
            operation: Operation name for error message (e.g., "task creation")

        Returns:
            Result.ok(None) if valid, Result.fail() if user_uid is missing.

        Example:
            validation = self._validate_required_user_uid(user_uid, "task creation")
            if validation.is_error:
                return Result.fail(validation)
        """
        if not user_uid:
            return Result.fail(
                Errors.validation(
                    message=f"user_uid is required for {operation}",
                    field="user_uid",
                    value=user_uid,
                )
            )
        return Result.ok(None)


# ============================================================================
# PROTOCOL COMPLIANCE VERIFICATION
# ============================================================================
# This block ensures ConversionHelpersMixin stays in sync with the
# ConversionOperations protocol. Any signature mismatch will cause a
# type error during MyPy static analysis (zero runtime cost).
#
# To verify compliance:
# uv run mypy core/services/mixins/conversion_helpers_mixin.py
#
# See: /docs/investigations/PROTOCOL_MIXIN_ALIGNMENT_SOLUTIONS.md
# ============================================================================
if TYPE_CHECKING:
    from core.ports.base_service_interface import ConversionOperations

    # Structural subtyping check - verifies method signatures match
    # If this line fails type-checking, the mixin and protocol are out of sync
    _protocol_check: type[ConversionOperations] = ConversionHelpersMixin
