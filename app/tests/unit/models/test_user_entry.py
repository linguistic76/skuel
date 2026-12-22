"""Tests for UserEntry domain model (ADR-054)."""

import hashlib
from dataclasses import FrozenInstanceError, fields
from datetime import datetime

import pytest

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.enums.pipeline import Pipeline
from core.models.enums.user_entry_enums import SubmissionModality
from core.models.user_entry.user_entry import UserEntry, periodic_note_uid
from core.utils.uid_grammar import UidVerdict, classify, exemptions_for
from tests.helpers.stored_node import STAMPS


class TestUserEntryConstruction:
    """UserEntry frozen-dataclass construction and __post_init__ behavior."""

    def test_basic_construction(self):
        entry = UserEntry(
            uid="ue_test_123",
            title="My Submission",
            user_uid="user_1",
        )
        assert entry.uid == "ue_test_123"
        assert entry.title == "My Submission"
        assert entry.user_uid == "user_1"
        assert entry.entity_type == EntityType.USER_ENTRY

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            UserEntry(uid="ue_force", title="Test", user_uid="user_1", entity_type=EntityType.TASK)

    def test_default_pipeline_none(self):
        entry = UserEntry(uid="ue_p", title="Test", user_uid="user_1")
        assert entry.pipeline == Pipeline.NONE

    def test_default_visibility_private(self):
        entry = UserEntry(uid="ue_v", title="Test", user_uid="user_1")
        assert entry.visibility == Visibility.PRIVATE

    def test_file_fields_default_none(self):
        entry = UserEntry(uid="ue_f", title="Test", user_uid="user_1")
        assert entry.original_filename is None
        assert entry.file_path is None
        assert entry.file_size is None
        assert entry.file_type is None

    def test_processing_fields_default_none(self):
        entry = UserEntry(uid="ue_proc", title="Test", user_uid="user_1")
        assert entry.processing_started_at is None
        assert entry.processing_completed_at is None
        assert entry.processing_error is None
        assert entry.processed_content is None
        assert entry.instructions is None
        assert entry.max_retention is None

    def test_modality_default_none(self):
        entry = UserEntry(uid="ue_m", title="Test", user_uid="user_1")
        assert entry.modality is None

    def test_is_frozen(self):
        entry = UserEntry(uid="ue_frozen", title="Test", user_uid="user_1")
        with pytest.raises(FrozenInstanceError):
            entry.title = "Changed"  # type: ignore[misc]

    def test_no_revision_number_field(self):
        """revision_number lives on the FULFILLS_EXERCISE edge, not the node."""
        field_names = {f.name for f in fields(UserEntry)}
        assert "revision_number" not in field_names


class TestUserEntryPipeline:
    """pipeline discriminator drives dispatch."""

    @pytest.mark.parametrize(
        "pipeline",
        [
            Pipeline.NONE,
            Pipeline.TRANSCRIBE,
            Pipeline.TRANSCRIBE_AND_STRUCTURE,
            Pipeline.LLM_SUMMARY,
            Pipeline.TEACHER_REVIEW,
        ],
    )
    def test_pipeline_roundtrip(self, pipeline: Pipeline):
        entry = UserEntry(
            uid=f"ue_{pipeline.value}",
            title="Test",
            user_uid="user_1",
            pipeline=pipeline,
        )
        assert entry.pipeline == pipeline


class TestUserEntryHelpers:
    """Helper methods."""

    def test_get_processing_duration_none_when_incomplete(self):
        entry = UserEntry(uid="ue_d1", title="Test", user_uid="user_1")
        assert entry.get_processing_duration() is None

    def test_get_processing_duration_computed(self):
        started = datetime(2026, 4, 14, 10, 0, 0)
        completed = datetime(2026, 4, 14, 10, 0, 30)
        entry = UserEntry(
            uid="ue_d2",
            title="Test",
            user_uid="user_1",
            processing_started_at=started,
            processing_completed_at=completed,
        )
        assert entry.get_processing_duration() == 30.0

    def test_get_summary_truncates(self):
        long = "x" * 500
        entry = UserEntry(uid="ue_sum", title="T", user_uid="user_1", content=long)
        result = entry.get_summary(max_length=50)
        assert len(result) == 50
        assert result.endswith("...")

    def test_get_summary_prefers_content_over_processed(self):
        entry = UserEntry(
            uid="ue_sum2",
            title="T",
            user_uid="user_1",
            content="raw content",
            processed_content="processed version",
        )
        assert entry.get_summary() == "raw content"


