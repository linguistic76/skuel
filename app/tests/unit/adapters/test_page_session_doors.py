"""Hold the page's list of session doors, and what it rests on, to the source.

``static/js/skuel.js`` removes htmx's history snapshots and writes a new session mark
when a session may have changed hands: when a document that holds a sign-in form is
shown, when that form is sent, and when a link to the sign-out is followed. It knows a
sign-in form and a sign-out link by the path each leads to. Four things outside the
script decide whether that is enough, and each is read from source here:

1. the paths are the routes where a session begins or ends (the derivation the service
   worker's list is held to, ``tests/helpers/session_doors.py``);
2. a sign-in form is something the script can see: wherever ``ui/`` names a sign-in
   path, it is a form's ``action``;
3. every page that shows a sign-in form sends a signed-in reader on, so a door at
   "shown" is never passed inside a live session, and is built on a layout that loads
   the script;
4. htmx still keeps its snapshots where the script removes them.

Each check is run once against a sample that must fail.

See: /docs/architecture/PWA_ARCHITECTURE.md § The page's own memory follows the account
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from functools import cache

import pytest
from fasthtml.common import Div, to_xml

from tests.helpers.session_doors import (
    APP_ROOT,
    BEGINS,
    ENDS,
    called_name,
    declared_doors,
    door_mismatches,
    doors_in,
    functions_in,
    own_nodes,
    routes_of,
    server_doors,
)
from ui.layouts.base_page import AuthPage, BasePage

SKUEL_JS = APP_ROOT / "static" / "js" / "skuel.js"
SCRIPT = "skuel.js"
SCRIPT_URL = "/static/js/skuel.js"
HTMX = next((APP_ROOT / "static" / "vendor" / "htmx.org").glob("htmx.*.min.js"))
LAYOUTS = ("AuthPage", "BasePage")

Function = ast.FunctionDef | ast.AsyncFunctionDef


@cache
def _functions(text: str) -> tuple[Function, ...]:
    return tuple(functions_in(text))


# ---------------------------------------------------------------------------
# 1. The paths
# ---------------------------------------------------------------------------


def test_the_script_names_every_route_that_begins_or_ends_a_session() -> None:
    begins, ends = server_doors(BEGINS), server_doors(ENDS)
    assert len(begins) >= 2, f"found {begins}: sign-in and registration both begin a session"
    assert len(ends) >= 1, f"found {ends}: the sign-out ends a session"

    declared = declared_doors(SKUEL_JS.read_text(encoding="utf-8"), SCRIPT)

    problems = door_mismatches(declared, SCRIPT, begins, ends)
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------------------
# 2 and 3. The pages that show a sign-in form, read from source
# ---------------------------------------------------------------------------


def _is_form_action(node: ast.AST, path: str) -> bool:
    return (
        isinstance(node, ast.keyword)
        and node.arg == "action"
        and isinstance(node.value, ast.Constant)
        and node.value.value == path
    )


def sign_in_form_builders(sources: list[tuple[str, str]], paths: set[str]) -> dict[str, str]:
    """Functions under ``ui/`` that build a form posting to a sign-in path: name -> where."""
    return {
        function.name: f"{where}::{function.name}"
        for where, text in sources
        for function in _functions(text)
        if any(_is_form_action(node, path) for node in own_nodes(function) for path in paths)
    }


def paths_named_outside_a_form_action(sources: list[tuple[str, str]], paths: set[str]) -> list[str]:
    """Sign-in paths ``ui/`` names anywhere but a form's ``action``."""
    found: list[str] = []
    for where, text in sources:
        if not any(path in text for path in paths):
            continue
        tree = ast.parse(text)
        as_action = {
            id(node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.keyword) and any(_is_form_action(node, path) for path in paths)
        }
        found += [
            f"{where}:{node.lineno} names {node.value}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and node.value in paths and id(node) not in as_action
        ]
    return found


