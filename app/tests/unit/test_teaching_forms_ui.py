"""Unit tests for the teaching forms list: the page, its search box and the list fragment.

`/teaching/forms` lists the form templates; its box searches them through
`/teaching/forms/list-fragment?q=`, and the page reads the same `?q=`, so a typed search, an
Enter without JS, a bookmark and a reload all give one list. Both doors read through one
loader: a blank query lists (`FormTemplateOperations.list`), any other query searches
(`FormTemplateOperations.search`), and a search that fails answers the error banner, never an
empty list or a card.

The service is a stand-in (`MagicMock` with `AsyncMock` reads), the role gate and the sidebar
page are patched out, and each handler is called as `@require_role` calls it, with the
`current_user` it injects. The search behind the stand-in, over a real graph and through the
real app, is `tests/integration/routes/test_teaching_forms_search_door.py`.
"""

import inspect
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import HttpHeader, to_xml

import adapters.inbound.teaching_forms_ui as tfu
from core.models.enums.user_enums import UserRole
from core.ports.form_protocols import FormTemplateOperations
from core.services.forms.form_template_service import FormTemplateService
from core.utils.result_simplified import Errors, Result
from tests.helpers.route_collector import RegisteredHandlers, route_collector

PAGE = "/teaching/forms"
FRAGMENT = "/teaching/forms/list-fragment"
DOORS = (PAGE, FRAGMENT)


class _FakeTemplate:
    def __init__(self, uid: str, title: str, instructions: str = "") -> None:
        self.uid = uid
        self.title = title
        self.instructions = instructions
        self.form_schema: dict[str, object] = {}


SURVEY = _FakeTemplate("ft_1", "Survey")
WEEKLY = _FakeTemplate("ft_2", "Weekly reflection", "Write a few lines about your week.")


def _identity_decorator(fn):
    return fn


def _fake_require_role(*_args, **_kwargs):
    return _identity_decorator


def _caller(uid: str, role: UserRole = UserRole.TEACHER) -> SimpleNamespace:
    """Stand-in for the User `@require_role` injects (a teacher's reads are scoped)."""
    return SimpleNamespace(uid=uid, role=role, has_permission=role.has_permission)


def _fake_render(content, active, request):
    return content


def _service(
    listed: list[_FakeTemplate] | None = None,
    found: Result[Any] | None = None,  # boundary: a stand-in's answer, any shape
) -> MagicMock:
    """A template service whose list holds `listed` and whose search answers `found`."""
    listed = [SURVEY, WEEKLY] if listed is None else listed
    service = MagicMock()
    service.list = AsyncMock(return_value=Result.ok((listed, len(listed))))
    service.search = AsyncMock(return_value=found if found is not None else Result.ok([WEEKLY]))
    service.count_submissions = AsyncMock(return_value=Result.ok(3))
    return service


@pytest.fixture
def routes(monkeypatch: pytest.MonkeyPatch):
    """Register the routes over a given service; returns a function of the service."""
    # require_role is applied as a decorator at route-creation time — patch before create.
    monkeypatch.setattr(tfu, "require_role", _fake_require_role)
    monkeypatch.setattr(tfu, "render_teaching_sidebar_page", _fake_render)

    def register(service: MagicMock) -> RegisteredHandlers:
        rt, handlers = route_collector()
        tfu.create_teaching_forms_ui_routes(rt, service, MagicMock(), MagicMock())
        return handlers

    return register


async def _answer(
    handlers: RegisteredHandlers,
    door: str,
    q: str | None = None,
    caller: Any = None,  # boundary: the injected user stand-in
) -> tuple[str, dict[str, str]]:
    """The door's HTML and its response headers (the fragment's `HX-Replace-Url`)."""
    # boundary: a handler's keyword arguments, each its own type
    kwargs: dict[str, Any] = {"request": MagicMock(), "current_user": caller or _caller("user_t")}
    if q is not None:
        kwargs["q"] = q
    answer = await handlers[door, "GET"](**kwargs)
    if isinstance(answer, tuple):
        parts = [part for part in answer if not isinstance(part, HttpHeader)]
        headers = {part.k: part.v for part in answer if isinstance(part, HttpHeader)}
        return "".join(to_xml(part) for part in parts), headers
    return to_xml(answer), {}


