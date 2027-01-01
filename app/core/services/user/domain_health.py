"""Domain health status calculators.

Business rules for determining the health status ("healthy", "warning", "critical")
of each activity domain based on entity counts.

These are pure functions — no I/O, no service calls.

See: /docs/patterns/UI_COMPONENT_PATTERNS.md
"""

from dataclasses import dataclass


@dataclass
class DomainStatus:
    """Calculate health status for each domain from entity counts."""

    @staticmethod
    def calculate_tasks_status(
        overdue_count: int,
        blocked_count: int,
    ) -> str:
        """Calculate tasks domain health status."""
        if overdue_count > 3 or blocked_count > 5:
            return "critical"
        elif overdue_count > 0 or blocked_count > 0:
            return "warning"
        return "healthy"

    @staticmethod
    def calculate_habits_status(at_risk_count: int) -> str:
        """Calculate habits domain health status."""
        if at_risk_count > 2:
            return "critical"
        elif at_risk_count > 0:
            return "warning"
        return "healthy"

    @staticmethod
    def calculate_goals_status(
        at_risk_count: int,
        stalled_count: int,
    ) -> str:
        """Calculate goals domain health status."""
        if at_risk_count > 0:
            return "critical"
        elif stalled_count > 0:
            return "warning"
        return "healthy"

    @staticmethod
    def calculate_events_status(missed_count: int) -> str:
        """Calculate events domain health status from missed events in the 7-day window.

        More than 2 missed events is critical (red), 1-2 is warning (amber), and 0 is
        healthy (green).
        """
        if missed_count > 2:
            return "critical"
        if missed_count > 0:
            return "warning"
        return "healthy"

    @staticmethod
    def calculate_principles_status(
        aligned_count: int,
        against_count: int,
    ) -> str:
        """Calculate principles domain health status."""
        if against_count > aligned_count:
            return "critical"
        elif aligned_count == 0 and against_count == 0:
            return "healthy"  # No decisions yet
        elif aligned_count < against_count * 2:
            return "warning"
        return "healthy"

    @staticmethod
    def calculate_choices_status(pending_count: int) -> str:
        """Calculate choices domain health status."""
        if pending_count > 5:
            return "critical"
        elif pending_count > 0:
            return "warning"
        return "healthy"


__all__ = ["DomainStatus"]
