"""
Analytics Models Package
========================

The analytics report's frozen model and the Pydantic request a door validates.
"""

from core.models.analytics.analytics import AnalyticsSummary
from core.models.analytics.analytics_report_request import WeeklyPlanningRequest

__all__ = [
    # Domain models
    "AnalyticsSummary",
    # Request models (Pydantic)
    "WeeklyPlanningRequest",
]
