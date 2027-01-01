"""
Notification Model
==================

Frozen dataclass for in-app notifications stored as :Notification nodes in Neo4j.
Linked to users via (User)-[:HAS_NOTIFICATION]->(Notification).

Notifications are created by event handlers (e.g., when a teacher provides feedback)
and consumed by the navbar badge + /notifications page.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from core.models.enums.entity_enums import EntityType
from core.models.enums.notification_enums import NotificationType
from core.models.type_hints import UserUID
from core.utils.timestamp_helpers import now_utc


@dataclass(frozen=True)
class Notification:
    """
    In-app notification for a user.

    Graph pattern: (User)-[:HAS_NOTIFICATION]->(Notification)
    """

    uid: str
    user_uid: UserUID  # Recipient
    # ``None`` = a stored value this build does not know (written by another
    # build); the card renders it as a generic bell and still opens the source.
    notification_type: NotificationType | None
    title: str  # Short display title
    message: str  # Longer description
    source_uid: str  # The entity UID that triggered this notification
    source_type: EntityType  # Kind of entity source_uid points at
    read: bool = False
    created_at: datetime = field(default_factory=now_utc)
