"""Tests for FormSubmission domain model."""

import json

import pytest

from adapters.persistence.neo4j.neo4j_mapper import (
    UnreadableStoredValueError,
    from_neo4j_node,
    to_neo4j_node,
)
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.forms.form_submission import FormSubmission
from tests.helpers.stored_node import STAMPS

_STORED = {
    "uid": "fs_stored",
    "title": "Test",
    "user_uid": "user_1",
    "entity_type": "form_submission",
    **STAMPS,
}


class TestFormSubmissionConstruction:
    """Test FormSubmission frozen dataclass construction."""

    def test_basic_construction(self):
        fs = FormSubmission(
            uid="fs_test_123",
            title="My Response",
            user_uid="user_1",
            form_template_uid="ft_test_456",
            form_data={"q1": "answer 1", "q2": "answer 2"},
        )
        assert fs.uid == "fs_test_123"
        assert fs.title == "My Response"
        assert fs.entity_type == EntityType.FORM_SUBMISSION
        assert fs.user_uid == "user_1"
        assert fs.form_template_uid == "ft_test_456"
        assert fs.form_data == {"q1": "answer 1", "q2": "answer 2"}

    def test_entity_type_mismatch_raises(self):
        """G6: a wrong entity_type fails loudly instead of being silently corrected."""
        with pytest.raises(ValueError, match="entity_type"):
            FormSubmission(
                uid="fs_force", title="Test", user_uid="user_1", entity_type=EntityType.TASK
            )

    def test_default_status_completed(self):
        """FormSubmissions default to COMPLETED status."""
        fs = FormSubmission(uid="fs_status", title="Test", user_uid="user_1")
        assert fs.status == EntityStatus.COMPLETED

    def test_default_visibility_private(self):
        """FormSubmission is user-owned — default visibility is PRIVATE."""
        fs = FormSubmission(uid="fs_vis", title="Test", user_uid="user_1")
        assert fs.visibility == Visibility.PRIVATE

    def test_has_data(self):
        fs = FormSubmission(
            uid="fs_data",
            title="Test",
            user_uid="user_1",
            form_data={"q1": "answer"},
        )
        assert fs.has_data() is True

    def test_has_data_empty(self):
        fs = FormSubmission(uid="fs_empty", title="Test", user_uid="user_1", form_data={})
        assert fs.has_data() is False

    def test_has_data_none(self):
        fs = FormSubmission(uid="fs_none", title="Test", user_uid="user_1")
        assert fs.has_data() is False


class TestFormSubmissionStorage:
    """The mapper stores a submission and reads it back."""

    def test_a_submission_round_trips_through_the_mapper(self):
        fs = FormSubmission(
            uid="fs_conv",
            title="Test",
            user_uid="user_1",
            form_template_uid="ft_1",
            form_data={"q1": "answer"},
            processed_content="q1: answer",
            template_schema_hash="a" * 64,
        )
        stored = to_neo4j_node(fs, FormSubmission)
        assert json.loads(stored["form_data"]) == {"q1": "answer"}
        assert stored["template_schema_hash"] == "a" * 64

        restored = from_neo4j_node(stored, FormSubmission)
        assert restored.entity_type is EntityType.FORM_SUBMISSION
        assert restored.user_uid == "user_1"
        assert restored.form_template_uid == "ft_1"
        assert restored.form_data == {"q1": "answer"}
        assert restored.processed_content == "q1: answer"
        assert restored.template_schema_hash == "a" * 64

    def test_stored_json_text_reads_as_a_dict(self):
        stored = {**_STORED, "form_data": json.dumps({"q1": "answer"})}
        assert from_neo4j_node(stored, FormSubmission).form_data == {"q1": "answer"}

    def test_a_null_or_absent_form_data_reads_as_none(self):
        assert from_neo4j_node({**_STORED, "form_data": None}, FormSubmission).form_data is None
        assert from_neo4j_node(_STORED, FormSubmission).form_data is None

    @pytest.mark.parametrize(
        "bad_form_data",
        [json.dumps("answer"), json.dumps(["a"]), json.dumps(42), 123],
    )
    def test_a_stored_form_data_that_is_no_object_is_refused(self, bad_form_data):
        with pytest.raises(UnreadableStoredValueError, match="form_data"):
            from_neo4j_node({**_STORED, "form_data": bad_form_data}, FormSubmission)

    def test_schema_hash_default_none(self):
        fs = FormSubmission(uid="fs_no_hash", title="Test", user_uid="user_1")
        assert fs.template_schema_hash is None


class TestFormSubmissionEntityType:
    """Test EntityType traits for FORM_SUBMISSION."""

    def test_user_owned(self):
        assert EntityType.FORM_SUBMISSION.requires_user_uid()

    def test_not_activity(self):
        assert not EntityType.FORM_SUBMISSION.is_activity()

    def test_is_derived(self):
        assert EntityType.FORM_SUBMISSION.is_derived()

    def test_content_origin(self):
        from core.models.enums.entity_enums import ContentOrigin

        assert EntityType.FORM_SUBMISSION.content_origin() == ContentOrigin.USER_CREATED

    def test_from_string(self):
        assert EntityType.from_string("form_submission") == EntityType.FORM_SUBMISSION
