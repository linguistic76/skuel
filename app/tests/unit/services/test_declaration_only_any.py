"""Declaration-only ``Any`` class attributes in ``core/services/``.

A class-body annotation with no value declares an attribute other code assigns: the host
a mixin is composed into, the constructor of a dataclass. Declared ``Any``, no read of the
attribute is checked. The census reads the syntax tree of every module under
``core/services/`` for that shape, ``x: Any`` and ``x: Any | None``, and holds it to the
sites ``STILL_ANY`` names: the two ``CommonSubServices`` slots the activity registry fills
with ``Any`` (``event_handler``, ``learning``). Each carries a ``# boundary:`` tag, on its
line or on the comment lines directly above it. A facade mixin names its host's type for
what it reads, the relationship service's mixins name the shell's, and the dataclass
fields name their values' types.

A site leaves ``STILL_ANY`` when it is typed; a new site is a failure, and so is a site
left ``Any`` without its tag.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[3]
CORE_SERVICES = APP / "core" / "services"

STILL_ANY = frozenset(
    {
        "core/services/activity_domain_config.py::CommonSubServices.event_handler",
        "core/services/activity_domain_config.py::CommonSubServices.learning",
    }
)


def _is_any(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "Any") or (
        isinstance(node, ast.Attribute) and node.attr == "Any"
    )


def _declares_any(annotation: ast.expr) -> bool:
    """``Any``, or ``Any`` joined with ``None``, in either order."""
    if _is_any(annotation):
        return True
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        sides = (annotation.left, annotation.right)
        return any(_is_any(side) for side in sides) and any(
            isinstance(side, ast.Constant) and side.value is None for side in sides
        )
    return False


def declaration_only_any(source: str, path: str) -> set[str]:
    """``path::Class.attribute`` for each class-body declaration of ``Any`` with no value."""
    sites: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ClassDef):
            continue
        for statement in node.body:
            if (
                isinstance(statement, ast.AnnAssign)
                and statement.value is None
                and isinstance(statement.target, ast.Name)
                and _declares_any(statement.annotation)
            ):
                sites.add(f"{path}::{node.name}.{statement.target.id}")
    return sites


def census(root: Path = CORE_SERVICES) -> set[str]:
    sites: set[str] = set()
    for module in sorted(root.rglob("*.py")):
        sites |= declaration_only_any(module.read_text(), module.relative_to(APP).as_posix())
    return sites


def problems(found: set[str], allowed: frozenset[str]) -> list[str]:
    """A site the census finds that is not named, and a named site it no longer finds."""
    return [f"declares Any, not named in STILL_ANY: {site}" for site in sorted(found - allowed)] + [
        f"named in STILL_ANY, no longer declares Any (delete the entry): {site}"
        for site in sorted(allowed - found)
    ]


def test_core_services_declares_any_only_at_the_named_sites() -> None:
    assert problems(census(), STILL_ANY) == []


def boundary_tagged(source: str, cls: str, attribute: str) -> bool:
    """Does ``cls.attribute``'s declaration carry ``# boundary:``?

    On the declaration's own line, or on the run of comment lines directly above it.
    """
    lines = source.splitlines()
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.ClassDef) and node.name == cls):
            continue
        for statement in node.body:
            if (
                isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
                and statement.target.id == attribute
            ):
                row = statement.lineno - 1
                if "# boundary:" in lines[row]:
                    return True
                row -= 1
                while row >= 0 and lines[row].lstrip().startswith("#"):
                    if "# boundary:" in lines[row]:
                        return True
                    row -= 1
                return False
    raise LookupError(f"{cls}.{attribute}")


def untagged(sites: frozenset[str]) -> list[str]:
    """The sites named ``path::Class.attribute`` whose declaration carries no tag."""
    found: list[str] = []
    for site in sorted(sites):
        path, _, qualified = site.partition("::")
        cls, _, attribute = qualified.partition(".")
        if not boundary_tagged((APP / path).read_text(), cls, attribute):
            found.append(site)
    return found


def test_every_site_left_any_carries_a_boundary_tag() -> None:
    assert untagged(STILL_ANY) == []


def unannotated_parameters(source: str, function: str) -> list[str]:
    """The parameters of ``function`` with no annotation, or annotated ``Any``."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef) and node.name == function:
            return [
                arg.arg
                for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
                if arg.annotation is None or _declares_any(arg.annotation)
            ]
    raise LookupError(function)


def test_publish_event_types_the_bus_its_callers_hand_it() -> None:
    """A typed ``event_bus`` declaration is checked at a read only through a typed parameter.

    The events orchestration mixin's readers pass ``self.event_bus`` to ``publish_event``;
    with that parameter unannotated, mypy accepts any value there.
    """
    source = (APP / "core" / "events" / "__init__.py").read_text()
    assert unannotated_parameters(source, "publish_event") == []


def test_control_an_unannotated_or_any_parameter_is_found() -> None:
    source = """
from typing import Any

async def publish_event(event_bus, event: object, logger: Any = None, *, tag) -> bool: ...
"""
    assert unannotated_parameters(source, "publish_event") == ["event_bus", "logger", "tag"]


# ---------------------------------------------------------------------------
# Controls: each shape the census reads and each it leaves alone
# ---------------------------------------------------------------------------

_DECLARATIONS = """
import typing
from typing import Any

class Host:
    plain: Any
    qualified: typing.Any
    optional: Any | None
    reversed_optional: None | Any
"""

_NOT_DECLARATIONS = """
from typing import Any

module_level: Any

class Host:
    with_value: Any = None
    typed: int
    nested: list[Any]
    wider: Any | int

    def method(self) -> None:
        local: Any
"""


def test_control_each_declaration_shape_is_found() -> None:
    assert declaration_only_any(_DECLARATIONS, "control.py") == {
        "control.py::Host.plain",
        "control.py::Host.qualified",
        "control.py::Host.optional",
        "control.py::Host.reversed_optional",
    }


def test_control_other_annotations_are_not_declarations_of_any() -> None:
    assert declaration_only_any(_NOT_DECLARATIONS, "control.py") == set()


_TAGS = """
from typing import Any

class Host:
    inline: Any  # boundary: service-registry
    # boundary: service-registry — the reason runs on
    # over two lines.
    above: Any
    # A comment that names no boundary.
    untagged: Any
    after_untagged: Any
    # boundary: separated from the declaration by a blank line

    gap: Any
"""


def test_control_a_tag_on_the_line_or_directly_above_counts_and_no_other() -> None:
    tagged = {
        attribute: boundary_tagged(_TAGS, "Host", attribute)
        for attribute in ("inline", "above", "untagged", "after_untagged", "gap")
    }
    assert tagged == {
        "inline": True,
        "above": True,
        "untagged": False,
        "after_untagged": False,
        "gap": False,
    }


def test_control_a_new_site_and_a_stale_entry_both_fail() -> None:
    found = {"core/services/a.py::Host.kept", "core/services/a.py::Host.added"}
    allowed = frozenset({"core/services/a.py::Host.kept", "core/services/a.py::Host.typed"})
    assert problems(found, allowed) == [
        "declares Any, not named in STILL_ANY: core/services/a.py::Host.added",
        "named in STILL_ANY, no longer declares Any (delete the entry): "
        "core/services/a.py::Host.typed",
    ]
