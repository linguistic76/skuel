"""Tests for UserEntryProcessingService active-pipeline wiring (ADR-054).

Covers TRANSCRIBE, LLM_SUMMARY, and TRANSCRIBE_AND_STRUCTURE: success paths,
adapter/LLM failures, and missing-dependency guards. The dispatcher is
driven with mocked ``DeepgramAdapter`` + ``UnifiedLLMCaller`` +
``InstructionResolver`` + ``UserEntryService`` to keep the test fully unit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
import time_machine

from core.events.base import BaseEvent
from core.events.knowledge_substance_events import KnowledgeReflectedInEntry
from core.events.user_entry_events import UserEntryProcessingFailed
from core.models.enums.entity_enums import EntityStatus
from core.models.enums.pipeline import Pipeline
from core.models.enums.user_entry_enums import EnrichmentMode
from core.models.user_entry.user_entry import PERIODIC_NOTE_KINDS, UserEntry
from core.ports.output_generator_protocols import OutputInstruction
from core.services.dsl import ActivityExtractionResult, DSLTransformResult
from core.services.dsl.activity_extractor import ExtractedByVaultId, normalized_line_hash
from core.services.user_entry.user_entry_processing_service import (
    UserEntryProcessingService,
)
from core.services.user_entry.user_entry_service import AppliedKnowledgeLinks, ShareOutcome
from core.utils.result_simplified import ErrorCategory, Errors, Result

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@dataclass
class _FakeTranscriptionResult:
    transcript_text: str
    confidence_score: float = 0.95
    duration_seconds: float = 1.0
    word_count: int = 3


@pytest.fixture
def audio_path(tmp_path: Path) -> str:
    """An audio file the pipeline reads before it hands the bytes to the adapter."""
    path = tmp_path / "audio.mp3"
    path.write_bytes(b"audio")
    return str(path)


def _make_entry(
    pipeline: Pipeline,
    *,
    file_path: str | None = None,
    content: str | None = None,
    metadata: dict | None = None,
) -> UserEntry:
    return UserEntry(
        uid=f"ue_{pipeline.value}",
        title=f"Entry {pipeline.value}",
        user_uid="user_1",
        pipeline=pipeline,
        file_path=file_path,
        content=content,
        metadata=metadata or {},
    )


VAULT_NOTE = {"vault_file_path": "/vault/periodic_notes/2026-09-15.md"}


def _make_vault_entry(content: str) -> UserEntry:
    """An EXTRACT_ACTIVITIES entry ingested from a vault file — the only kind
    the move / revival branch and the Guard-4 edge write apply to."""
    return _make_entry(Pipeline.EXTRACT_ACTIVITIES, content=content, metadata=dict(VAULT_NOTE))


def _instruction(prompt_text: str = "PROMPT: {content}") -> OutputInstruction:
    return OutputInstruction(
        prompt_text=prompt_text,
        source="template",
        model="gpt-4o-mini",
        temperature=0.7,
        max_tokens=4000,
    )


def _make_dispatcher(
    *,
    entry_service: MagicMock | None = None,
    transcription_adapter: MagicMock | None = None,
    llm_caller: MagicMock | None = None,
    instruction_resolver: MagicMock | None = None,
    event_bus: MagicMock | None = None,
    user_service: MagicMock | None = None,
) -> UserEntryProcessingService:
    return UserEntryProcessingService(
        entry_service=entry_service or MagicMock(),
        transcription_adapter=transcription_adapter,
        llm_caller=llm_caller,
        instruction_resolver=instruction_resolver,
        event_bus=event_bus,
        user_service=user_service or _user_service_in(ZoneInfo("UTC")),
    )


def _user_service_in(zone: ZoneInfo) -> MagicMock:
    """A user service whose every user lives in ``zone``."""
    svc = MagicMock()
    svc.get_user_zone = AsyncMock(return_value=Result.ok(zone))
    return svc


def _entry_service_with_updated(updated_entry: UserEntry) -> MagicMock:
    svc = MagicMock()
    svc.update_processed_content = AsyncMock(return_value=Result.ok(updated_entry))
    svc.update_processing_state = AsyncMock(return_value=Result.ok(updated_entry))
    svc.create_entry = AsyncMock()
    return svc


# ---------------------------------------------------------------------------
# TRANSCRIBE
# ---------------------------------------------------------------------------


class TestTranscribe:
    @pytest.mark.asyncio
    async def test_success_updates_processed_content(self, audio_path: str):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=audio_path)
        updated = _make_entry(Pipeline.TRANSCRIBE, file_path=audio_path)
        svc = _entry_service_with_updated(updated)

        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.ok(_FakeTranscriptionResult(transcript_text="hello world"))
        )

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
        )
        result = await dispatcher.process(entry)

        assert result.is_ok
        adapter.transcribe.assert_awaited_once_with(b"audio", "audio.mp3")
        svc.update_processed_content.assert_awaited_once_with(
            uid=entry.uid,
            processed_content="hello world",
        )

    @pytest.mark.asyncio
    async def test_missing_adapter_fails_business_rule(self, audio_path: str):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=audio_path)
        svc = _entry_service_with_updated(entry)

        dispatcher = _make_dispatcher(entry_service=svc, transcription_adapter=None)
        result = await dispatcher.process(entry)

        assert result.is_error
        svc.update_processing_state.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_missing_file_path_validation_error(self):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=None)
        svc = _entry_service_with_updated(entry)
        adapter = MagicMock()
        adapter.transcribe = AsyncMock()

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
        )
        result = await dispatcher.process(entry)

        assert result.is_error
        adapter.transcribe.assert_not_awaited()
        svc.update_processing_state.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_an_audio_file_that_is_gone_is_the_clients_failure(self, tmp_path):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=str(tmp_path / "gone.mp3"))
        svc = _entry_service_with_updated(entry)
        adapter = MagicMock()
        adapter.transcribe = AsyncMock()

        dispatcher = _make_dispatcher(entry_service=svc, transcription_adapter=adapter)
        result = await dispatcher.process(entry)

        assert result.is_error
        assert result.expect_error().category is ErrorCategory.VALIDATION
        adapter.transcribe.assert_not_awaited()
        svc.update_processing_state.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_an_audio_path_through_a_file_is_the_clients_failure(self, tmp_path):
        (tmp_path / "recordings").write_text("a file where a folder was")
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=str(tmp_path / "recordings" / "a.mp3"))
        svc = _entry_service_with_updated(entry)
        adapter = MagicMock()
        adapter.transcribe = AsyncMock()

        dispatcher = _make_dispatcher(entry_service=svc, transcription_adapter=adapter)
        result = await dispatcher.process(entry)

        assert result.expect_error().category is ErrorCategory.VALIDATION
        adapter.transcribe.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_an_audio_path_no_file_can_be_at_is_the_clients_failure(self, tmp_path):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=str(tmp_path / ("x" * 300)))
        svc = _entry_service_with_updated(entry)
        adapter = MagicMock()
        adapter.transcribe = AsyncMock()

        dispatcher = _make_dispatcher(entry_service=svc, transcription_adapter=adapter)
        result = await dispatcher.process(entry)

        assert result.expect_error().category is ErrorCategory.VALIDATION
        adapter.transcribe.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_adapter_failure_marks_entry_failed(self, audio_path: str):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=audio_path)
        svc = _entry_service_with_updated(entry)

        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.fail(Errors.integration(service="deepgram", message="API down"))
        )

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
        )
        result = await dispatcher.process(entry)

        assert result.is_error
        svc.update_processed_content.assert_not_awaited()
        svc.update_processing_state.assert_awaited_once()
        update_args = svc.update_processing_state.await_args
        assert update_args.args[1]["status"] == EntityStatus.FAILED.value
        assert "API down" in update_args.args[1]["processing_error"]


# ---------------------------------------------------------------------------
# LLM_SUMMARY
# ---------------------------------------------------------------------------


class TestLlmSummary:
    @pytest.mark.asyncio
    async def test_success_updates_processed_content(self):
        entry = _make_entry(Pipeline.LLM_SUMMARY, content="raw body")
        updated = _make_entry(Pipeline.LLM_SUMMARY, content="raw body")
        svc = _entry_service_with_updated(updated)

        resolver = MagicMock()
        resolver.resolve = MagicMock(return_value=Result.ok(_instruction()))

        llm = MagicMock()
        llm.generate = AsyncMock(return_value=Result.ok("SUMMARY"))

        dispatcher = _make_dispatcher(
            entry_service=svc,
            llm_caller=llm,
            instruction_resolver=resolver,
        )
        result = await dispatcher.process(entry, instructions="be concise")

        assert result.is_ok
        resolver.resolve.assert_called_once()
        kwargs = resolver.resolve.call_args.kwargs
        assert kwargs["custom_instructions"] == "be concise"
        assert kwargs["enrichment_mode"] == EnrichmentMode.ACTIVITY_TRACKING
        # prompt_text "{content}" should have been substituted before call
        llm.generate.assert_awaited_once()
        assert "raw body" in llm.generate.await_args.kwargs["prompt"]
        svc.update_processed_content.assert_awaited_once_with(
            uid=entry.uid,
            processed_content="SUMMARY",
        )

    @pytest.mark.asyncio
    async def test_no_llm_caller_fails_tier_rule(self):
        entry = _make_entry(Pipeline.LLM_SUMMARY, content="raw")
        svc = _entry_service_with_updated(entry)

        dispatcher = _make_dispatcher(
            entry_service=svc,
            llm_caller=None,
            instruction_resolver=MagicMock(),
        )
        result = await dispatcher.process(entry)

        assert result.is_error
        err = result.expect_error()
        assert "llm_tier_required" in str(err.details) or "llm" in str(err).lower()
        svc.update_processing_state.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_missing_content_validation_error(self):
        entry = _make_entry(Pipeline.LLM_SUMMARY, content=None)
        svc = _entry_service_with_updated(entry)

        resolver = MagicMock()
        llm = MagicMock()
        llm.generate = AsyncMock()

        dispatcher = _make_dispatcher(
            entry_service=svc,
            llm_caller=llm,
            instruction_resolver=resolver,
        )
        result = await dispatcher.process(entry)

        assert result.is_error
        llm.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_llm_failure_marks_entry_failed(self):
        entry = _make_entry(Pipeline.LLM_SUMMARY, content="raw")
        svc = _entry_service_with_updated(entry)

        resolver = MagicMock()
        resolver.resolve = MagicMock(return_value=Result.ok(_instruction()))

        llm = MagicMock()
        llm.generate = AsyncMock(
            return_value=Result.fail(Errors.integration(service="llm", message="rate limited"))
        )

        dispatcher = _make_dispatcher(
            entry_service=svc,
            llm_caller=llm,
            instruction_resolver=resolver,
        )
        result = await dispatcher.process(entry)

        assert result.is_error
        svc.update_processed_content.assert_not_awaited()
        svc.update_processing_state.assert_awaited_once()
        assert svc.update_processing_state.await_args.args[1]["status"] == EntityStatus.FAILED.value


# ---------------------------------------------------------------------------
# TRANSCRIBE_AND_STRUCTURE
# ---------------------------------------------------------------------------


class TestTranscribeAndStructure:
    @pytest.mark.asyncio
    async def test_success_creates_structured_child_entry(self, audio_path: str):
        source = _make_entry(
            Pipeline.TRANSCRIBE_AND_STRUCTURE,
            file_path=audio_path,
        )
        updated_source = _make_entry(
            Pipeline.TRANSCRIBE_AND_STRUCTURE,
            file_path=audio_path,
        )
        child = _make_entry(Pipeline.NONE)

        svc = _entry_service_with_updated(updated_source)
        svc.create_entry = AsyncMock(return_value=Result.ok((child, ShareOutcome())))

        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.ok(_FakeTranscriptionResult(transcript_text="raw transcript"))
        )

        resolver = MagicMock()
        resolver.resolve = MagicMock(return_value=Result.ok(_instruction()))

        llm = MagicMock()
        llm.generate = AsyncMock(return_value=Result.ok("structured output"))

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
            llm_caller=llm,
            instruction_resolver=resolver,
        )
        result = await dispatcher.process(source)

        assert result.is_ok
        adapter.transcribe.assert_awaited_once()
        svc.update_processed_content.assert_awaited_once_with(
            uid=source.uid,
            processed_content="raw transcript",
        )
        llm.generate.assert_awaited_once()
        svc.create_entry.assert_awaited_once()
        child_req = svc.create_entry.await_args.kwargs["request"]
        assert child_req.pipeline == Pipeline.NONE
        assert child_req.content == "structured output"
        assert child_req.transforms_of_uid == source.uid
        assert svc.create_entry.await_args.kwargs["user_uid"] == source.user_uid

    @pytest.mark.asyncio
    async def test_transcription_failure_aborts_structuring(self, audio_path: str):
        source = _make_entry(
            Pipeline.TRANSCRIBE_AND_STRUCTURE,
            file_path=audio_path,
        )
        svc = _entry_service_with_updated(source)

        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.fail(Errors.integration(service="deepgram", message="boom"))
        )
        resolver = MagicMock()
        llm = MagicMock()
        llm.generate = AsyncMock()

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
            llm_caller=llm,
            instruction_resolver=resolver,
        )
        result = await dispatcher.process(source)

        assert result.is_error
        llm.generate.assert_not_awaited()
        svc.create_entry.assert_not_awaited()
        svc.update_processing_state.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_llm_failure_after_transcript_still_marks_failed(self, audio_path: str):
        source = _make_entry(
            Pipeline.TRANSCRIBE_AND_STRUCTURE,
            file_path=audio_path,
        )
        updated_source = _make_entry(
            Pipeline.TRANSCRIBE_AND_STRUCTURE,
            file_path=audio_path,
        )
        svc = _entry_service_with_updated(updated_source)

        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.ok(_FakeTranscriptionResult(transcript_text="raw"))
        )
        resolver = MagicMock()
        resolver.resolve = MagicMock(return_value=Result.ok(_instruction()))
        llm = MagicMock()
        llm.generate = AsyncMock(
            return_value=Result.fail(Errors.integration(service="llm", message="nope"))
        )

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
            llm_caller=llm,
            instruction_resolver=resolver,
        )
        result = await dispatcher.process(source)

        assert result.is_error
        svc.create_entry.assert_not_awaited()
        # Transcript was persisted before the LLM call failed.
        svc.update_processed_content.assert_awaited_once()
        svc.update_processing_state.assert_awaited_once()
        assert svc.update_processing_state.await_args.args[1]["status"] == EntityStatus.FAILED.value


# ---------------------------------------------------------------------------
# EXTRACT_ACTIVITIES (ADR-069)
# ---------------------------------------------------------------------------


def _extract_entry_service(updated_entry: UserEntry) -> MagicMock:
    """Entry-service mock with the service surfaces the extraction branch uses."""
    svc = _entry_service_with_updated(updated_entry)
    svc.get_extracted_entities = AsyncMock(return_value=Result.ok([]))
    svc.get_user_active_extraction_twins = AsyncMock(return_value=Result.ok([]))
    svc.create_extracted_from_links = AsyncMock(return_value=Result.ok(1))
    svc.retire_extracted_from_links = AsyncMock(return_value=Result.ok(0))
    svc.advance_extracted_from_links = AsyncMock(return_value=Result.ok(0))
    # The R4 move / revival branch: a 🆔 in the text that no edge of this entry
    # carries is looked up user-wide; nothing found is the phantom case.
    svc.find_task_by_vault_id = AsyncMock(return_value=Result.ok([]))
    svc.repoint_extracted_from_link = AsyncMock(return_value=Result.ok(True))
    svc.revive_extracted_from_link = AsyncMock(return_value=Result.ok(True))
    svc.link_applied_knowledge = AsyncMock(side_effect=_link_every_reference)
    svc.retract_unnamed_knowledge = AsyncMock(return_value=Result.ok([]))
    svc.get_entry = AsyncMock(return_value=Result.ok(updated_entry))
    return svc


async def _link_every_reference(
    entry_uid: str, owner_uid: str, knowledge_uids: list[str]
) -> Result[AppliedKnowledgeLinks]:
    """The entry service admitting and linking every reference it is handed."""
    linked = tuple(knowledge_uids)
    return Result.ok(AppliedKnowledgeLinks(linked=linked, credited=linked, unlinked={}))


def _extraction_result(
    entry_uid: str,
    *,
    created_links: list[tuple[str, str, str | None, str | None]] | None = None,
    refreshed_links: list[tuple[str, str, str, str | None]] | None = None,
    advanced_links: list[tuple[str, str, str, str]] | None = None,
    merged_links: list[tuple[str, str, str | None, str | None]] | None = None,
    retired_links: list[tuple[str, str]] | None = None,
    reconciliation_errors: list[str] | None = None,
    referenced_ku_uids: list[str] | None = None,
    named_knowledge_uids: list[str] | None = None,
) -> ActivityExtractionResult:
    return ActivityExtractionResult(
        entry_uid=entry_uid,
        user_uid="user_1",
        created_links=created_links or [],
        refreshed_links=refreshed_links or [],
        advanced_links=advanced_links or [],
        merged_links=merged_links or [],
        retired_links=retired_links or [],
        reconciliation_errors=reconciliation_errors or [],
        referenced_ku_uids=referenced_ku_uids or [],
        named_knowledge_uids=named_knowledge_uids or [],
    )


def _dsl_result_empty() -> DSLTransformResult:
    """A bridge result that recognised nothing (no activity lines appended)."""
    return DSLTransformResult(original_text="", transformed_text="", activity_lines=[])


class TestExtractActivities:
    @pytest.mark.asyncio
    async def test_parser_only_success_persists_links_and_summary(self):
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- [ ] Call mom @context(task)")
        svc = _extract_entry_service(entry)

        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(
                    entry.uid,
                    created_links=[("task:1", "hash1", None, "- [ ] Call mom @context(task)")],
                    referenced_ku_uids=["ku:tech/x"],
                )
            )
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.create_extracted_from_links.assert_awaited_once_with(
            entry.uid, [("task:1", "hash1", None, "- [ ] Call mom @context(task)")]
        )
        svc.link_applied_knowledge.assert_awaited_once_with(
            entry.uid, entry.user_uid, ["ku:tech/x"]
        )
        svc.retract_unnamed_knowledge.assert_awaited_once_with(entry.uid, [])
        svc.update_processing_state.assert_awaited_once()
        updates = svc.update_processing_state.await_args.args[1]
        assert updates["metadata"]["activity_extraction"]["status"] == "completed"
        assert updates["status"] == EntityStatus.COMPLETED.value
        assert "processing_error" not in updates

    @pytest.mark.asyncio
    async def test_guard_2b_hash_refresh_rides_the_provenance_write(self):
        """A line Guard 2b recognised by 🆔 after its text moved hands back a
        refreshed (uid, hash, vault_id) triple; it is written through the same
        batch edge MERGE as the created links — its own edge, same vault_id."""
        entry = _make_vault_entry("- [x] Gym 🆔 sk_a1 ✅ 2026-08-17")
        svc = _extract_entry_service(entry)
        svc.get_extracted_entities = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "entity_uid": "task:gym",
                        "title": "Gym",
                        "labels": ["Entity", "Task"],
                        "source_line_hash": "hash_before",
                        "vault_id": "sk_a1",
                        "source_line": None,
                    }
                ]
            )
        )

        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(
                    entry.uid,
                    created_links=[("task:new", "hash_new", "sk_b2", "- [ ] New 🆔 sk_b2")],
                    merged_links=[("task:twin", "hash_twin", None, "- [ ] Twin")],
                    refreshed_links=[("task:gym", "hash_after_writeback", "sk_a1", None)],
                )
            )
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        # Created, then Guard-4 merged (the twin's first edge here), then the
        # identity refresh — one batch, one write.
        svc.create_extracted_from_links.assert_awaited_once_with(
            entry.uid,
            [
                ("task:new", "hash_new", "sk_b2", "- [ ] New 🆔 sk_b2"),
                ("task:twin", "hash_twin", None, "- [ ] Twin"),
                ("task:gym", "hash_after_writeback", "sk_a1", None),
            ],
        )

    @pytest.mark.asyncio
    async def test_retired_links_are_retired_before_the_provenance_write(self):
        """Edges whose 🆔 the extractor found nowhere in the text (a line the
        user deleted from a surviving note) are retired through the keyed
        retirement — ``(entity_uid, vault_id)`` pairs as read; the write
        stamps the task — before the created/refreshed links are written."""
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- [ ] Gym")
        svc = _extract_entry_service(entry)
        order: list[str] = []

        async def _retire(_entry_uid: str, _links: list[tuple[str, str]]) -> Result[int]:
            order.append("retire")
            return Result.ok(1)

        async def _write(_entry_uid: str, _links: list[tuple[str, str, str | None]]) -> Result[int]:
            order.append("write")
            return Result.ok(1)

        svc.retire_extracted_from_links = AsyncMock(side_effect=_retire)
        svc.create_extracted_from_links = AsyncMock(side_effect=_write)

        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(
                    entry.uid,
                    created_links=[("task:fresh", "hash_gym", None, "- [ ] Gym")],
                    retired_links=[("task:old", "sk_gone01")],
                )
            )
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.retire_extracted_from_links.assert_awaited_once_with(
            entry.uid, [("task:old", "sk_gone01")]
        )
        assert order == ["retire", "write"]
        summary = svc.update_processing_state.await_args.args[1]["metadata"]["activity_extraction"]
        assert summary["retired_links"] == [["task:old", "sk_gone01"]]

    @pytest.mark.asyncio
    async def test_advanced_links_take_their_own_write_after_the_provenance_write(self):
        """Edges the reconciler consumed (R4 PR 2) advance base AND digest
        through ``advance_extracted_from_links`` — never through the
        seed-and-keep MERGE, which holds a present base — after the created /
        merged / refreshed links are written. The refusals ride the summary
        as ``reconciliation_errors``, where the ingest surface reads them as
        warnings."""
        entry = _make_vault_entry("- [x] Gym 🆔 sk_a1 ✅ 2026-09-15")
        svc = _extract_entry_service(entry)
        order: list[str] = []

        async def _write(_entry_uid: str, _links: list) -> Result[int]:
            order.append("write")
            return Result.ok(1)

        async def _advance(_entry_uid: str, _links: list) -> Result[int]:
            order.append("advance")
            return Result.ok(1)

        svc.create_extracted_from_links = AsyncMock(side_effect=_write)
        svc.advance_extracted_from_links = AsyncMock(side_effect=_advance)
        advanced = ("task:gym", "hash_now", "sk_a1", "- [x] Gym 🆔 sk_a1 ✅ 2026-09-15")
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(
                    entry.uid,
                    refreshed_links=[("task:seed", "hash_seed", "sk_b2", "- [ ] Seed 🆔 sk_b2")],
                    advanced_links=[advanced],
                    reconciliation_errors=["'Held' (🆔 sk_c3): A task needs a due date"],
                )
            )
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.create_extracted_from_links.assert_awaited_once_with(
            entry.uid, [("task:seed", "hash_seed", "sk_b2", "- [ ] Seed 🆔 sk_b2")]
        )
        svc.advance_extracted_from_links.assert_awaited_once_with(entry.uid, [advanced])
        assert order == ["write", "advance"]
        summary = svc.update_processing_state.await_args.args[1]["metadata"]["activity_extraction"]
        assert summary["advanced_links"] == [["task:gym", "hash_now", "sk_a1"]]
        assert summary["reconciliation_errors"] == ["'Held' (🆔 sk_c3): A task needs a due date"]

    @pytest.mark.asyncio
    async def test_no_advanced_links_means_no_advance_call(self):
        entry = _make_vault_entry("- [ ] Gym 🆔 sk_a1")
        svc = _extract_entry_service(entry)
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.advance_extracted_from_links.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_advance_failure_fails_the_run_at_persist_links(self):
        """A task write landed but the edge's base did not move: the run
        fails so the file stays out of the checkpoint and the next sync
        re-reads the same diff — which the domain door then finds already
        applied (nothing to write) and the base advances then."""
        entry = _make_vault_entry("- [x] Gym 🆔 sk_a1 ✅ 2026-09-15")
        svc = _extract_entry_service(entry)
        svc.advance_extracted_from_links = AsyncMock(
            return_value=Result.fail(Errors.database("advance_extracted_from_links", "boom"))
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(
                    entry.uid,
                    advanced_links=[("task:gym", "hash_now", "sk_a1", "- [x] Gym 🆔 sk_a1")],
                )
            )
        )
        bus = MagicMock()
        captured: list[BaseEvent] = []

        async def _publish(event: BaseEvent) -> None:
            captured.append(event)

        bus.publish_async = AsyncMock(side_effect=_publish)

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_error
        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1
        assert failed[0].failed_phase == "persist_links"

    @pytest.mark.asyncio
    async def test_no_retired_links_means_no_retire_call(self):
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- [ ] Gym")
        svc = _extract_entry_service(entry)
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.retire_extracted_from_links.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_retirement_failure_fails_the_run_at_persist_links(self):
        """A retirement that fails leaves the dangling edge in place — the
        run fails like any other provenance write, so the file stays out of
        the smart-mode checkpoint and the next sync retries it."""
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- [ ] Gym")
        svc = _extract_entry_service(entry)
        svc.retire_extracted_from_links = AsyncMock(
            return_value=Result.fail(Errors.database("retire_extracted_from_links", "boom"))
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(entry.uid, retired_links=[("task:old", "sk_gone01")])
            )
        )
        bus = MagicMock()
        captured: list[BaseEvent] = []

        async def _publish(event: BaseEvent) -> None:
            captured.append(event)

        bus.publish_async = AsyncMock(side_effect=_publish)

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_error
        svc.create_extracted_from_links.assert_not_awaited()
        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1
        assert failed[0].failed_phase == "persist_links"

    @pytest.mark.asyncio
    async def test_bridge_failure_degrades_to_parser_only(self):
        # Non-checkbox prose so the bridge actually runs (a checkbox-only entry
        # would be stripped to empty and skip the bridge — see
        # test_checkbox_only_entry_skips_bridge).
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="some prose to tag")
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(
            return_value=Result.fail(Errors.integration(service="llm", message="rate limited"))
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        result = await dispatcher.process(entry)

        assert result.is_ok
        # Extraction still ran, over the ORIGINAL text.
        kwargs = extractor.extract_and_create.await_args.kwargs
        assert kwargs["content_override"] == entry.content
        # Degradation recorded, run completed.
        updates = svc.update_processing_state.await_args.args[1]
        assert "DSL bridge degraded to parser-only" in updates["processing_error"]
        assert updates["metadata"]["activity_extraction"]["status"] == "completed"
        assert "rate limited" in updates["metadata"]["activity_extraction"]["bridge_error"]

    @pytest.mark.asyncio
    async def test_bridge_success_appends_tagged_lines(self):
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="untagged prose")
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(
            return_value=Result.ok(
                DSLTransformResult(
                    original_text="untagged prose",
                    transformed_text="- @context(task) Call mom",
                    activity_lines=["- @context(task) Call mom"],
                )
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        result = await dispatcher.process(entry)

        assert result.is_ok
        working = extractor.extract_and_create.await_args.kwargs["content_override"]
        assert working.startswith("untagged prose")
        assert "## Extracted Activities" in working
        assert "- @context(task) Call mom" in working

    @pytest.mark.asyncio
    async def test_checkbox_only_entry_skips_bridge(self):
        # Regression (Codex P1): a checkbox-only note leaves bridge_text empty
        # after the ADR-070 strip. The grounded transform_with_context prepends
        # the goal context BEFORE transform()'s blank check, so without this
        # guard an empty entry + active goals would call the LLM on just the goal
        # titles and could append @context lines extracted from the GOALS. The
        # bridge must be skipped entirely; the parser still runs over the
        # original checkbox text.
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- [ ] Call mom 🆔 sk_abc123")
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock()
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        g1 = MagicMock()
        g1.title = "Run a marathon"
        goals_service = MagicMock()
        goals_service.get_active = AsyncMock(return_value=Result.ok([g1]))

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        dispatcher.goals_service = goals_service
        result = await dispatcher.process(entry)

        assert result.is_ok
        bridge.transform_with_context.assert_not_called()
        # Parser still runs over the ORIGINAL checkbox text.
        assert extractor.extract_and_create.await_args.kwargs["content_override"] == entry.content

    @pytest.mark.asyncio
    # Derived from the model's vocabulary, not re-listed: a new periodic kind
    # inherits the bypass the moment it joins PERIODIC_NOTE_KINDS, and this
    # test covers it without an edit.
    @pytest.mark.parametrize("entry_kind", sorted(PERIODIC_NOTE_KINDS))
    async def test_periodic_entry_bypasses_bridge_pre_pass(self, entry_kind: str):
        # Periodic-note parse contract (E3, calendar-periodic-notes-arc): a
        # periodic entry's prose must NEVER reach the LLM bridge — entities
        # come only from checkbox lines + explicit @context() markers. The
        # bridge here WOULD return generated activity lines; the gate
        # (UserEntry.is_periodic_note) must keep it from ever being asked.
        entry = _make_entry(
            Pipeline.EXTRACT_ACTIVITIES,
            content="## Goals\nGet fit someday\n\nSome reflection prose.",
            metadata={"entry_kind": entry_kind},
        )
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(
            return_value=Result.ok(
                DSLTransformResult(
                    original_text=entry.content or "",
                    transformed_text="- @context(goal) Get fit someday",
                    activity_lines=["- @context(goal) Get fit someday"],
                )
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )
        goals_service = MagicMock()
        goals_service.get_active = AsyncMock(return_value=Result.ok([]))

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        dispatcher.goals_service = goals_service
        result = await dispatcher.process(entry)

        assert result.is_ok
        bridge.transform_with_context.assert_not_called()
        # No grounding query either — the whole pre-pass is skipped.
        goals_service.get_active.assert_not_called()
        # The parser runs over the ORIGINAL text: no appended
        # "## Extracted Activities" block, no bridge line hashes.
        kwargs = extractor.extract_and_create.await_args.kwargs
        assert kwargs["content_override"] == entry.content
        assert kwargs["bridge_line_hashes"] == frozenset()

    @pytest.mark.asyncio
    async def test_non_periodic_entry_keeps_bridge_pre_pass(self):
        # Negative control for the periodic gate: the SAME prose in an entry
        # without entry_kind metadata still takes the bridge pre-pass — the
        # bridge stays a sanctioned Digital enhancement outside periodic notes.
        entry = _make_entry(
            Pipeline.EXTRACT_ACTIVITIES,
            content="## Goals\nGet fit someday\n\nSome reflection prose.",
        )
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(
            return_value=Result.ok(
                DSLTransformResult(
                    original_text=entry.content or "",
                    transformed_text="- @context(goal) Get fit someday",
                    activity_lines=["- @context(goal) Get fit someday"],
                )
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        result = await dispatcher.process(entry)

        assert result.is_ok
        bridge.transform_with_context.assert_awaited_once()
        working = extractor.extract_and_create.await_args.kwargs["content_override"]
        assert "## Extracted Activities" in working
        assert "- @context(goal) Get fit someday" in working

    @pytest.mark.asyncio
    async def test_bridge_pre_pass_is_grounded_in_active_goals(self):
        # Regression guard for the grounding asymmetry fix: the entity-creating
        # EXTRACT_ACTIVITIES pre-pass must call the CONTEXT-aware bridge entry
        # grounded in the user's active goals — the same grounding the inert
        # journal "Suggested activities" preview uses — not bare transform().
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="finish the marathon plan")
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(return_value=Result.ok(_dsl_result_empty()))
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        g1 = MagicMock()
        g1.title = "Run a marathon"
        goals_service = MagicMock()
        goals_service.get_active = AsyncMock(return_value=Result.ok([g1]))

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        dispatcher.goals_service = goals_service
        result = await dispatcher.process(entry)

        assert result.is_ok
        goals_service.get_active.assert_awaited_once_with("user_1", limit=10)
        _, kwargs = bridge.transform_with_context.call_args
        assert kwargs["active_goals"] == [{"title": "Run a marathon"}]

    @pytest.mark.asyncio
    async def test_bridge_pre_pass_ungrounded_without_goals_service(self):
        # No goals service wired (e.g. a slimmer compose): grounding degrades to
        # None, the bridge still runs context-aware (just ungrounded), the run
        # never fails on the missing soft signal.
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="finish the marathon plan")
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(return_value=Result.ok(_dsl_result_empty()))
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        dispatcher.goals_service = None
        result = await dispatcher.process(entry)

        assert result.is_ok
        _, kwargs = bridge.transform_with_context.call_args
        assert kwargs["active_goals"] is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("zone", "owner_today"),
        [
            # 12:00 UTC on 2026-10-16 is already the 17th at UTC+14.
            (ZoneInfo("Pacific/Kiritimati"), date(2026, 10, 17)),
            (ZoneInfo("UTC"), date(2026, 10, 16)),
            # ...and still the 16th in Vancouver (05:00).
            (ZoneInfo("America/Vancouver"), date(2026, 10, 16)),
        ],
    )
    async def test_bridge_reference_date_is_the_owners_local_today(
        self, zone: ZoneInfo, owner_today: date
    ):
        # The text's "tomorrow" resolves against the day the owner is living,
        # read in the owner's own zone, never the host's or the door's.
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="call the bank tomorrow")
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(return_value=Result.ok(_dsl_result_empty()))
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )
        users = _user_service_in(zone)

        dispatcher = _make_dispatcher(entry_service=svc, user_service=users)
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        with time_machine.travel(datetime(2026, 10, 16, 12, 0, tzinfo=UTC), tick=False):
            result = await dispatcher.process(entry)

        assert result.is_ok
        users.get_user_zone.assert_awaited_once_with("user_1")
        _, kwargs = bridge.transform_with_context.call_args
        assert kwargs["reference_date"] == owner_today

    @pytest.mark.asyncio
    @pytest.mark.parametrize("zone_source", ["lookup_fails", "no_user_service"])
    async def test_bridge_is_skipped_when_the_owners_zone_is_unknown(self, zone_source: str):
        # A date resolved in a guessed zone is a wrong date, so the bridge does
        # not run; the parser still runs over the original text and the run
        # records why the bridge did not.
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="call the bank tomorrow")
        svc = _extract_entry_service(entry)

        bridge = MagicMock()
        bridge.transform_with_context = AsyncMock(return_value=Result.ok(_dsl_result_empty()))
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )
        users = MagicMock()
        users.get_user_zone = AsyncMock(
            return_value=Result.fail(Errors.database(operation="get_user", message="down"))
        )

        dispatcher = _make_dispatcher(entry_service=svc, user_service=users)
        if zone_source == "no_user_service":
            dispatcher.user_service = None
        dispatcher.activity_extractor = extractor
        dispatcher.dsl_bridge = bridge
        result = await dispatcher.process(entry)

        assert result.is_ok
        bridge.transform_with_context.assert_not_called()
        assert extractor.extract_and_create.await_args.kwargs["content_override"] == entry.content
        updates = svc.update_processing_state.await_args.args[1]
        assert "DSL bridge degraded to parser-only" in updates["processing_error"]
        assert updates["metadata"]["activity_extraction"]["status"] == "completed"

    @pytest.mark.asyncio
    async def test_existing_hashes_are_read_and_threaded(self):
        entry = _make_entry(
            Pipeline.EXTRACT_ACTIVITIES,
            content="- @context(task) X\n- [x] Water the plants 🆔 sk_mine01 ✅ 2026-08-17",
        )
        svc = _extract_entry_service(entry)
        svc.get_extracted_entities = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "entity_uid": "task_prior",
                        "title": " Prior  Task ",
                        "labels": ["Entity", "Task"],
                        "source_line_hash": "abc",
                        "vault_id": None,
                    },
                    {
                        "entity_uid": "task_no_hash",
                        "title": "",
                        "labels": ["Entity", "Task"],
                        "source_line_hash": "",
                        "vault_id": None,
                    },
                    {
                        # Written back by SKUEL since extraction: the hash moved,
                        # the 🆔 is the identity (Guard 2b).
                        "entity_uid": "task_written_back",
                        "title": "Water the plants",
                        "labels": ["Entity", "Task"],
                        "source_line_hash": "stale",
                        "vault_id": "sk_mine01",
                    },
                ]
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        kwargs = extractor.extract_and_create.await_args.kwargs
        assert kwargs["existing_line_hashes"] == frozenset({"abc", "stale"})
        # Guard 2b: the 🆔s already on this entry's edges ride the same read —
        # with the edge's base (None here: the row carries no ``source_line``).
        assert kwargs["existing_vault_ids"] == {
            "sk_mine01": (ExtractedByVaultId("task_written_back", "stale", None),)
        }
        # A 🆔 the entry's own edges carry is never looked up user-wide.
        svc.find_task_by_vault_id.assert_not_awaited()
        # Guard 3 (R3): the semantic map is built from the same read —
        # normalized title keyed by node label; the title-less row is skipped.
        assert kwargs["existing_extracted"] == {
            ("Task", "prior task"): "task_prior",
            ("Task", "water the plants"): "task_written_back",
        }

    @pytest.mark.asyncio
    async def test_user_owned_twins_are_read_and_threaded(self):
        """Guard 4 (cross-entry, F4): the user-wide active-twin map is built
        oldest-first (setdefault keeps the F4 winner) and handed to the
        extractor."""
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- @context(task) X")
        svc = _extract_entry_service(entry)
        svc.get_user_active_extraction_twins = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "entity_uid": "task_oldest",
                        "title": " Reflect  Daily ",
                        "labels": ["Entity", "Task"],
                    },
                    {
                        "entity_uid": "task_newer_twin",
                        "title": "reflect daily",
                        "labels": ["Entity", "Task"],
                    },
                    {"entity_uid": "task_untitled", "title": "", "labels": ["Entity", "Task"]},
                ]
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        kwargs = extractor.extract_and_create.await_args.kwargs
        assert kwargs["user_owned_semantic"] == {("Task", "reflect daily"): "task_oldest"}

    @pytest.mark.asyncio
    async def test_provenance_write_failure_fails_run(self):
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- @context(task) X")
        svc = _extract_entry_service(entry)
        svc.create_extracted_from_links = AsyncMock(
            return_value=Result.fail(Errors.database("create_extracted_from_links", "boom"))
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(entry.uid, created_links=[("task:1", "h", None, "- [ ] X")])
            )
        )
        bus = MagicMock()
        captured: list[BaseEvent] = []

        async def _publish(event: BaseEvent) -> None:
            captured.append(event)

        bus.publish_async = AsyncMock(side_effect=_publish)

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_error
        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1
        assert failed[0].failed_phase == "persist_links"

    @pytest.mark.asyncio
    async def test_ku_edge_failure_is_recorded_not_fatal(self):
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- @context(task) X")
        svc = _extract_entry_service(entry)
        svc.link_applied_knowledge = AsyncMock(
            return_value=Result.ok(
                AppliedKnowledgeLinks(
                    linked=(),
                    credited=(),
                    unlinked={"ku:typo/x": Errors.not_found("Knowledge", "ku:typo/x")},
                )
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid, referenced_ku_uids=["ku:typo/x"]))
        )
        bus, captured = _capturing_bus()

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        updates = svc.update_processing_state.await_args.args[1]
        link_errors = updates["metadata"]["activity_extraction"]["link_errors"]
        assert link_errors == [
            f"APPLIES_KNOWLEDGE {entry.uid} -> ku:typo/x: Knowledge not found: ku:typo/x"
        ]
        assert not [e for e in captured if isinstance(e, KnowledgeReflectedInEntry)]

    @pytest.mark.asyncio
    async def test_only_linked_knowledge_is_credited(self):
        """The substance event follows the edges the entry service WROTE, never the
        references the text named."""
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- @context(task) X")
        svc = _extract_entry_service(entry)
        svc.link_applied_knowledge = AsyncMock(
            return_value=Result.ok(
                AppliedKnowledgeLinks(
                    linked=("ku.shared",),
                    credited=("ku.shared",),
                    unlinked={"task_someone": Errors.not_found("Knowledge", "task_someone")},
                )
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(entry.uid, referenced_ku_uids=["ku.shared", "task_someone"])
            )
        )
        bus, captured = _capturing_bus()

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        reflected = [e for e in captured if isinstance(e, KnowledgeReflectedInEntry)]
        assert [e.knowledge_uid for e in reflected] == ["ku.shared"]

    @pytest.mark.asyncio
    async def test_a_linked_pair_the_write_did_not_credit_publishes_nothing(self):
        """An edge that already stood — the grounding pass's inference, or a link
        the owner removed — is linked again but credited once, when it was made."""
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- @context(task) X")
        svc = _extract_entry_service(entry)
        svc.link_applied_knowledge = AsyncMock(
            return_value=Result.ok(
                AppliedKnowledgeLinks(
                    linked=("ku.inferred", "ku.new"), credited=("ku.new",), unlinked={}
                )
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(entry.uid, referenced_ku_uids=["ku.inferred", "ku.new"])
            )
        )
        bus, captured = _capturing_bus()

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        reflected = [e for e in captured if isinstance(e, KnowledgeReflectedInEntry)]
        assert [e.knowledge_uid for e in reflected] == ["ku.new"]

    @pytest.mark.asyncio
    async def test_unreadable_admission_links_nothing_and_fails_nothing(self):
        """When the admission read fails nothing is written: every reference is
        recorded with that error, none is credited, and the run still completes."""
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- @context(task) X")
        svc = _extract_entry_service(entry)
        svc.link_applied_knowledge = AsyncMock(
            return_value=Result.fail(Errors.database("get_owner_uids_batch", "unreachable"))
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(
                    entry.uid,
                    referenced_ku_uids=["ku.a", "ku.b"],
                    named_knowledge_uids=["ku.a", "ku.b", "ku.on-a-broken-line"],
                )
            )
        )
        bus, captured = _capturing_bus()

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        updates = svc.update_processing_state.await_args.args[1]
        link_errors = updates["metadata"]["activity_extraction"]["link_errors"]
        assert [line.split(":")[0] for line in link_errors] == [
            f"APPLIES_KNOWLEDGE {entry.uid} -> ku.a",
            f"APPLIES_KNOWLEDGE {entry.uid} -> ku.b",
        ]
        assert not [e for e in captured if isinstance(e, KnowledgeReflectedInEntry)]
        # The retraction keeps everything the text names, linkable or not.
        svc.retract_unnamed_knowledge.assert_awaited_once_with(
            entry.uid, ["ku.a", "ku.b", "ku.on-a-broken-line"]
        )

    @pytest.mark.asyncio
    async def test_a_failed_retraction_is_recorded_not_fatal(self):
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- @context(task) X")
        svc = _extract_entry_service(entry)
        svc.retract_unnamed_knowledge = AsyncMock(
            return_value=Result.fail(Errors.database("retract_unnamed_knowledge", "unreachable"))
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid, referenced_ku_uids=["ku.a"]))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        updates = svc.update_processing_state.await_args.args[1]
        assert updates["status"] == EntityStatus.COMPLETED.value
        link_errors = updates["metadata"]["activity_extraction"]["link_errors"]
        assert [line.split(":")[0] for line in link_errors] == [
            f"APPLIES_KNOWLEDGE {entry.uid} retraction"
        ]


def _capturing_bus() -> tuple[MagicMock, list[BaseEvent]]:
    bus = MagicMock()
    captured: list[BaseEvent] = []

    async def _publish(event: BaseEvent) -> None:
        captured.append(event)

    bus.publish_async = AsyncMock(side_effect=_publish)
    return bus, captured


# ---------------------------------------------------------------------------
# Failure-event phase tagging (F8)
# ---------------------------------------------------------------------------


class TestMovesAndRevivals:
    """The R4 move / revival branch, DB-free: a 🆔 in the text that none of this
    entry's edges carry is looked up user-wide BEFORE extraction, and the guards
    then read the graph as it stands after the re-link."""

    @staticmethod
    def _rows_then(rows_before: list[dict], rows_after: list[dict]) -> AsyncMock:
        return AsyncMock(side_effect=[Result.ok(rows_before), Result.ok(rows_after)])

    @pytest.mark.asyncio
    async def test_a_live_edge_on_another_entry_is_repointed_and_the_guards_reread(self):
        """The line was cut from another note and pasted here: the edge follows
        it in one call (task, 🆔, from → to), and the extractor's inputs are
        rebuilt from a second read — the re-pointed edge, base and digest as
        the old note's edge carried them, is what Guard 2b now sees."""
        entry = _make_vault_entry("- [ ] Vacuum 🆔 sk_move01")
        svc = _extract_entry_service(entry)
        moved_row = {
            "entity_uid": "task_vac",
            "title": "Vacuum",
            "labels": ["Entity", "Task"],
            "source_line_hash": "old_digest",
            "vault_id": "sk_move01",
            "source_line": "- [ ] Vacuum 🆔 sk_move01",
        }
        svc.get_extracted_entities = self._rows_then([], [moved_row])
        svc.find_task_by_vault_id = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "entity_uid": "task_vac",
                        "tracked_entry_uid": "ue_old_note",
                        "source_line_hash": "old_digest",
                        "source_line": "- [ ] Vacuum 🆔 sk_move01",
                    }
                ]
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.find_task_by_vault_id.assert_awaited_once_with("user_1", "sk_move01")
        svc.repoint_extracted_from_link.assert_awaited_once_with(
            "task_vac", "sk_move01", "ue_old_note", entry.uid
        )
        svc.revive_extracted_from_link.assert_not_awaited()
        assert svc.get_extracted_entities.await_count == 2
        kwargs = extractor.extract_and_create.await_args.kwargs
        assert kwargs["existing_vault_ids"] == {
            "sk_move01": (
                ExtractedByVaultId("task_vac", "old_digest", "- [ ] Vacuum 🆔 sk_move01"),
            )
        }
        assert kwargs["existing_line_hashes"] == frozenset({"old_digest"})

    @pytest.mark.asyncio
    async def test_a_stamped_task_is_revived_with_the_digest_of_its_base(self):
        """The 🆔 vanished within the grace and is back: the task is re-linked
        here in one call, handed the digest of the base the stamp kept (the
        identity guard refreshes it if the line has since moved)."""
        entry = _make_vault_entry("- [x] Gym 🆔 sk_back01 ✅ 2026-09-01")
        svc = _extract_entry_service(entry)
        base = "- [ ] Gym 🆔 sk_back01"
        svc.get_extracted_entities = self._rows_then(
            [],
            [
                {
                    "entity_uid": "task_gym",
                    "title": "Gym",
                    "labels": ["Entity", "Task"],
                    "source_line_hash": normalized_line_hash(base),
                    "vault_id": "sk_back01",
                    "source_line": base,
                }
            ],
        )
        svc.find_task_by_vault_id = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "entity_uid": "task_gym",
                        "tracked_entry_uid": None,
                        "source_line_hash": None,
                        "source_line": base,
                    }
                ]
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.revive_extracted_from_link.assert_awaited_once_with(
            "user_1", "task_gym", "sk_back01", entry.uid, normalized_line_hash(base)
        )
        svc.repoint_extracted_from_link.assert_not_awaited()
        assert svc.get_extracted_entities.await_count == 2

    @pytest.mark.asyncio
    async def test_a_stamp_with_no_base_revives_with_no_digest(self):
        """A pre-base edge retired before it was ever seeded stamps a null
        base; the revived edge gets no digest either, and the identity guard
        brings it current on this very run."""
        entry = _make_vault_entry("- [ ] Read 🆔 sk_nobase")
        svc = _extract_entry_service(entry)
        svc.get_extracted_entities = self._rows_then([], [])
        svc.find_task_by_vault_id = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "entity_uid": "task_read",
                        "tracked_entry_uid": None,
                        "source_line_hash": None,
                        "source_line": None,
                    }
                ]
            )
        )
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.revive_extracted_from_link.assert_awaited_once_with(
            "user_1", "task_read", "sk_nobase", entry.uid, None
        )

    @pytest.mark.asyncio
    async def test_a_phantom_is_left_to_the_guards_with_no_reread(self):
        """Found nowhere — no edge, no stamp: nothing is written and the
        guards run over the first read."""
        entry = _make_vault_entry("- [ ] Ghost 🆔 sk_ghost1")
        svc = _extract_entry_service(entry)
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.find_task_by_vault_id.assert_awaited_once_with("user_1", "sk_ghost1")
        svc.repoint_extracted_from_link.assert_not_awaited()
        svc.revive_extracted_from_link.assert_not_awaited()
        svc.get_extracted_entities.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_vault_id_mentioned_in_prose_or_a_code_span_is_not_a_move(self):
        """Only a 🆔 on a line the checkbox door parses counts (Codex P2 on
        #1343): a prose mention or a fenced line is not a line the outbound
        pass could write to, so provenance must not be re-pointed onto it.
        No lookup, no re-point, no revival."""
        entry = _make_vault_entry(
            "Follow-up on the task 🆔 sk_prose1 from last week.\n"
            "```\n- [ ] Fenced 🆔 sk_fence1\n```\n"
            "- [ ] Real line 🆔 sk_real01\n"
        )
        svc = _extract_entry_service(entry)
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.find_task_by_vault_id.assert_awaited_once_with("user_1", "sk_real01")

    @pytest.mark.asyncio
    async def test_a_non_vault_entry_never_relinks_and_keeps_merges_edgeless(self):
        """An uploaded / API-processed entry (no ``vault_file_path``) holding
        a 🆔 line copied from the vault: the outbound pass never visits it,
        so provenance moved onto it would strand the task away from its real
        line. No lookup at all — and a Guard-4 merge on such an entry writes
        no edge either (Codex P1 on #1343, round 3)."""
        entry = _make_entry(Pipeline.EXTRACT_ACTIVITIES, content="- [ ] Vacuum 🆔 sk_move01")
        assert not entry.is_vault_note()
        svc = _extract_entry_service(entry)
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(
                _extraction_result(
                    entry.uid,
                    created_links=[("task:new", "h1", None, "- [ ] New")],
                    merged_links=[("task:twin", "h2", "sk_move01", "- [ ] Vacuum 🆔 sk_move01")],
                )
            )
        )

        dispatcher = _make_dispatcher(entry_service=svc)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_ok
        svc.find_task_by_vault_id.assert_not_awaited()
        svc.repoint_extracted_from_link.assert_not_awaited()
        svc.revive_extracted_from_link.assert_not_awaited()
        svc.create_extracted_from_links.assert_awaited_once_with(
            entry.uid, [("task:new", "h1", None, "- [ ] New")]
        )

    @pytest.mark.asyncio
    async def test_a_failed_repoint_fails_the_run_at_persist_links(self):
        """A re-point that fails leaves the edge where it was — the run fails
        like any provenance write, the file stays out of the checkpoint, and
        the next sync retries the move."""
        entry = _make_vault_entry("- [ ] Vacuum 🆔 sk_move01")
        svc = _extract_entry_service(entry)
        svc.find_task_by_vault_id = AsyncMock(
            return_value=Result.ok(
                [
                    {
                        "entity_uid": "task_vac",
                        "tracked_entry_uid": "ue_old_note",
                        "source_line_hash": "old",
                        "source_line": None,
                    }
                ]
            )
        )
        svc.repoint_extracted_from_link = AsyncMock(
            return_value=Result.fail(Errors.database("repoint_extracted_from_link", "boom"))
        )
        bus = MagicMock()
        captured: list[BaseEvent] = []

        async def _publish(event: BaseEvent) -> None:
            captured.append(event)

        bus.publish_async = AsyncMock(side_effect=_publish)
        extractor = MagicMock()
        extractor.extract_and_create = AsyncMock(
            return_value=Result.ok(_extraction_result(entry.uid))
        )

        dispatcher = _make_dispatcher(entry_service=svc, event_bus=bus)
        dispatcher.activity_extractor = extractor
        result = await dispatcher.process(entry)

        assert result.is_error
        extractor.extract_and_create.assert_not_awaited()
        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1 and failed[0].failed_phase == "persist_links"


