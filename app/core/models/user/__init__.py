"""
User Models Module
==================

Domain models for users (User and its preferences, the boundary schemas).

Note: UserContext is a service-layer component.
Import from core.services.user for UserContext, UserContextBuilder, etc.
See ADR-030 for details.
"""

from .user import User, UserPreferences, create_user
from .user_request import DisplayNameUpdateRequest

__all__ = [
    "DisplayNameUpdateRequest",
    "User",
    "UserPreferences",
    "create_user",
]
