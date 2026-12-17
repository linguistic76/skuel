"""
Group Domain Models
====================

The Group model (teacher-student class management).

See: /docs/decisions/ADR-040-teacher-exercise-workflow.md
"""

from core.models.group.group import (
    Group,
    create_group,
)

__all__ = [
    "Group",
    "create_group",
]
