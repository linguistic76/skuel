"""
Transcription Enums - Single Source of Truth
=============================================

Per One Path Forward: One definition, imported everywhere.
"""

from enum import StrEnum


class TranscriptionStatus(StrEnum):
    """Processing status for transcription."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

    def is_terminal(self) -> bool:
        """Check if status is terminal (no more processing)."""
        return self in (TranscriptionStatus.COMPLETED, TranscriptionStatus.FAILED)

    def can_retry(self) -> bool:
        """Check if transcription can be retried."""
        return self == TranscriptionStatus.FAILED


class BatchFileStatus(StrEnum):
    """What a batch transcription did with one audio file (the API's ``status`` values)."""

    SUCCESS = "success"
    SKIPPED = "skipped"
    FAILED = "failed"
