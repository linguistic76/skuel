"""Replace a file's text without writing through whatever sits at its name.

``replace_text(target, content)`` writes ``content`` to a staging file beside
``target`` and moves it onto ``target`` in one directory-entry swap. A link at
``target`` is replaced by the new file, never written through, so the write
cannot land in the link's target. A rewritten file keeps its permissions, set
on the staging file before any of the text is written.
"""

from __future__ import annotations

import shutil
import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def replace_text(target: Path, content: str) -> None:
    """Write ``content`` as ``target``'s whole text; nothing is left behind on failure.

    The staging name is short and independent of ``target``'s, so any name
    that fits its folder fits the staging file too. Raises ``OSError`` when
    the write fails.
    """
    staged = target.parent / f".{uuid.uuid4().hex}.tmp"
    try:
        staged.touch(exist_ok=False)
        if target.is_file() and not target.is_symlink():
            shutil.copymode(target, staged)
        staged.write_text(content, encoding="utf-8")
        staged.replace(target)
    except OSError:
        staged.unlink(missing_ok=True)
        raise