def _tight(html: str) -> str:
    """``html`` without the whitespace between tags."""
    return re.sub(r">\s+<", "><", html.strip())


# --------------------------------------------------------------------------- the list


async def test_forms_list_unpacks_list_int_tuple(routes):
    """The list reads `FormTemplateOperations.list`, whose value is `(templates, total)`:
    the page unpacks that pair and draws a card for each template in it."""
    service = _service(listed=[SURVEY])
    handlers = routes(service)

    rendered, _ = await _answer(handlers, PAGE)

    # The template title only appears if the LIST (not the tuple) was iterated.
    assert "Survey" in rendered
    # The count is scoped to the caller's classrooms — see
    # tests/integration/routes/test_unscoped_uid_read_ownership.py for why.
    service.count_submissions.assert_awaited_once_with("ft_1", "user_t")


async def test_forms_list_does_not_render_a_failed_count_as_zero(routes):
    """A backend failure must not read as "this classroom has no submissions".

    `_count_or_error` propagates the failure deliberately; rendering 0 here
    would spend that signal to tell a teacher something false about their
    students while the database is down.
    """
    service = _service(listed=[SURVEY])
    service.count_submissions = AsyncMock(
        return_value=Result.fail(Errors.database(operation="count", message="Neo4j unavailable"))
    )
    handlers = routes(service)

    rendered, _ = await _answer(handlers, PAGE)

    assert "count unavailable" in rendered
    # The page still renders — one broken count does not blank the list.
    assert "Survey" in rendered
    assert "0 submissions" not in rendered


# --------------------------------------------------------------------------- the box


@pytest.mark.parametrize("door", DOORS)
@pytest.mark.parametrize("q", ["", "   "], ids=["blank", "spaces"])
async def test_a_blank_query_lists_every_template(routes, door, q):
    """Blank or only spaces is no search: the full list, through `list`, never `search`
    (which refuses a blank query)."""
    service = _service()
    handlers = routes(service)

    rendered, _ = await _answer(handlers, door, q)

    service.list.assert_awaited_once_with(
        limit=tfu.TEMPLATE_LIST_LIMIT, order_by="created_at", order_desc=True
    )
    service.search.assert_not_awaited()
    assert "Survey" in rendered and "Weekly reflection" in rendered
    assert 'id="form-template-match-count"' not in rendered


@pytest.mark.parametrize("door", DOORS)
async def test_a_query_searches_trimmed_and_says_how_many_match(routes, door):
    """A query is trimmed and searched with the list's own limit; the line above the cards
    names how many match, and carries the same sentence for the screen-reader announcer."""
    service = _service(found=Result.ok([WEEKLY]))
    handlers = routes(service)

    rendered, _ = await _answer(handlers, door, "  Weekly  ")

    service.search.assert_awaited_once_with("Weekly", limit=tfu.TEMPLATE_LIST_LIMIT)
    service.list.assert_not_awaited()
    assert "Weekly reflection" in rendered
    assert "Survey" not in rendered
    line = "1 template matches “Weekly”"
    assert f">{line}</p>" in rendered
    assert f'data-announce="{line}"' in rendered
    assert 'id="form-template-match-count"' in rendered


async def test_several_matches_are_counted_in_the_plural(routes):
    service = _service(found=Result.ok([SURVEY, WEEKLY]))
    handlers = routes(service)

    rendered, _ = await _answer(handlers, FRAGMENT, "e")

    assert "2 templates match “e”" in rendered


def _templates(n: int) -> list[_FakeTemplate]:
    return [_FakeTemplate(f"ft_{i}", f"Template {i}") for i in range(n)]


