"""
Askesis Application Models
==========================

The domain model for Askesis — the AI tutor/assistant.

`Askesis` is the immutable representation of a user's personalised assistant:
learned preferences, per-domain expertise, and intelligence metrics. The
Pydantic requests that create and change one are in `askesis_request.py`.
"""

__version__ = "2.1"

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from core.models.askesis.askesis_request import AskesisCreateRequest
from core.models.enums import GuidanceMode
from core.models.enums.askesis_enums import QueryComplexity
from core.models.type_hints import UserUID
from core.utils.timestamp_helpers import as_utc, now_utc
from core.utils.uid_generator import UIDGenerator


def _utcnow() -> Any:
    """Factory function for datetime.now(timezone.utc)"""
    return datetime.now(UTC)


# ============================================================================
# ASKESIS DOMAIN MODEL
# ============================================================================


@dataclass(frozen=True, kw_only=True)
class Askesis:
    """
    Immutable Askesis domain model - AI Learning Assistant instance.

    Represents a personalized AI assistant that learns user preferences,
    domain expertise, and provides intelligent guidance across domains.
    """

    # Identity
    uid: str
    user_uid: UserUID
    name: str = "Askesis"  # Fixed: string value, not tuple
    version: str = "1.0"

    # Intelligence Metrics
    intelligence_confidence: float = 0.5  # 0.0 to 1.0
    total_conversations: int = 0  # Fixed: int value, not tuple
    total_domain_integrations: int = 0  # Fixed: int value, not tuple
    integration_success_rate: float = 0.0  # Fixed: float value, not tuple
    pattern_recognition_accuracy: float = 0.0  # Fixed: float value, not tuple
    proactive_guidance_success_rate: float = 0.0

    # User Preferences (learned)
    preferred_guidance_mode: GuidanceMode = GuidanceMode.DIRECT  # Fixed: enum value, not tuple
    preferred_complexity_level: QueryComplexity = (
        QueryComplexity.MODERATE
    )  # Fixed: enum value, not tuple
    response_preferences: tuple[tuple[str, float], ...] = ()  # Immutable dict as tuple of tuples

    # Domain Knowledge (immutable collections)
    domain_expertise_levels: tuple[
        tuple[str, float], ...
    ] = ()  # Fixed: empty tuple, not nested ((),)
    domain_usage_patterns: tuple[
        tuple[str, float], ...
    ] = ()  # Fixed: empty tuple, not nested ((),)
    cross_domain_synergies: tuple[tuple[str, float], ...] = ()

    # Learning State (immutable lists as tuples)
    active_learning_areas: tuple[str, ...] = ()  # Fixed: empty tuple, not nested ((),)
    knowledge_gaps: tuple[str, ...] = ()  # Fixed: empty tuple, not nested ((),)
    optimization_opportunities: tuple[str, ...] = ()

    # Metadata
    created_at: datetime = field(default_factory=_utcnow)  # Fixed: field, not tuple-wrapped
    updated_at: datetime = field(default_factory=_utcnow)
    last_interaction: datetime | None = None
    last_intelligence_update: datetime | None = None

    # ========================================================================
    # BUSINESS LOGIC METHODS
    # ========================================================================

    def get_expertise_level(self, domain: str) -> float:
        """Get user's expertise level in a specific domain (0.0 to 1.0)."""
        expertise_dict = dict(self.domain_expertise_levels)
        return expertise_dict.get(domain, 0.0)

    def get_domain_synergy(self, domain_pair: str) -> float:
        """Get synergy score between two domains."""
        synergy_dict = dict(self.cross_domain_synergies)
        return synergy_dict.get(domain_pair, 0.0)

    def is_learning_area_active(self, area: str) -> bool:
        """Check if an area is currently being actively learned."""
        return area in self.active_learning_areas

    def has_knowledge_gap(self, gap: str) -> bool:
        """Check if a specific knowledge gap exists."""
        return gap in self.knowledge_gaps

    def get_overall_intelligence_score(self) -> float:
        """Calculate overall AI intelligence score (0.0 to 1.0)."""
        metrics = [
            self.intelligence_confidence,
            self.integration_success_rate,
            self.pattern_recognition_accuracy,
            self.proactive_guidance_success_rate,
        ]
        return sum(metrics) / len(metrics) if metrics else 0.0

    def needs_intelligence_update(self, hours_threshold: int = 24) -> bool:
        """Check if intelligence metrics need updating."""
        if not self.last_intelligence_update:
            return True

        hours_since_update = (
            now_utc() - as_utc(self.last_intelligence_update)
        ).total_seconds() / 3600
        return hours_since_update >= hours_threshold

    @classmethod
    def from_request(cls, request: AskesisCreateRequest, *, user_uid: UserUID) -> Askesis:
        """A new Askesis for ``user_uid``, named and set as the request asks, with a fresh uid.

        The request holds a mode it was given as the mode's value, and one left at its
        default as the member (``use_enum_values``); the model holds the member.
        """
        return cls(
            uid=UIDGenerator.generate_random_uid("askesis"),
            user_uid=user_uid,
            name=request.name,
            version=request.version,
            preferred_guidance_mode=GuidanceMode(request.preferred_guidance_mode),
            preferred_complexity_level=QueryComplexity(request.preferred_complexity_level),
        )
