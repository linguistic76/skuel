"""
Progress Domain Models
======================

User progress tracking across all domains (learning, tasks, habits, goals).
"""

from core.models.progress.user_progress import ProgressAggregate, UserProgress

__all__ = ["ProgressAggregate", "UserProgress"]
