"""Every enum ``learning_enums`` defines is importable from ``core.models.enums``, and listed in
its ``__all__``: the package is the one place a caller imports an enum from.
"""

from __future__ import annotations

import enum

import pytest

import core.models.enums as enums
from core.models.enums import learning_enums

LEARNING_ENUMS = sorted(
    name
    for name, value in vars(learning_enums).items()
    if isinstance(value, type)
    and issubclass(value, enum.Enum)
    and value.__module__ == learning_enums.__name__
)


def test_the_census_finds_the_revision_enums() -> None:
    assert {"RevisionBasis", "RevisionTurnIn", "TurnInRefusal"} <= set(LEARNING_ENUMS)


@pytest.mark.parametrize("name", LEARNING_ENUMS)
def test_the_package_exports_it(name: str) -> None:
    assert getattr(enums, name, None) is getattr(learning_enums, name)
    assert name in enums.__all__
