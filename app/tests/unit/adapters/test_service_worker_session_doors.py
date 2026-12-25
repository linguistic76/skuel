"""Hold the service worker's list of session doors to the routes that are the doors.

``static/service-worker.js`` empties its runtime cache when a request passes that
ends a session or begins one, so no account is answered offline with what another
fetched. It knows those requests by path: the sign-out path, the sign-in paths, and
the sign-in page. The routes are Python and the list is JavaScript, so a sign-in
door added on the server and not in the worker would keep the earlier account's
answers through that sign-in, and nothing would say so.

The server's side is derived, never listed here: a session door is a route handler
that calls ``set_current_user`` (a session begins) or ``clear_current_user`` (one
ends), found by reading every first-party source file, with the path and methods
its ``@rt`` names. The derivation is sound only while those two functions are the
one way a route begins or ends a session, so that is checked too.

Each comparison is run once against a sample that must fail, so a derivation that
finds nothing is caught.

See: /docs/architecture/PWA_ARCHITECTURE.md § The runtime cache follows the account
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[3]
SERVICE_WORKER = APP_ROOT / "static" / "service-worker.js"
FIRST_PARTY = ("adapters", "core", "ui", "services_bootstrap", "scripts")
SESSION_MODULE = Path("adapters/inbound/auth/session.py")
# Ends a session the graph no longer holds, on whatever request comes next: not a
# door of its own. The worker meets it as the sign-in page shown, or the next sign-in.
SESSION_ENFORCEMENT = Path("adapters/inbound/auth/context_middleware.py")

BEGINS = "set_current_user"
ENDS = "clear_current_user"


@dataclass(frozen=True)
class Door:
    """A route handler that begins or ends a session."""

    path: str | None  # None: the caller is not a route handler
    methods: tuple[str, ...] | None  # None: the route names no methods
    where: str


# ---------------------------------------------------------------------------
# The server's side, read from source
# ---------------------------------------------------------------------------


def _own_nodes(function: ast.AST) -> list[ast.AST]:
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


def _called_name(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _routes(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[str, tuple[str, ...] | None]]:
    """The ``@rt(path, methods=[...])`` decorators on a handler."""
    routes: list[tuple[str, tuple[str, ...] | None]] = []
    for decorator in function.decorator_list:
        if _called_name(decorator) != "rt" or not isinstance(decorator, ast.Call):
            continue
        if not decorator.args or not isinstance(decorator.args[0], ast.Constant):
            continue
        methods: tuple[str, ...] | None = None
        for keyword in decorator.keywords:
            if keyword.arg == "methods":
                methods = tuple(sorted(str(m).upper() for m in ast.literal_eval(keyword.value)))
        routes.append((str(decorator.args[0].value), methods))
    return routes


def _functions(source: str) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def doors_in(source: str, where: str, calling: str) -> list[Door]:
    """The doors one source file holds: each function that calls ``calling`` itself."""
    doors: list[Door] = []
    for function in _functions(source):
        if not any(_called_name(node) == calling for node in _own_nodes(function)):
            continue
        at = f"{where}::{function.name}"
        routes = _routes(function)
        if not routes:
            doors.append(Door(None, None, at))
        doors.extend(Door(path, methods, at) for path, methods in routes)
    return doors


def _first_party_sources(mentioning: str) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for tree in FIRST_PARTY:
        for path in sorted((APP_ROOT / tree).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if mentioning in text:
                found.append((path.relative_to(APP_ROOT), text))
    return found


def server_doors(calling: str) -> list[Door]:
    doors: list[Door] = []
    for relative, text in _first_party_sources(calling):
        doors.extend(doors_in(text, str(relative), calling))
    return doors


def session_writes_outside_the_helpers(source: str, where: str) -> list[str]:
    """Functions that set the session's user, or clear the session, themselves."""
    found: list[str] = []
    for function in _functions(source):
        for node in _own_nodes(function):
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
# The worker's side, read from source
# ---------------------------------------------------------------------------