@pytest.mark.parametrize("door", DOORS)
async def test_a_search_at_its_limit_says_it_shows_the_first_of_them(routes, door):
    """A search that answers as many templates as it may has not said how many match: the
    line says these are the first of them, and is what the announcer reads."""
    handlers = routes(_service(found=Result.ok(_templates(tfu.TEMPLATE_LIST_LIMIT))))

    rendered, _ = await _answer(handlers, door, "e")

    line = f"Showing the first {tfu.TEMPLATE_LIST_LIMIT} templates that match \u201ce\u201d"
    assert f">{line}</p>" in rendered
    assert f'data-announce="{line}"' in rendered
    assert "templates match \u201ce\u201d" not in rendered
    assert rendered.count("View Submissions") == tfu.TEMPLATE_LIST_LIMIT


async def test_one_short_of_the_limit_is_counted(routes):
    handlers = routes(_service(found=Result.ok(_templates(tfu.TEMPLATE_LIST_LIMIT - 1))))

    rendered, _ = await _answer(handlers, FRAGMENT, "e")

    assert f"{tfu.TEMPLATE_LIST_LIMIT - 1} templates match \u201ce\u201d" in rendered
    assert "Showing the first" not in rendered


async def test_the_limit_the_line_reads_is_the_lists_own(routes, monkeypatch):
    """The cap is `TEMPLATE_LIST_LIMIT`, the one limit the search is asked for, not a number
    of the line's own: lowered to 3, a search answering 3 templates is the capped one."""
    monkeypatch.setattr(tfu, "TEMPLATE_LIST_LIMIT", 3)
    service = _service(found=Result.ok(_templates(3)))
    handlers = routes(service)

    rendered, _ = await _answer(handlers, FRAGMENT, "e")

    service.search.assert_awaited_once_with("e", limit=3)
    assert "Showing the first 3 templates that match \u201ce\u201d" in rendered


@pytest.mark.parametrize("door", DOORS)
async def test_a_long_query_is_cut_to_the_cap(routes, door):
    """A query longer than the cap is searched as its first `FORM_TEMPLATE_QUERY_MAX`
    characters, after trimming."""
    service = _service()
    handlers = routes(service)
    query = "a" * 180 + "b" * 70

    await _answer(handlers, door, f"  {query}  ")

    service.search.assert_awaited_once_with(query[:200], limit=tfu.TEMPLATE_LIST_LIMIT)
    assert tfu.FORM_TEMPLATE_QUERY_MAX == 200


@pytest.mark.parametrize("door", DOORS)
async def test_no_match_says_so_unlike_an_empty_corpus(routes, door):
    """No match is its own sentence, announced, with a way back to the full list; it is not
    the empty state a corpus with no templates shows."""
    service = _service(found=Result.ok([]))
    handlers = routes(service)

    rendered, _ = await _answer(handlers, door, "zebra")

    assert 'id="form-template-no-match"' in rendered
    assert "No form templates match “zebra”." in rendered
    assert 'data-announce="No form templates match' in rendered
    assert 'href="/teaching/forms"' in rendered and "Clear search" in rendered
    assert "Create form templates to see them here." not in rendered
    assert "View Submissions" not in rendered


@pytest.mark.parametrize("door", DOORS)
async def test_a_failed_search_answers_the_banner_not_a_list(routes, door):
    """A failed search is answered: the error banner, and neither an empty list, a
    no-match sentence nor a card, though the list itself would answer (the stand-in's
    `list` holds two templates, so a door that fell back to it would draw them)."""
    service = _service(found=Result.fail(Errors.database(operation="search", message="down")))
    handlers = routes(service)

    rendered, _ = await _answer(handlers, door, "Weekly")

    assert "Could not search form templates. Please try again." in rendered
    assert "View Submissions" not in rendered
    assert "No form templates" not in rendered
    assert 'id="form-template-match-count"' not in rendered
    service.list.assert_not_awaited()


@pytest.mark.parametrize("door", DOORS)
async def test_a_search_counts_what_the_caller_may_open(routes, door):
    """The badges in a search are counted as the list's: a teacher's within their
    classrooms (their uid), an admin's across every classroom (no uid)."""
    service = _service(found=Result.ok([WEEKLY]))
    handlers = routes(service)

    await _answer(handlers, door, "Weekly", _caller("user_t", UserRole.TEACHER))
    await _answer(handlers, door, "Weekly", _caller("user_a", UserRole.ADMIN))

    assert [call.args for call in service.count_submissions.await_args_list] == [
        ("ft_2", "user_t"),
        ("ft_2", None),
    ]


