"""The routes that begin or end a session, read from source.

A session door is a route handler that calls ``set_current_user`` (a session begins)
or ``clear_current_user`` (one ends). It is found by reading every first-party source
file, with the path and methods its ``@rt`` names; no list of doors is kept here.

Two scripts name the doors by path, because each acts when a session may have changed
hands: ``static/service-worker.js`` (the offline cache) and ``static/js/skuel.js`` (the
page's own memory). Each is held to this one derivation by its own test.

See: /docs/architecture/PWA_ARCHITECTURE.md § The runtime cache follows the account
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]
FIRST_PARTY = ("adapters", "core", "ui", "services_bootstrap", "scripts")

BEGINS = "set_current_user"
ENDS = "clear_current_user"


@dataclass(frozen=True)
class Door:
    """A route handler that begins or ends a session."""

    path: str | None  # None: the caller is not a route handler
    methods: tuple[str, ...] | None  # None: the route names no methods
    where: str


def own_nodes(function: ast.AST) -> list[ast.AST]:
    """Every node of a function's body that is not inside a nested function."""
    nodes: list[ast.AST] = []
    pending = list(ast.iter_child_nodes(function))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            continue
        nodes.append(node)
        pending.extend(ast.iter_child_nodes(node))
    return nodes


def called_name(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def routes_of(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[str, tuple[str, ...] | None]]:
    """The ``@rt(path, methods=[...])`` decorators on a handler."""
    routes: list[tuple[str, tuple[str, ...] | None]] = []
    for decorator in function.decorator_list:
        if called_name(decorator) != "rt" or not isinstance(decorator, ast.Call):
            continue
        if not decorator.args or not isinstance(decorator.args[0], ast.Constant):
            continue
        methods: tuple[str, ...] | None = None
        for keyword in decorator.keywords:
            if keyword.arg == "methods":
                methods = tuple(sorted(str(m).upper() for m in ast.literal_eval(keyword.value)))
        routes.append((str(decorator.args[0].value), methods))
    return routes


def functions_in(source: str) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def doors_in(source: str, where: str, calling: str) -> list[Door]:
    """The doors one source file holds: each function that calls ``calling`` itself."""
    doors: list[Door] = []
    for function in functions_in(source):
        if not any(called_name(node) == calling for node in own_nodes(function)):
            continue
        at = f"{where}::{function.name}"
        routes = routes_of(function)
        if not routes:
            doors.append(Door(None, None, at))
        doors.extend(Door(path, methods, at) for path, methods in routes)
    return doors


def first_party_sources(mentioning: str) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for tree in FIRST_PARTY:
        for path in sorted((APP_ROOT / tree).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if mentioning in text:
                found.append((path.relative_to(APP_ROOT), text))
    return found


def server_doors(calling: str) -> list[Door]:
    doors: list[Door] = []
    for relative, text in first_party_sources(calling):
        doors.extend(doors_in(text, str(relative), calling))
    return doors


def session_writes_outside_the_helpers(source: str, where: str) -> list[str]:
    """Functions that set the session's user, or clear the session, themselves."""
    found: list[str] = []
    for function in functions_in(source):
        for node in own_nodes(function):
            sets_user = isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign) and any(
                isinstance(target, ast.Subscript)
                and isinstance(target.slice, ast.Constant)
                and target.slice.value == "user_uid"
                and "session" in ast.unparse(target.value)
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
            )
            clears = (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "clear"
                and "session" in ast.unparse(node.func.value)
            )
            if sets_user or clears:
                found.append(f"{where}::{function.name}")
    return sorted(set(found))


# ---------------------------------------------------------------------------
# A script's side: the paths it declares
# ---------------------------------------------------------------------------

_SIGN_OUT_RE = re.compile(
    r"""^[ \t]*const SIGN_OUT_PATH = (['"])(?P<path>[^'"]+)\1;$""", re.MULTILINE
)
_SIGN_IN_RE = re.compile(r"^[ \t]*const SIGN_IN_PATHS = \[(?P<body>[^\]]*)\];$", re.MULTILINE)
_STRING_RE = re.compile(r"""(['"])(?P<value>[^'"]+)\1""")


@dataclass(frozen=True)
class DeclaredDoors:
    """The sign-out path and the sign-in paths one script declares."""

    sign_out: str
    sign_in: frozenset[str]


def declared_doors(source: str, script: str) -> DeclaredDoors:
    sign_out = _SIGN_OUT_RE.search(source)
    sign_in = _SIGN_IN_RE.search(source)
    assert sign_out and sign_in, (
        f"{script} no longer declares SIGN_OUT_PATH and SIGN_IN_PATHS in the form this reads"
    )
    return DeclaredDoors(
        sign_out=sign_out["path"],
        sign_in=frozenset(m["value"] for m in _STRING_RE.finditer(sign_in["body"])),
    )


def door_mismatches(
    declared: DeclaredDoors, script: str, begins: list[Door], ends: list[Door]
) -> list[str]:
    """Every way a script's declared paths and the server's doors disagree."""
    problems = [
        f"{door.where} calls a session helper and is not a route handler: follow its "
        "callers by hand and teach this derivation to"
        for door in (*begins, *ends)
        if door.path is None
    ]
    begin_paths = {door.path for door in begins if door.path is not None}
    end_paths = {door.path for door in ends if door.path is not None}

    problems += [
        f"a session begins at {path} and {script}'s SIGN_IN_PATHS does not name it"
        for path in sorted(begin_paths - declared.sign_in)
    ]
    problems += [
        f"{script}'s SIGN_IN_PATHS names {path}, where no session begins"
        for path in sorted(declared.sign_in - begin_paths)
    ]
    # Both scripts watch a sign-in as a POST only.
    problems += [
        f"{door.where} begins a session at {door.path} under methods {door.methods}: "
        f"{script} acts only at a POST"
        for door in begins
        if door.path is not None and door.methods != ("POST",)
    ]
    problems += [
        f"a session ends at {path} and {script}'s SIGN_OUT_PATH is {declared.sign_out}"
        for path in sorted(end_paths - {declared.sign_out})
    ]
    if declared.sign_out not in end_paths:
        problems.append(f"{script}'s SIGN_OUT_PATH is {declared.sign_out}, where no session ends")
    return problems
