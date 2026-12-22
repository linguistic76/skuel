"""The two stamps every stored entity node holds.

A read refuses a node that lacks ``created_at`` or ``updated_at``
(``STAMPED_AT_CREATE_META``), so a test that writes a node's properties by hand spreads
these in: ``{"uid": …, "title": …, **STAMPS}``.
"""

from __future__ import annotations

from typing import Final

STAMP: Final = "2026-01-01T00:00:00+00:00"

STAMPS: Final[dict[str, str]] = {"created_at": STAMP, "updated_at": STAMP}