class TestPeriodicNoteUid:
    """A periodic note's uid is a generated uid hashed from owner, kind and period."""

    def test_it_is_the_hashed_uid_of_kind_owner_and_period(self):
        digest = hashlib.sha256(b"daily\0user_1\0" + b"2026-10-23").hexdigest()[:16]
        assert periodic_note_uid("daily", "user_1", "2026-10-23") == f"ue_{digest}"

    def test_it_fits_the_grammar(self):
        uid = periodic_note_uid("weekly", "user_1", "2026-W43")
        assert classify(uid) is UidVerdict.FITS
        assert exemptions_for(uid) == ()

    @pytest.mark.parametrize(
        "other",
        [
            ("daily", "user_2", "2026-10-23"),
            ("weekly", "user_1", "2026-10-23"),
            ("daily", "user_1", "2026-10-24"),
        ],
    )
    def test_each_part_names_a_different_note(self, other):
        assert periodic_note_uid("daily", "user_1", "2026-10-23") != periodic_note_uid(*other)


class TestUserEntryStorage:
    """The mapper stores an entry and reads it back."""

    def test_an_entry_round_trips_through_the_mapper(self):
        entry = UserEntry(
            uid="ue_rt",
            title="Roundtrip",
            user_uid="user_1",
            content="Some content",
            pipeline=Pipeline.TEACHER_REVIEW,
            modality=SubmissionModality.FILE_UPLOAD,
            original_filename="essay.md",
            file_size=1024,
            instructions="summarize in 3 bullets",
        )
        stored = to_neo4j_node(entry, UserEntry)
        assert stored["pipeline"] == "teacher_review"

        restored = from_neo4j_node(stored, UserEntry)
        assert restored.entity_type is EntityType.USER_ENTRY
        assert restored.pipeline is Pipeline.TEACHER_REVIEW
        assert restored.modality is SubmissionModality.FILE_UPLOAD
        assert restored.original_filename == "essay.md"
        assert restored.file_size == 1024
        assert restored.instructions == "summarize in 3 bullets"

    def test_a_stored_entry_reads_its_pipeline_and_status(self):
        stored = {
            "uid": "ue_back",
            "title": "Back",
            "user_uid": "user_1",
            "entity_type": "user_entry",
            "status": "submitted",
            "pipeline": "transcribe",
            **STAMPS,
        }
        entry = from_neo4j_node(stored, UserEntry)
        assert entry.pipeline is Pipeline.TRANSCRIBE
        assert entry.status is EntityStatus.SUBMITTED


class TestFrozenSubmission:
    """What a teacher or a reader was handed is never edited in place (R9)."""

    @pytest.mark.parametrize(
        "entry",
        [
            UserEntry(uid="ue_t", title="T", user_uid="u", turn_in_exercise_uid="ex_1"),
            UserEntry(uid="ue_c", title="C", user_uid="u", submitted_from_uid="ue.vault.n"),
            UserEntry(uid="ue_r", title="R", user_uid="u", pipeline=Pipeline.TEACHER_REVIEW),
        ],
    )
    def test_a_turn_in_a_copy_and_a_feedback_request_are_frozen(self, entry):
        assert entry.is_frozen_submission()

    @pytest.mark.parametrize("pipeline", [Pipeline.NONE, Pipeline.KNOWLEDGE, Pipeline.LLM_SUMMARY])
    def test_a_living_note_is_not(self, pipeline):
        entry = UserEntry(
            uid="ue.vault.n",
            title="N",
            user_uid="u",
            pipeline=pipeline,
            fulfills_exercise_uid="ex_1",
        )
        assert not entry.is_frozen_submission()
