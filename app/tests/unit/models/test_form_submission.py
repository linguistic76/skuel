"""Tests for FormSubmission domain model."""

import json

import pytest

from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.forms.form_submission import FormSubmission
from core.models.forms.form_submission_dto import FormSubmissionDTO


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


class TestFormSubmissionConversion:
    def test_to_dto(self):
        fs = FormSubmission(
            uid="fs_conv",
            title="Test",
            user_uid="user_1",
            form_template_uid="ft_1",
            form_data={"q1": "answer"},
            processed_content="q1: answer",
        )
        dto = fs.to_dto()
        assert isinstance(dto, FormSubmissionDTO)
        assert dto.uid == "fs_conv"
        assert dto.user_uid == "user_1"
        assert dto.form_template_uid == "ft_1"
        assert dto.form_data == {"q1": "answer"}
        assert dto.processed_content == "q1: answer"

    def test_from_dto(self):
        dto = FormSubmissionDTO(
            uid="fs_from_dto",
            title="From DTO",
            user_uid="user_2",
            form_template_uid="ft_2",
            form_data={"q1": "val"},
        )
        fs = FormSubmission._from_dto(dto)
        assert fs.uid == "fs_from_dto"
        assert fs.entity_type == EntityType.FORM_SUBMISSION
        assert fs.user_uid == "user_2"
        assert fs.form_template_uid == "ft_2"


class TestFormSubmissionDTOSerialization:
    def test_to_dict(self):
        dto = FormSubmissionDTO(
            uid="fs_ser",
            title="Test",
            user_uid="user_1",
            form_data={"q1": "answer"},
        )
        d = dto.to_dict()
        assert d["uid"] == "fs_ser"
        assert d["user_uid"] == "user_1"
        # form_data should be JSON string for Neo4j
        assert isinstance(d["form_data"], str)
        parsed = json.loads(d["form_data"])
        assert parsed["q1"] == "answer"

    def test_from_dict_json_string(self):
        data = {
            "uid": "fs_deser",
            "title": "Test",
            "user_uid": "user_1",
            "form_data": json.dumps({"q1": "answer"}),
            "form_template_uid": "ft_1",
        }
        dto = FormSubmissionDTO.from_dict(data)
        assert dto.uid == "fs_deser"
        assert isinstance(dto.form_data, dict)
        assert dto.form_data["q1"] == "answer"

    def test_from_dict_preserves_none_form_data(self):
        for data in (
            {"uid": "fs_none", "title": "Test", "user_uid": "user_1", "form_data": None},
            {"uid": "fs_absent", "title": "Test", "user_uid": "user_1"},
        ):
            dto = FormSubmissionDTO.from_dict(data)
            assert dto.form_data is None
            model = FormSubmission.from_dto(dto)
            assert model.form_data is None

    def test_to_dict_and_from_dict_preserve_empty_dict_form_data(self):
        dto = FormSubmissionDTO(
            uid="fs_empty_dict",
            title="Test",
            user_uid="user_1",
            form_data={},
        )
        d = dto.to_dict()
        assert d["form_data"] == "{}"
        restored = FormSubmissionDTO.from_dict(d)
        assert restored.form_data == {}
        assert FormSubmission.from_dto(restored).form_data == {}

    @pytest.mark.parametrize(
        "bad_form_data",
        [json.dumps("answer"), json.dumps(["a"]), json.dumps(42), 123],
    )
    def test_from_dict_rejects_non_object_form_data(self, bad_form_data):
        data = {
            "uid": "fs_bad",
            "title": "Test",
            "user_uid": "user_1",
            "form_data": bad_form_data,
        }
        with pytest.raises(ValueError, match="form_data"):
            FormSubmissionDTO.from_dict(data)


class TestFormSubmissionSchemaHash:
    def test_schema_hash_roundtrip(self):
        """template_schema_hash survives to_dto() / _from_dto() round-trip."""
        fs = FormSubmission(
            uid="fs_hash",
            title="Test",
            user_uid="user_1",
            form_template_uid="ft_1",
            form_data={"q1": "answer"},
            template_schema_hash="a" * 64,
        )
        dto = fs.to_dto()
        assert dto.template_schema_hash == "a" * 64
        restored = FormSubmission._from_dto(dto)
        assert restored.template_schema_hash == "a" * 64

    def test_schema_hash_default_none(self):
        fs = FormSubmission(uid="fs_no_hash", title="Test", user_uid="user_1")
        assert fs.template_schema_hash is None

    def test_schema_hash_in_dto_to_dict(self):
        dto = FormSubmissionDTO(
            uid="fs_dict",
            title="Test",
            template_schema_hash="b" * 64,
        )
        d = dto.to_dict()
        assert d["template_schema_hash"] == "b" * 64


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