def _calls(function: Function) -> set[str]:
    return {name for node in own_nodes(function) if (name := called_name(node)) is not None}


def pages_showing_a_sign_in_form(
    sources: list[tuple[str, str]], builders: set[str]
) -> list[tuple[str, Function, dict[str, list[Function]]]]:
    """Each ``GET`` route whose handler reaches a builder, by the names it calls.

    Returned with the functions by name, for the checks that walk on from the handler.
    """
    by_name: dict[str, list[Function]] = {}
    for _where, text in sources:
        for function in _functions(text):
            by_name.setdefault(function.name, []).append(function)

    reaching = set(builders)
    grew = True
    while grew:
        grew = False
        for name, functions in by_name.items():
            if name not in reaching and any(_calls(f) & reaching for f in functions):
                reaching.add(name)
                grew = True

    return [
        (path, function, by_name)
        for name in sorted(reaching)
        for function in by_name.get(name, [])
        for path, methods in routes_of(function)
        if methods is None or "GET" in methods
    ]


def sends_a_signed_in_reader_on(handler: Function) -> bool:
    return any(
        isinstance(node, ast.If)
        and called_name(node.test) == "is_authenticated"
        and any(
            isinstance(inner, ast.Return) and called_name(inner.value) == "RedirectResponse"
            for inner in node.body
        )
        for node in own_nodes(handler)
    )


def is_built_on_a_layout(handler: Function, by_name: dict[str, list[Function]]) -> bool:
    """The handler, or a function it calls by name, calls ``AuthPage`` or ``BasePage``."""
    seen: set[str] = set()
    pending = [handler]
    while pending:
        function = pending.pop()
        calls = _calls(function)
        if calls & set(LAYOUTS):
            return True
        for name in calls - seen:
            seen.add(name)
            pending.extend(by_name.get(name, []))
    return False


def page_problems(
    ui: list[tuple[str, str]], everything: list[tuple[str, str]], paths: set[str]
) -> list[str]:
    problems = [
        f"{site}, where {SCRIPT} cannot see it: the script reads a form's action"
        for site in paths_named_outside_a_form_action(ui, paths)
    ]
    builders = sign_in_form_builders(ui, paths)
    missing = paths - {
        path
        for where, text in ui
        for function in _functions(text)
        for path in paths
        if any(_is_form_action(node, path) for node in own_nodes(function))
    }
    problems += [f"no form under ui/ posts to {path}" for path in sorted(missing)]
    pages = pages_showing_a_sign_in_form(everything, set(builders))
    if len(pages) < len(builders):
        problems.append(
            f"{len(builders)} sign-in forms and only {len(pages)} pages found to show one"
        )
    for path, handler, by_name in pages:
        if not sends_a_signed_in_reader_on(handler):
            problems.append(
                f"{handler.name} shows a sign-in form at {path} and does not redirect a signed-in "
                f"reader: {SCRIPT} would drop a live session's snapshots when it is shown"
            )
        if not is_built_on_a_layout(handler, by_name):
            problems.append(
                f"{handler.name} shows a sign-in form at {path} on no layout this test knows "
                f"({', '.join(LAYOUTS)}): nothing says the page loads {SCRIPT}"
            )
    return problems


def _sources(tree: str) -> list[tuple[str, str]]:
    return [
        (str(path.relative_to(APP_ROOT)), path.read_text(encoding="utf-8"))
        for path in sorted((APP_ROOT / tree).rglob("*.py"))
    ]


def test_every_page_that_shows_a_sign_in_form_sends_a_signed_in_reader_on_and_loads_the_script() -> (
    None
):
    paths = {door.path for door in server_doors(BEGINS) if door.path is not None}
    ui = _sources("ui")
    everything = ui + _sources("adapters/inbound")

    pages = pages_showing_a_sign_in_form(everything, set(sign_in_form_builders(ui, paths)))
    # Floor: the sign-in page, the registration page and the landing each show one.
    assert len(pages) >= 3, [path for path, _handler, _by_name in pages]

    problems = page_problems(ui, everything, paths)
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("layout", [AuthPage, BasePage])
def test_both_layouts_load_the_script(layout: Callable[..., object]) -> None:
    assert f'src="{SCRIPT_URL}"' in to_xml(layout(Div("x"), title="t"))