_SIGN_OUT_RE = re.compile(r"""^const SIGN_OUT_PATH = (['"])(?P<path>[^'"]+)\1;$""", re.MULTILINE)
_SIGN_IN_RE = re.compile(r"^const SIGN_IN_PATHS = \[(?P<body>[^\]]*)\];$", re.MULTILINE)
_SIGN_IN_PAGE_RE = re.compile(
    r"""^const SIGN_IN_PAGE_PATH = (['"])(?P<path>[^'"]+)\1;$""", re.MULTILINE
)
_STRING_RE = re.compile(r"""(['"])(?P<value>[^'"]+)\1""")


@dataclass(frozen=True)
class WorkerDoors:
    sign_out: str
    sign_in: frozenset[str]
    sign_in_page: str


def worker_doors(source: str) -> WorkerDoors:
    sign_out = _SIGN_OUT_RE.search(source)
    sign_in = _SIGN_IN_RE.search(source)
    sign_in_page = _SIGN_IN_PAGE_RE.search(source)
    assert sign_out and sign_in and sign_in_page, (
        "static/service-worker.js no longer declares SIGN_OUT_PATH, SIGN_IN_PATHS and "
        "SIGN_IN_PAGE_PATH in the form this test reads"
    )
    return WorkerDoors(
        sign_out=sign_out["path"],
        sign_in=frozenset(m["value"] for m in _STRING_RE.finditer(sign_in["body"])),
        sign_in_page=sign_in_page["path"],
    )


# ---------------------------------------------------------------------------
# The comparison
# ---------------------------------------------------------------------------


def door_mismatches(worker: WorkerDoors, begins: list[Door], ends: list[Door]) -> list[str]:
    """Every way the worker's list and the server's doors disagree."""
    problems = [
        f"{door.where} calls a session helper and is not a route handler: follow its "
        "callers by hand and teach this test to"
        for door in (*begins, *ends)
        if door.path is None
    ]
    begin_paths = {door.path for door in begins if door.path is not None}
    end_paths = {door.path for door in ends if door.path is not None}

    problems += [
        f"a session begins at {path} and the worker's SIGN_IN_PATHS does not name it"
        for path in sorted(begin_paths - worker.sign_in)
    ]
    problems += [
        f"the worker's SIGN_IN_PATHS names {path}, where no session begins"
        for path in sorted(worker.sign_in - begin_paths)
    ]
    # The worker watches a sign-in as a POST only.
    problems += [
        f"{door.where} begins a session at {door.path} under methods {door.methods}: "
        "the worker empties only at a POST"
        for door in begins
        if door.path is not None and door.methods != ("POST",)
    ]
    # It watches the sign-out path under any method.
    problems += [
        f"a session ends at {path} and the worker's SIGN_OUT_PATH is {worker.sign_out}"
        for path in sorted(end_paths - {worker.sign_out})
    ]
    if worker.sign_out not in end_paths:
        problems.append(f"the worker's SIGN_OUT_PATH is {worker.sign_out}, where no session ends")
    return problems


def test_the_worker_names_every_route_that_begins_or_ends_a_session() -> None:
    begins, ends = server_doors(BEGINS), server_doors(ENDS)
    # Floors: a derivation that finds nothing must not agree with an empty list.
    assert len(begins) >= 2, f"found {begins}: sign-in and registration both begin a session"
    assert len(ends) >= 1, f"found {ends}: the sign-out ends a session"

    problems = door_mismatches(
        worker_doors(SERVICE_WORKER.read_text(encoding="utf-8")), begins, ends
    )

    assert not problems, "\n".join(problems)


def test_the_two_helpers_are_the_one_way_a_route_begins_or_ends_a_session() -> None:
    door_functions = {door.where for door in (*server_doors(BEGINS), *server_doors(ENDS))}
    strays = [
        site
        for relative, text in _first_party_sources("session")
        if relative not in (SESSION_MODULE, SESSION_ENFORCEMENT)
        for site in session_writes_outside_the_helpers(text, str(relative))
        if site not in door_functions
    ]

    assert not strays, (
        "these set the session's user or clear the session without set_current_user / "
        f"clear_current_user, so the door derivation cannot see them: {strays}"
    )