async def test_the_fragment_replaces_the_address_with_the_page_url(routes):
    """The box keeps its query in the address as the teacher types: the fragment names the
    page URL with `q`, and the bare page URL once the box is cleared."""
    handlers = routes(_service())

    _, typed = await _answer(handlers, FRAGMENT, " Weekly reflection ")
    _, cleared = await _answer(handlers, FRAGMENT, "")

    assert typed == {"HX-Replace-Url": "/teaching/forms?q=Weekly+reflection"}
    assert cleared == {"HX-Replace-Url": "/teaching/forms"}


async def test_the_fragment_answers_the_lists_contents_the_page_wraps(routes):
    """The page draws the list region; the fragment answers what goes inside it (the box
    swaps the region's content, so the region the announcer reads stays one node)."""
    handlers = routes(_service())

    page, _ = await _answer(handlers, PAGE, "Weekly")
    fragment, _ = await _answer(handlers, FRAGMENT, "Weekly")

    assert f'id="{tfu.FORM_TEMPLATE_LIST_ID}"' in page
    assert f'id="{tfu.FORM_TEMPLATE_LIST_ID}"' not in fragment
    assert "1 template matches" in fragment
    # to_xml indents by depth, so the two are compared without the whitespace between tags.
    assert _tight(fragment) in _tight(page)


async def test_the_page_draws_the_box_with_its_query(routes):
    """The page's box searches through the fragment, keeps the query it was opened with,
    and is labelled for a screen reader; without JS its form GETs the page."""
    handlers = routes(_service())

    rendered, _ = await _answer(handlers, PAGE, "Weekly")

    assert 'id="form-template-search"' in rendered
    assert 'type="search"' in rendered and 'name="q"' in rendered
    assert 'value="Weekly"' in rendered
    assert 'maxlength="200"' in rendered
    assert (
        '<label for="form-template-search" class="sr-only">Search form templates</label>'
        in rendered
    )
    assert 'hx-get="/teaching/forms/list-fragment"' in rendered
    assert 'hx-swap="innerHTML"' in rendered
    # Typing and Enter share one sync on the form: a new request replaces one in flight.
    assert 'hx-sync="closest form:replace"' in rendered
    assert re.search(r'<form [^>]*hx-sync="this:replace"', rendered)
    assert 'action="/teaching/forms"' in rendered and 'method="get"' in rendered


async def test_no_templates_at_all_hides_the_box(routes):
    """With no template to search, the empty state stands alone; with one, the box is drawn."""
    empty = routes(_service(listed=[]))
    some = routes(_service(listed=[SURVEY]))

    nothing, _ = await _answer(empty, PAGE)
    one, _ = await _answer(some, PAGE)

    assert "No form templates" in nothing and "Create form templates to see them here." in nothing
    assert 'id="form-template-search"' not in nothing
    assert 'id="form-template-search"' in one


def test_both_doors_answer_get_only(routes):
    """The page and the fragment are reads: each registers GET alone (POST answers 405)."""
    handlers = routes(_service())

    assert handlers.methods(PAGE) == {"GET"}
    assert handlers.methods(FRAGMENT) == {"GET"}


def test_the_route_protocol_declares_the_search_the_service_answers():
    """The route calls what its protocol names: `FormTemplateOperations` declares `search`,
    and `FormTemplateService` answers every member the protocol declares with the same
    parameters (mypy holds the same at the composition root's `Services(form_templates=…)`)."""
    declared = {
        name
        for name, member in inspect.getmembers(FormTemplateOperations)
        if not name.startswith("_") and callable(member)
    }
    assert "search" in declared
    for name in sorted(declared):
        wanted = inspect.signature(getattr(FormTemplateOperations, name)).parameters
        given = inspect.signature(getattr(FormTemplateService, name)).parameters
        assert [(p.name, p.default) for p in wanted.values()] == [
            (p.name, p.default) for p in given.values()
        ], name