# ---------------------------------------------------------------------------
# 4. htmx keeps its snapshots where the script removes them
# ---------------------------------------------------------------------------

_SNAPSHOTS_RE = re.compile(
    r"""^[ \t]*const HISTORY_SNAPSHOTS = (['"])(?P<key>[^'"]+)\1;$""", re.MULTILINE
)


def htmx_history_problems(script: str, htmx: str) -> list[str]:
    declared = _SNAPSHOTS_RE.search(script)
    if declared is None:
        return [f"{SCRIPT} no longer declares HISTORY_SNAPSHOTS in the form this test reads"]
    key = declared["key"]
    problems = []
    if (
        f'localStorage.removeItem("{key}")' not in htmx
        or f'localStorage.setItem("{key}"' not in htmx
    ):
        problems.append(
            f"the vendored htmx does not keep its history snapshots in localStorage[{key!r}]"
        )
    if '[hx-history="false" i]' not in htmx:
        problems.append('the vendored htmx does not skip a snapshot for hx-history="false"')
    return problems


def test_htmx_keeps_its_snapshots_where_the_script_removes_them() -> None:
    """Fails when the vendored htmx stops keeping snapshots the way the script expects.

    What to decide again when it does: htmx 2 keeps its snapshots in ``sessionStorage``,
    which ends with the tab and is not shared between tabs. With it the script's removal
    at the session doors removes nothing, a snapshot can still be shown to the next
    account in the same tab, and the guard for a tab left open (``hx-history="false"``)
    may be read differently. Re-measure both in a browser before changing the script.
    """
    problems = htmx_history_problems(
        SKUEL_JS.read_text(encoding="utf-8"), HTMX.read_text(encoding="utf-8")
    )
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------------------
# Each check fails on a sample that must fail
# ---------------------------------------------------------------------------

_SCRIPT_SAMPLE = """
    const SIGN_OUT_PATH = '/logout';
    const SIGN_IN_PATHS = ['/login/submit', '/register/submit'];
    const HISTORY_SNAPSHOTS = 'htmx-history-cache';
"""

_ROUTES_SAMPLE = """
def create_routes(rt):
    @rt("/login")
    def login_page(request):
        if is_authenticated(request):
            return RedirectResponse("/today", status_code=303)
        return AuthPage(render_login_page())

    @rt("/login/submit", methods=["POST"])
    async def login_submit(request):
        set_current_user(request, user_uid="u")

    @rt("/register/submit", methods=["POST"])
    async def register_submit(request):
        set_current_user(request, user_uid="u")

    def _registration_page():
        return AuthPage(render_registration_page())

    @rt("/register")
    def register_page(request):
        if is_authenticated(request):
            return RedirectResponse("/today", status_code=303)
        return _registration_page()

    @rt("/logout")
    async def logout(request):
        clear_current_user(request)
"""

_UI_SAMPLE = """
def render_login_page():
    return Form(action="/login/submit", method="post")

def render_registration_page():
    return Form(action="/register/submit", method="post")
"""

_HTMX_SAMPLE = (
    'localStorage.setItem("htmx-history-cache",x);localStorage.removeItem("htmx-history-cache");'
    """querySelector('[hx-history="false" i],[data-hx-history="false" i]')"""
)

_PATHS = {"/login/submit", "/register/submit"}


def _door_problems(script: str, routes: str) -> list[str]:
    return door_mismatches(
        declared_doors(script, SCRIPT),
        SCRIPT,
        doors_in(routes, "sample.py", BEGINS),
        doors_in(routes, "sample.py", ENDS),
    )


