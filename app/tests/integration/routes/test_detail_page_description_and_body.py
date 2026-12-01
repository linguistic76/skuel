"""What the PathStep page and the Ku page show for a description and a lesson body.

Read over HTTP from the two content fragments (``/explore/ps/{uid}/content`` and
``/explore/ku/{uid}/content``) against the whole wired route tree, anonymous and signed
in. Each page is read for four shapes of authored content: a description only, a lesson
body only, both, and neither. Each row is written by the composed ingestion service the
content-vault sync runs (``ingest_directory``), so a lesson body lands on the ``:Content``
subtree through the chunk step, where a real one does.

The step page shows a description in its hero card, in the paragraph under the title, and
a lesson body under "The idea"; neither stands in for the other. A step whose body renders
nothing says so under "The idea", in one line that is not a prose block. The step page is
also read for three file bodies of its own: blank, only a link definition (both render
nothing), and only an HTML comment (renders markup with no visible text).

The Ku page shows a description as its lead, in plain text, in the paragraph directly under
the title and above the reading time and the reader's controls, and a lesson body below
them; neither stands in for the other. With no body it shows no body section and no reading
time; with neither a description nor a body it shows one line that is not a prose block. Its
end-of-read marker stays in every shape, and the meta row's "·" sits only between two things.
The Ku page is also read for a description that carries markdown and a tag, shown verbatim.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import TYPE_CHECKING

import httpx
import pytest
import pytest_asyncio
from starlette.responses import PlainTextResponse

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import touch_forward, wipe
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from neo4j import AsyncDriver

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
]

MARK = "zzzbodyshape"
LEARNER = seed_user_uid(f"{MARK}l")

DESCRIPTION = "Zzz the description, in one sentence."
BODY_MARKDOWN = "Zzz the lesson body.\n\n## Zzz a lesson heading\n\nZzz more of the lesson.\n"
#: Text the rendered lesson body carries, from its first paragraph and its last.
BODY_TEXT = ("Zzz the lesson body.", "Zzz more of the lesson.")
NO_CONTENT = "No content available."
NOT_WRITTEN = "The lesson for this step is not written yet."
NOTHING_WRITTEN = "Nothing is written for this idea yet."
#: A Ku description carrying markdown and a tag; the lead shows it as written.
MARKED_UP = "Zzz a *marked* [description](https://example.com/zzz) with <b>a tag</b>."
READING = re.compile(r"\b\d+ min read\b")

#: Each shape: (description, lesson body).
SHAPES: dict[str, tuple[str, str]] = {
    "description-only": (DESCRIPTION, ""),
    "body-only": ("", BODY_MARKDOWN),
    "both": (DESCRIPTION, BODY_MARKDOWN),
    "neither": ("", ""),
}
#: Step pages only: file bodies that show no lesson text.
STEP_ONLY_SHAPES: dict[str, tuple[str, str]] = {
    "blank-body": ("", "   \n\n\t\n"),
    "link-definition-body": ("", "[zzz]: https://example.com/zzz\n"),
    "comment-body": ("", "<!-- Zzz the lesson goes here. -->\n"),
}
#: Ku pages only: a description written in markdown, with a tag, and no body.
KU_ONLY_SHAPES: dict[str, tuple[str, str]] = {
    "marked-up-description": (MARKED_UP, ""),
}

CALLERS = ["anonymous", "learner"]


def _uid(kind: str, shape: str) -> str:
    return f"{kind}.{MARK}.{shape}"


def _write(vault: Path, kind: str, shape: str) -> None:
    """One content-vault file of ``kind`` (``ps`` or ``ku``) in ``shape``."""
    description, body = (SHAPES | STEP_ONLY_SHAPES | KU_ONLY_SHAPES)[shape]
    uid = _uid(kind, shape)
    lines = [f"type: {kind}", f"uid: {uid}", f"title: {MARK} {kind} {shape}"]
    if description:
        lines.append(f"description: {description}")
    path = vault / f"{uid}.md"
    path.write_text("---\n" + "\n".join(lines) + "\n---\n" + body)
    touch_forward(path)


async def _wipe_all(driver: AsyncDriver) -> None:
    """The learner, every marked node, and the ``:Content`` subtree under each."""
    async with driver.session() as session:
        await session.run(
            """
            MATCH (n:Entity) WHERE n.uid CONTAINS $mark
            OPTIONAL MATCH (n)-[:HAS_CONTENT]->(content:Content)
            OPTIONAL MATCH (content)-[:HAS_CHUNK]->(chunk:ContentChunk)
            DETACH DELETE chunk, content
            """,
            mark=MARK,
        )
    await wipe(driver, LEARNER, MARK)


def _client(app: FastHTMLApp) -> httpx.AsyncClient:
    token = mint_token()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def clients(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[dict[str, httpx.AsyncClient]]:
    """An anonymous client and a signed-in learner over the whole wired route tree."""
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    await _wipe_all(driver)
    async with driver.session() as session:
        await session.run(
            """
            MERGE (u:User {uid: $uid})
            SET u.title = $uid, u.display_name = $uid, u.email = $uid + '@example.com',
                u.role = 'registered', u.created_at = datetime(), u.updated_at = datetime()
            """,
            uid=LEARNER,
        )
    vault: Path = tmp_path_factory.mktemp("detail_page_body_vault")
    for shape in SHAPES:
        _write(vault, "ps", shape)
        _write(vault, "ku", shape)
    for shape in STEP_ONLY_SHAPES:
        _write(vault, "ps", shape)
    for shape in KU_ONLY_SHAPES:
        _write(vault, "ku", shape)
    # The composed ingestion — the content-vault sync's own service, chunk step included.
    synced = await services.unified_ingestion.ingest_directory(vault, ingestion_mode="smart")
    assert synced.is_ok, synced
    assert not synced.value.errors, synced.value.errors

    container = skuel_app.state.container
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="detail-page-body-test-key")
    await _wire_all_routes(
        app, rt, container.services, container.config, container.prometheus_metrics
    )

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    async with _client(app) as anonymous, _client(app) as learner:
        assert (await learner.get(f"/sign-in/{LEARNER}")).status_code == 200
        yield {"anonymous": anonymous, "learner": learner}
    await _wipe_all(driver)


# ---------------------------------------------------------------------------
# Reading the rendered fragment
# ---------------------------------------------------------------------------

_VOID = frozenset({"area", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source"})


def _squash(words: list[str]) -> str:
    return " ".join(" ".join(words).split())


#: Ku page elements read by id: the lead, the meta row (reading time and the reader's
#: controls), the end-of-read marker.
_KU_PARTS = {"ku-lead": "lead", "ku-meta": "meta", "ku-end-of-read": "marker"}


class _Page(HTMLParser):
    """A rendered fragment read as a reader sees it.

    ``text`` is every visible word. ``parts`` holds the text of the elements below, each
    absent when the page renders no such element: ``hero`` is the ``<p>`` that directly
    follows the step title (``h1#ps-title``), ``idea`` the "The idea" section
    (``aria-labelledby="idea-h"``), ``prose`` the first ``skuel-prose`` block, and ``lead``,
    ``meta`` and ``marker`` the Ku page's elements in ``_KU_PARTS``. ``after_title`` names
    the first element that opens after the page's ``h1`` closes (``tag#id``). ``order``
    lists ``title``, each part, and ``line`` (the Ku page's "nothing is written" line) in
    the order the page first renders them.
    """

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.text = ""
        self.parts: dict[str, str] = {}
        self.order: list[str] = []
        self.after_title: str | None = None
        self._words: list[str] = []
        self._open: dict[str, tuple[int, list[str]]] = {}
        self._depth = 0
        self._skip = 0
        self._title_depth: int | None = None
        self._step_title = False
        self._after_title = False
        self.feed(html)
        self.close()
        self.text = _squash(self._words)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if self._after_title:
            self._after_title = False
            self.after_title = f"{tag}#{attributes.get('id') or ''}"
            if self._step_title and tag == "p":
                self._begin("hero")
        if tag == "h1" and self._title_depth is None and "title" not in self.order:
            self._title_depth = self._depth
            self._step_title = attributes.get("id") == "ps-title"
            self.order.append("title")
        if attributes.get("aria-labelledby") == "idea-h":
            self._begin("idea")
        if "skuel-prose" in (attributes.get("class") or "").split():
            self._begin("prose")
        if (part := _KU_PARTS.get(attributes.get("id") or "")) is not None:
            self._begin(part)
        if tag not in _VOID:
            self._depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip -= 1
        if tag in _VOID:
            return
        self._depth -= 1
        for part, (depth, words) in list(self._open.items()):
            if depth == self._depth:
                del self._open[part]
                self.parts[part] = _squash(words)
        if self._title_depth == self._depth:
            self._title_depth = None
            self._after_title = True

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self._words.append(data)
        for _, words in self._open.values():
            words.append(data)
        if NOTHING_WRITTEN in data and "line" not in self.order:
            self.order.append("line")

    def _begin(self, part: str) -> None:
        if part not in self.parts and part not in self._open:
            self._open[part] = (self._depth, [])
            self.order.append(part)

    def count(self, phrase: str) -> int:
        """How many times ``phrase`` appears in the visible text."""
        return self.text.count(phrase)


async def _read(clients: dict[str, httpx.AsyncClient], caller: str, kind: str, shape: str) -> _Page:
    """The ``kind`` page's content fragment for the row in ``shape``, as ``caller`` reads it."""
    response = await clients[caller].get(f"/explore/{kind}/{_uid(kind, shape)}/content")
    assert response.status_code == 200, response.text[:300]
    page = _Page(response.text)
    # The row's own page, not the not-found state: every assertion of an absence below
    # would hold on that too.
    assert f"{MARK} {kind} {shape}" in page.text, page.text[:300]
    return page


# ---------------------------------------------------------------------------
# The step page
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_step_with_a_description_only_shows_it_once_in_the_hero_and_no_lesson_yet(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    """The description stays in the hero; "The idea" holds the one line, in no prose block."""
    page = await _read(clients, caller, "ps", "description-only")

    assert page.parts.get("hero") == DESCRIPTION
    assert page.parts.get("idea") == f"The idea {NOT_WRITTEN}"
    assert "prose" not in page.parts
    assert page.count(NOT_WRITTEN) == 1
    assert page.count(DESCRIPTION) == 1


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_step_with_a_body_only_shows_it_under_the_idea(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    page = await _read(clients, caller, "ps", "body-only")

    assert "hero" not in page.parts
    idea = page.parts.get("idea", "")
    assert idea.startswith("The idea"), idea
    assert all(text in idea for text in BODY_TEXT), idea
    assert page.count(NOT_WRITTEN) == 0


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_step_with_both_shows_the_description_in_the_hero_and_the_body_under_the_idea(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    page = await _read(clients, caller, "ps", "both")

    assert page.parts.get("hero") == DESCRIPTION
    idea = page.parts.get("idea", "")
    assert all(text in idea for text in BODY_TEXT), idea
    assert DESCRIPTION not in idea
    assert page.count(DESCRIPTION) == 1
    assert page.count(NOT_WRITTEN) == 0


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_step_with_neither_shows_no_hero_paragraph_and_no_lesson_yet(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    """No paragraph under the title; "The idea" holds the one line, in no prose block."""
    page = await _read(clients, caller, "ps", "neither")

    assert "hero" not in page.parts
    assert page.parts.get("idea") == f"The idea {NOT_WRITTEN}"
    assert "prose" not in page.parts
    assert page.count(NOT_WRITTEN) == 1
    assert page.count(DESCRIPTION) == 0


@pytest.mark.parametrize("shape", ["blank-body", "link-definition-body"])
@pytest.mark.parametrize("caller", CALLERS)
async def test_a_step_whose_body_renders_nothing_shows_no_lesson_yet(
    clients: dict[str, httpx.AsyncClient], caller: str, shape: str
) -> None:
    """A blank file body stores no lesson body; a body of only a link definition is stored
    and renders to nothing. Both read as no body."""
    page = await _read(clients, caller, "ps", shape)

    assert page.parts.get("idea") == f"The idea {NOT_WRITTEN}"
    assert "prose" not in page.parts
    assert page.count(NOT_WRITTEN) == 1


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_step_whose_body_renders_markup_without_text_keeps_its_prose_block(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    """A body of only an HTML comment renders markup, so it reads as a body: "The idea" holds
    its prose block, which shows no text, and not the line."""
    page = await _read(clients, caller, "ps", "comment-body")

    assert page.parts.get("idea") == "The idea"
    assert page.parts.get("prose") == ""
    assert page.count(NOT_WRITTEN) == 0


# ---------------------------------------------------------------------------
# The Ku page
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_ku_with_a_description_only_shows_it_as_the_lead_and_no_body(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    """The description is the lead, directly under the title; no prose block, no reading time
    and no line follow it, and the end-of-read marker stays."""
    page = await _read(clients, caller, "ku", "description-only")

    assert page.parts.get("lead") == DESCRIPTION
    assert page.after_title == "p#ku-lead"
    assert "prose" not in page.parts
    assert page.count(DESCRIPTION) == 1
    assert READING.search(page.text) is None
    assert page.count(NOTHING_WRITTEN) == 0
    assert page.count(NO_CONTENT) == 0
    expected = (
        ["title", "lead", "meta", "marker"] if caller == "learner" else ["title", "lead", "marker"]
    )
    assert page.order == expected


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_ku_with_a_body_only_shows_the_body_and_no_lead(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    page = await _read(clients, caller, "ku", "body-only")

    assert "lead" not in page.parts
    prose = page.parts.get("prose", "")
    assert all(text in prose for text in BODY_TEXT), prose
    assert page.count(NOTHING_WRITTEN) == 0
    assert page.order == ["title", "meta", "prose", "marker"]


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_ku_with_both_shows_the_lead_then_the_meta_row_then_the_body(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    """The description once, as the lead directly under the title; the body below the meta
    row, without the description."""
    page = await _read(clients, caller, "ku", "both")

    assert page.parts.get("lead") == DESCRIPTION
    assert page.after_title == "p#ku-lead"
    prose = page.parts.get("prose", "")
    assert all(text in prose for text in BODY_TEXT), prose
    assert DESCRIPTION not in prose
    assert page.count(DESCRIPTION) == 1
    assert page.order == ["title", "lead", "meta", "prose", "marker"]


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_ku_with_neither_says_nothing_is_written_once_in_no_prose_block(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    """No lead and no body: one plain line where the body would be, before the marker."""
    page = await _read(clients, caller, "ku", "neither")

    assert "lead" not in page.parts
    assert "prose" not in page.parts
    assert page.count(NOTHING_WRITTEN) == 1
    assert page.count(NO_CONTENT) == 0
    assert READING.search(page.text) is None
    expected = (
        ["title", "meta", "line", "marker"] if caller == "learner" else ["title", "line", "marker"]
    )
    assert page.order == expected


@pytest.mark.parametrize("caller", CALLERS)
async def test_a_ku_description_carrying_markdown_and_a_tag_shows_verbatim(
    clients: dict[str, httpx.AsyncClient], caller: str
) -> None:
    """The lead is plain text: markdown syntax and a tag show as written, escaped."""
    page = await _read(clients, caller, "ku", "marked-up-description")

    assert page.parts.get("lead") == MARKED_UP
    assert "prose" not in page.parts


@pytest.mark.parametrize("shape", ["description-only", "body-only", "both", "neither"])
@pytest.mark.parametrize("caller", CALLERS)
async def test_the_ku_meta_row_shows_the_reading_time_only_with_a_body_and_a_dot_only_between_two_things(
    clients: dict[str, httpx.AsyncClient], caller: str, shape: str
) -> None:
    """The reading time counts the lesson body, so it shows only with one; the reader's
    controls show when signed in; the "·" sits between the two and nowhere else. A signed-out
    reader of a page with no body gets no meta row at all."""
    page = await _read(clients, caller, "ku", shape)
    body = shape in ("body-only", "both")

    meta = page.parts.get("meta")
    if caller == "anonymous" and not body:
        assert meta is None, meta
        # Read from the whole page too, so the absence does not rest on the row's id alone.
        assert READING.search(page.text) is None, page.text[:300]
        assert "·" not in page.text, page.text[:300]
        return
    assert meta is not None
    assert bool(READING.search(meta)) is body, meta
    assert ("Studying" in meta) is (caller == "learner"), meta
    assert meta.count("·") == (1 if body and caller == "learner" else 0), meta
    if body and caller == "anonymous":
        assert READING.fullmatch(meta), meta
