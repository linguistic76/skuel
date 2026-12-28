"""The Antigravity manifests in ``.agents/`` name paths that exist."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("manifest", ["rules.json", "skills.json"])
def test_every_path_a_manifest_names_exists(manifest: str) -> None:
    """A path that moved would leave Antigravity without the guide or the skills, unreported."""
    entries = json.loads((REPO_ROOT / ".agents" / manifest).read_text(encoding="utf-8"))["entries"]

    assert entries
    assert [e["path"] for e in entries if not (REPO_ROOT / e["path"]).exists()] == []