def _page_problems(ui: str, routes: str) -> list[str]:
    ui_sources = [("ui/sample.py", ui)]
    return page_problems(ui_sources, [*ui_sources, ("adapters/sample.py", routes)], _PATHS)


def test_the_samples_agree() -> None:
    assert _door_problems(_SCRIPT_SAMPLE, _ROUTES_SAMPLE) == []
    assert _page_problems(_UI_SAMPLE, _ROUTES_SAMPLE) == []
    assert htmx_history_problems(_SCRIPT_SAMPLE, _HTMX_SAMPLE) == []


@pytest.mark.parametrize(
    ("script", "routes", "names"),
    [
        pytest.param(
            _SCRIPT_SAMPLE,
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
            _SCRIPT_SAMPLE.replace(", '/register/submit'", ""),
            _ROUTES_SAMPLE,
            "/register/submit",
            id="a sign-in door dropped from the script",
        ),
        pytest.param(
            _SCRIPT_SAMPLE,
            _ROUTES_SAMPLE.replace('"/logout"', '"/signout"'),
            "/signout",
            id="the sign-out moved on the server",
        ),
    ],
)
def test_a_door_mismatch_is_named(script: str, routes: str, names: str) -> None:
    problems = _door_problems(script, routes)

    assert any(names in problem for problem in problems), problems


@pytest.mark.parametrize(
    ("ui", "routes", "names"),
    [
        pytest.param(
            _UI_SAMPLE,
            _ROUTES_SAMPLE.replace(
                """        if is_authenticated(request):
            return RedirectResponse("/today", status_code=303)
        return _registration_page()""",
                "        return _registration_page()",
            ),
            "register_page shows a sign-in form at /register and does not redirect",
            id="a page with a sign-in form that shows it to a signed-in reader",
        ),
        pytest.param(
            _UI_SAMPLE,
            _ROUTES_SAMPLE.replace(
                "return AuthPage(render_login_page())", "return render_login_page()"
            ),
            "login_page shows a sign-in form at /login on no layout",
            id="a page with a sign-in form on no layout",
        ),
        pytest.param(
            _UI_SAMPLE
            + """
def switch_account():
    return Button(hx_post="/login/submit")
""",
            _ROUTES_SAMPLE,
            "names /login/submit, where skuel.js cannot see it",
            id="a sign-in path that is no form's action",
        ),
        pytest.param(
            _UI_SAMPLE.replace('action="/register/submit"', 'action="/join"'),
            _ROUTES_SAMPLE,
            "no form under ui/ posts to /register/submit",
            id="a sign-in door with no form",
        ),
    ],
)
def test_a_page_problem_is_named(ui: str, routes: str, names: str) -> None:
    problems = _page_problems(ui, routes)

    assert any(names in problem for problem in problems), problems


@pytest.mark.parametrize(
    ("script", "htmx", "names"),
    [
        pytest.param(
            _SCRIPT_SAMPLE,
            _HTMX_SAMPLE.replace("localStorage", "sessionStorage"),
            "does not keep its history snapshots in localStorage",
            id="htmx keeps its snapshots in sessionStorage",
        ),
        pytest.param(
            _SCRIPT_SAMPLE.replace("htmx-history-cache", "htmx-history"),
            _HTMX_SAMPLE,
            "does not keep its history snapshots in localStorage",
            id="the script removes another key",
        ),
        pytest.param(
            _SCRIPT_SAMPLE,
            _HTMX_SAMPLE.replace("hx-history", "hx-snapshot"),
            'hx-history="false"',
            id="htmx no longer reads hx-history",
        ),
    ],
)
def test_an_htmx_history_problem_is_named(script: str, htmx: str, names: str) -> None:
    problems = htmx_history_problems(script, htmx)

    assert any(names in problem for problem in problems), problems
