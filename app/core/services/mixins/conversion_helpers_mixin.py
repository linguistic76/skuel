"""
Conversion Helpers Mixin
========================

Provides the property-map conversion and the user_uid validation helpers.

These are foundational methods used by other mixins and service methods. The
conversion reads a node's property map as a domain model; a backend read that
hands back the model needs none.

REQUIRES (Mixin Dependencies):
    - None - This is a foundational mixin with no dependencies

PROVIDES (Methods for Other Mixins):
    - _to_domain_model: Read a node's property map as a domain model
    - _to_domain_models: Read a list of property maps as domain models
    - _validate_required_user_uid: Validate presence of user_uid
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from core.models.protocols import DomainModelProtocol, DTOProtocol
from core.models.type_hints import Neo4jProperties, UserUID
from core.utils.dto_converters import (
    to_domain_model as _to_domain_model_fn,
)
from core.utils.dto_converters import (
    to_domain_models as _to_domain_models_fn,
)
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    import builtins


class ConversionHelpersMixin[T: DomainModelProtocol]:
    """
    Mixin providing the property-map conversion and validation helpers.

    These methods handle the common patterns of:
    - Reading a node's property map as a domain model, through the DTO and
      model classes each call is given
    - Validating required fields

    It reads no attribute of the composing class.
    """

    # ========================================================================
    # PROPERTY-MAP CONVERSION
    # ========================================================================
    # Mixin interface methods that delegate to standalone conversion functions

    def _to_domain_model(
        self, data: Neo4jProperties, dto_class: type[DTOProtocol], model_class: type[T]
    ) -> T:
        """Read a node's property map as a domain model, through the DTO layer."""
        return _to_domain_model_fn(data, dto_class, model_class)

    def _to_domain_models(
        self,
        data_list: Sequence[Neo4jProperties],
        dto_class: type[DTOProtocol],
        model_class: type[T],
    ) -> builtins.list[T]:
        """Read a list of property maps as domain models."""
        return _to_domain_models_fn(data_list, dto_class, model_class)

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
    _protocol_check: type[ConversionOperations[Any]] = ConversionHelpersMixin