class TestFailedPhaseEventTag:
    """UserEntryProcessingFailed.failed_phase identifies the broken stage."""

    @staticmethod
    def _event_bus_and_captured() -> tuple[MagicMock, list[BaseEvent]]:
        captured: list[BaseEvent] = []

        async def _publish(event: BaseEvent) -> None:
            captured.append(event)

        bus = MagicMock()
        bus.publish_async = AsyncMock(side_effect=_publish)
        return bus, captured

    @pytest.mark.asyncio
    async def test_transcribe_adapter_failure_tags_phase_transcribe(self, audio_path: str):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=audio_path)
        svc = _entry_service_with_updated(entry)
        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.fail(Errors.integration(service="deepgram", message="boom"))
        )
        bus, captured = self._event_bus_and_captured()

        dispatcher = _make_dispatcher(
            entry_service=svc, transcription_adapter=adapter, event_bus=bus
        )
        await dispatcher.process(entry)

        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1
        assert failed[0].failed_phase == "transcribe"

    @pytest.mark.asyncio
    async def test_transcribe_missing_adapter_tags_phase_setup(self, audio_path: str):
        entry = _make_entry(Pipeline.TRANSCRIBE, file_path=audio_path)
        svc = _entry_service_with_updated(entry)
        bus, captured = self._event_bus_and_captured()

        dispatcher = _make_dispatcher(entry_service=svc, transcription_adapter=None, event_bus=bus)
        await dispatcher.process(entry)

        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1
        assert failed[0].failed_phase == "setup"

    @pytest.mark.asyncio
    async def test_transcribe_and_structure_llm_failure_tags_phase_structure(self, audio_path: str):
        """Multi-phase pipeline — LLM break after transcript lands tagged `structure`."""
        source = _make_entry(Pipeline.TRANSCRIBE_AND_STRUCTURE, file_path=audio_path)
        updated_source = _make_entry(Pipeline.TRANSCRIBE_AND_STRUCTURE, file_path=audio_path)
        svc = _entry_service_with_updated(updated_source)

        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.ok(_FakeTranscriptionResult(transcript_text="raw"))
        )
        resolver = MagicMock()
        resolver.resolve = MagicMock(return_value=Result.ok(_instruction()))
        llm = MagicMock()
        llm.generate = AsyncMock(
            return_value=Result.fail(Errors.integration(service="llm", message="nope"))
        )
        bus, captured = self._event_bus_and_captured()

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
            llm_caller=llm,
            instruction_resolver=resolver,
            event_bus=bus,
        )
        await dispatcher.process(source)

        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1
        assert failed[0].failed_phase == "structure"

    @pytest.mark.asyncio
    async def test_transcribe_and_structure_transcribe_failure_tags_phase_transcribe(
        self, audio_path: str
    ):
        """Multi-phase pipeline — Deepgram break tagged `transcribe`, not `structure`."""
        source = _make_entry(Pipeline.TRANSCRIBE_AND_STRUCTURE, file_path=audio_path)
        svc = _entry_service_with_updated(source)

        adapter = MagicMock()
        adapter.transcribe = AsyncMock(
            return_value=Result.fail(Errors.integration(service="deepgram", message="boom"))
        )
        resolver = MagicMock()
        llm = MagicMock()
        bus, captured = self._event_bus_and_captured()

        dispatcher = _make_dispatcher(
            entry_service=svc,
            transcription_adapter=adapter,
            llm_caller=llm,
            instruction_resolver=resolver,
            event_bus=bus,
        )
        await dispatcher.process(source)

        failed = [e for e in captured if isinstance(e, UserEntryProcessingFailed)]
        assert len(failed) == 1
        assert failed[0].failed_phase == "transcribe"


# ---------------------------------------------------------------------------
# Enrichment mode resolution
# ---------------------------------------------------------------------------


class TestEnrichmentModeResolution:
    @pytest.mark.asyncio
    async def test_metadata_override_is_honored(self):
        entry = _make_entry(
            Pipeline.LLM_SUMMARY,
            content="raw",
            metadata={"enrichment_mode": EnrichmentMode.CRITICAL_THINKING.value},
        )
        svc = _entry_service_with_updated(entry)

        resolver = MagicMock()
        resolver.resolve = MagicMock(return_value=Result.ok(_instruction()))
        llm = MagicMock()
        llm.generate = AsyncMock(return_value=Result.ok("ok"))

        dispatcher = _make_dispatcher(
            entry_service=svc,
            llm_caller=llm,
            instruction_resolver=resolver,
        )
        await dispatcher.process(entry)

        kwargs = resolver.resolve.call_args.kwargs
        assert kwargs["enrichment_mode"] == EnrichmentMode.CRITICAL_THINKING