def test_the_sign_in_page_sends_a_signed_in_reader_on() -> None:
    """The worker reads the sign-in page being shown as "no session in this browser"."""
    worker = worker_doors(SERVICE_WORKER.read_text(encoding="utf-8"))
    handlers = [
        function
        for _relative, text in _first_party_sources("@rt(")
        for function in _functions(text)
        if any(
            path == worker.sign_in_page and methods is None for path, methods in _routes(function)
        )
    ]
    assert len(handlers) == 1, f"one handler serves {worker.sign_in_page}, found {len(handlers)}"

    sends_on = [
        node
        for node in _own_nodes(handlers[0])
        if isinstance(node, ast.If)
        and _called_name(node.test) == "is_authenticated"
        and any(
            isinstance(inner, ast.Return) and _called_name(inner.value) == "RedirectResponse"
            for inner in node.body
        )
    ]
    assert sends_on, (
        f"{handlers[0].name} no longer redirects a signed-in reader away from "
        f"{worker.sign_in_page}; a worker that empties when that page is shown would empty a "
        "signed-in account's offline pages"
    )


# ---------------------------------------------------------------------------
# Each comparison fails on a sample that must fail
# ---------------------------------------------------------------------------

_WORKER_SAMPLE = """
const SIGN_OUT_PATH = '/logout';
const SIGN_IN_PATHS = ['/login/submit', '/register/submit'];
const SIGN_IN_PAGE_PATH = '/login';
"""

_ROUTES_SAMPLE = """
def create_routes(rt):
    @rt("/login/submit", methods=["POST"])
    async def login_submit(request):
        set_current_user(request, user_uid="u")

    @rt("/register/submit", methods=["POST"])
    async def register_submit(request):
        set_current_user(request, user_uid="u")

    @rt("/logout")
    async def logout(request):
        clear_current_user(request)
"""


def _sample_mismatches(worker_source: str, routes_source: str) -> list[str]:
    return door_mismatches(
        worker_doors(worker_source),
        doors_in(routes_source, "sample.py", BEGINS),
        doors_in(routes_source, "sample.py", ENDS),
    )


def test_the_samples_agree() -> None:
    assert _sample_mismatches(_WORKER_SAMPLE, _ROUTES_SAMPLE) == []


@pytest.mark.parametrize(
    ("worker_source", "routes_source", "names"),
    [
        pytest.param(
            _WORKER_SAMPLE,
            _ROUTES_SAMPLE
            + """
    @rt("/sso/callback", methods=["POST"])
    async def sso_callback(request):
        set_current_user(request, user_uid="u")
""",
            "/sso/callback",
            id="a sign-in door added on the server",
        ),
        pytest.param(
            _WORKER_SAMPLE.replace(", '/register/submit'", ""),
            _ROUTES_SAMPLE,
            "/register/submit",
            id="a sign-in door dropped from the worker",
        ),
        pytest.param(
            _WORKER_SAMPLE.replace("'/login/submit'", "'/login/submit', '/signin'"),
            _ROUTES_SAMPLE,
            "/signin",
            id="a path in the worker where no session begins",
        ),
        pytest.param(
            _WORKER_SAMPLE,
            _ROUTES_SAMPLE.replace('"/login/submit", methods=["POST"]', '"/login/submit"'),
            "only at a POST",
            id="a sign-in door that also answers a GET",
        ),
        pytest.param(
            _WORKER_SAMPLE,
            _ROUTES_SAMPLE.replace('"/logout"', '"/signout"'),
            "/signout",
            id="the sign-out moved on the server",
        ),
        pytest.param(
            _WORKER_SAMPLE,
            _ROUTES_SAMPLE
            + """
def sign_in_for(request):
    set_current_user(request, user_uid="u")
""",
            "not a route handler",
            id="a session begun by a function that is no handler",
        ),
    ],
)
def test_a_mismatch_is_named(worker_source: str, routes_source: str, names: str) -> None:
    problems = _sample_mismatches(worker_source, routes_source)

    assert any(names in problem for problem in problems), problems


def test_a_session_written_past_the_helpers_is_found() -> None:
    sample = """
async def impersonate(request):
    request.session["user_uid"] = "someone"

async def forget(request):
    request.session.clear()

async def harmless(request):
    request.session["theme"] = "dark"
    cache.clear()
"""
    assert session_writes_outside_the_helpers(sample, "sample.py") == [
        "sample.py::forget",
        "sample.py::impersonate",
    ]
