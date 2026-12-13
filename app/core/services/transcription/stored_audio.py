"""Read a stored audio file for transcription, telling the caller's failures from the server's.

The transcription port takes the audio's bytes, so each caller that holds a
stored file's path reads it here: the ``/api/transcriptions`` process door and
the user-entry pipeline.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from core.utils.exception_types import FILE_IO_EXCEPTIONS, UNNAMEABLE_PATH_ERRNOS
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from pathlib import Path


async def read_stored_audio(audio_path: Path) -> Result[bytes]:
    """The audio file's bytes.

    A missing file, or a path the OS cannot name, is a validation failure (the
    stored path names no file); any other failure to read it is the server's.
    """
    try:
        return Result.ok(await asyncio.to_thread(audio_path.read_bytes))
    except FileNotFoundError, NotADirectoryError:
        # NotADirectoryError: a folder in the stored path is now a file.
        return Result.fail(
            Errors.validation(f"Audio file not found: {audio_path}", field="audio_path")
        )
    except ValueError:
        # A path the OS cannot name (an embedded NUL) is no file at all.
        return Result.fail(
            Errors.validation(f"Audio file path is not valid: {audio_path}", field="audio_path")
        )
    except FILE_IO_EXCEPTIONS as e:
        if e.errno in UNNAMEABLE_PATH_ERRNOS:
            return Result.fail(
                Errors.validation(f"Audio file path is not valid: {audio_path}", field="audio_path")
            )
        return Result.fail(
            Errors.system(f"Audio file could not be read: {e}", operation="read_audio")
        )


__all__ = ["read_stored_audio"]
