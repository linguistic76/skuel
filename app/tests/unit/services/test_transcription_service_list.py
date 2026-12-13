"""Unit test for TranscriptionService.list — the filters reach the backend as its ``filters``.

The backend fake is autospecced from ``UniversalNeo4jBackend``, so a call the real
``list`` signature would refuse is refused here too: an unpacked ``**filters`` (a
``user_uid=`` keyword ``list`` does not take) raised on every ``GET /api/transcriptions``.
"""

from __future__ import annotations

from unittest.mock import create_autospec

from adapters.persistence.neo4j.universal_backend import UniversalNeo4jBackend
from core.models.enums.transcription_enums import TranscriptionStatus
from core.models.type_hints import UserUID
from core.services.transcription.transcription_service import TranscriptionService
from core.utils.result_simplified import Result


async def test_list_hands_its_filters_to_the_backend_as_filters() -> None:
    backend = create_autospec(UniversalNeo4jBackend, instance=True)
    backend.list.return_value = Result.ok(([], 0))
    service = TranscriptionService(backend=backend)

    result = await service.list(
        user_uid=UserUID("user_owner"), status=TranscriptionStatus.COMPLETED, limit=10
    )

    assert result.is_ok, result
    backend.list.assert_awaited_once_with(
        limit=10,
        offset=0,
        filters={"user_uid": "user_owner", "status": TranscriptionStatus.COMPLETED.value},
    )


async def test_an_audio_path_the_os_cannot_name_marks_the_transcription_failed() -> None:
    from unittest.mock import AsyncMock

    from core.models.transcription.transcription import Transcription

    backend = create_autospec(UniversalNeo4jBackend, instance=True)
    backend.update.return_value = Result.ok(None)
    port = AsyncMock()
    service = TranscriptionService(backend=backend, deepgram_adapter=port)
    stored = Transcription(uid="tr_0123456789abcdef", audio_file_path="memo\0.mp3")
    service.get = AsyncMock(return_value=Result.ok(stored))  # type: ignore[method-assign]

    result = await service.process(stored.uid)

    assert result.is_error
    assert "Audio file path is not valid" in result.expect_error().message
    port.transcribe.assert_not_awaited()
    # Marked failed, never left in PROCESSING (which cannot be retried).
    statuses = [call.args[1]["status"] for call in backend.update.await_args_list]
    assert statuses == [TranscriptionStatus.PROCESSING.value, TranscriptionStatus.FAILED.value]


async def test_an_audio_file_the_server_cannot_read_is_a_system_failure(tmp_path) -> None:
    import os
    from unittest.mock import AsyncMock

    import pytest

    from core.models.transcription.transcription import Transcription
    from core.utils.result_simplified import ErrorCategory

    if os.geteuid() == 0:
        pytest.skip("the superuser reads any file")
    audio = tmp_path / "memo.mp3"
    audio.write_bytes(b"audio")
    audio.chmod(0)
    backend = create_autospec(UniversalNeo4jBackend, instance=True)
    backend.update.return_value = Result.ok(None)
    service = TranscriptionService(backend=backend, deepgram_adapter=AsyncMock())
    stored = Transcription(uid="tr_0123456789abcdef", audio_file_path=str(audio))
    service.get = AsyncMock(return_value=Result.ok(stored))  # type: ignore[method-assign]
    try:
        result = await service.process(stored.uid)
    finally:
        audio.chmod(0o644)

    assert result.is_error
    assert result.expect_error().category is ErrorCategory.SYSTEM
