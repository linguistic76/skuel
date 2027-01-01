"""No uncalled reference to the host's clock in the guarded trees.

Ruff's ``DTZ`` rules see a *call*: ``date.today()``, ``datetime.now()``. A reference
passed on uncalled — ``Field(default_factory=date.today)``, a stamp factory in a table,
a callable default — reads the host's clock just the same, and no rule sees it. This
check does: it walks every module's AST, resolves the names ``date`` and ``datetime``
are imported under, and lists each ``date.today``, ``datetime.now``, ``datetime.utcnow``
and ``datetime.today`` that is not the function of a call. "Today" is today in a zone
(``core.utils.zone_context.today_in_current_zone``, or ``today_in(zone)``), and the
present moment is ``now_utc`` (``core.utils.timestamp_helpers``).

It guards ``core/``, ``adapters/`` and ``ui/`` — the trees ruff's ``DTZ011`` guards;
PR 9 moves the check into the lint.

See: /docs/roadmap/utc-instants-arc.md § PR 9
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[2]

GUARDED_TREES = ("core", "adapters", "ui")


#: What reads the host's clock on each class of the ``datetime`` module.
CLOCK_READS = {
    "date": frozenset({"today"}),
    "datetime": frozenset({"now", "utcnow", "today"}),
}


def _clock_names(tree: ast.Module) -> tuple[dict[str, str], set[str]]:
    """The local names bound to the two classes, each with its class, and to the module."""
    class_names: dict[str, str] = {}
    module_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "datetime":
            for alias in node.names:
                if alias.name in CLOCK_READS:
                    class_names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "datetime":
                    module_names.add(alias.asname or "datetime")
    return class_names, module_names


def _reads_the_clock(
    node: ast.Attribute, class_names: dict[str, str], module_names: set[str]
) -> bool:
    value = node.value
    owner: str | None = None
    if isinstance(value, ast.Name):
        owner = class_names.get(value.id)
    elif (
        isinstance(value, ast.Attribute)
        and isinstance(value.value, ast.Name)
        and value.value.id in module_names
    ):
        owner = value.attr
    return owner is not None and node.attr in CLOCK_READS.get(owner, frozenset())


def uncalled_clock_reads(source: str) -> list[int]:
    """Line numbers of every clock reference in ``source`` that is not called."""
    tree = ast.parse(source)
    class_names, module_names = _clock_names(tree)
    called = {
        id(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and id(node) not in called
        and _reads_the_clock(node, class_names, module_names)
    )


@pytest.mark.parametrize("tree", GUARDED_TREES)
def test_no_uncalled_clock_read_in_the_guarded_trees(tree: str) -> None:
    found = [
        f"{path.relative_to(APP_ROOT)}:{line}"
        for path in sorted((APP_ROOT / tree).rglob("*.py"))
        for line in uncalled_clock_reads(path.read_text())
    ]
    assert found == [], (
        "an uncalled date.today or datetime.now reads the host's clock; use "
        "today_in_current_zone (core.utils.zone_context) or now_utc "
        "(core.utils.timestamp_helpers):\n" + "\n".join(found)
    )


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ("from datetime import date\nx = Field(default_factory=date.today)\n", [2]),
        ("from datetime import date as _d\nf = _d.today\n", [2]),
        ("import datetime\nspec = (1, datetime.date.today)\n", [2]),
        ("import datetime as dt\nf = dt.date.today\n", [2]),
        ("from datetime import datetime\nx = field(default_factory=datetime.now)\n", [2]),
        ("from datetime import datetime as _dt\nf = (_dt.utcnow, _dt.today)\n", [2, 2]),
        ("import datetime\nspec = {'at': datetime.datetime.now}\n", [2]),
        # A call is ruff's, not this check's; an unrelated `today` or `now` is nobody's.
        ("from datetime import date\nx = date.today()\n", []),
        ("from datetime import date\nx = report.today\n", []),
        ("from datetime import datetime\nx = datetime.now(UTC)\n", []),
        ("from datetime import datetime\nx = self.clock.now\n", []),
        ("x = date.today\n", []),  # no `date` imported from datetime here
    ],
)
def test_the_check_finds_every_spelling_of_an_uncalled_reference(
    source: str, lines: list[int]
) -> None:
    assert uncalled_clock_reads(source) == lines
