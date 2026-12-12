"""The search page's address: what it chooses, what the page draws, what each answer writes
====================================================================================

``GET /search`` reads three names from its address — ``entity_type`` (a value of the page's
Type list; an input alias reads as its Type), ``revision_state`` (only with the
revised-exercise Type) and ``query`` (trimmed, cut at 200) — draws them chosen, and draws
what their search answers in place of the prompt. A word outside either vocabulary is a bare
400. Every answer ``/search/results`` draws replaces the address with the same three names, never a
word the page would refuse.

The three pages that open it — the GradeBook, the revision page, the review queue's Waiting
view — are pinned in ``tests/integration/test_search_page_address.py`` (and the GradeBook's
action here).
"""

from __future__ import annotations

import html
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import to_xml
from starlette.responses import Response

from adapters.inbound.search_routes import (
    SearchPageAddress,
    create_search_api_routes,
    read_page_address,
    results_address,
)
from adapters.inbound.user_entry_ui import create_user_entry_ui_routes
from core.models.enums.entity_enums import EntityType
from core.models.search_request import SearchResponse
from core.ports.query_types import StudentExchangeSummary
from core.utils.result_simplified import Result
from tests.helpers.route_collector import RegisteredHandlers, route_collector
from ui.gradebook.summary import YOUR_REVISIONS_LABEL
from ui.learning_loop.revised_exercise import (
    ALL_YOUR_REVISIONS_LABEL,
    render_revised_exercise_detail,
)
from ui.search.components import ENTITY_TYPE_CHOICES, SEARCH_PAGE_QUERY_MAX
from ui.search.links import REVISED_EXERCISES_SEARCH_HREF

REVISED = EntityType.REVISED_EXERCISE.value


# ============================================================================
# What the address chooses
# ============================================================================


class TestReadingTheAddress:
    def test_the_page_offers_the_six_activity_types_and_revised_exercises(self) -> None:
        assert ENTITY_TYPE_CHOICES == (
            "task",
            "goal",
            "habit",
            "event",
            "choice",
            "principle",
            REVISED,
        )

    @pytest.mark.parametrize("word", ENTITY_TYPE_CHOICES)
    def test_each_type_the_page_offers_is_chosen(self, word: str) -> None:
        assert read_page_address(word, None, None).value == SearchPageAddress(entity_type=word)

    @pytest.mark.parametrize(
        ("word", "chosen"),
        [("Revised-Exercise", REVISED), ("REVISED EXERCISE", REVISED), (" task ", "task")],
    )
    def test_an_input_alias_reads_as_its_type(self, word: str, chosen: str) -> None:
        assert read_page_address(word, None, None).value.entity_type == chosen

    @pytest.mark.parametrize("word", ["ku", "ps", "path_step", "user_entry", "tasks", "bogus"])
    def test_a_type_outside_the_pages_list_is_refused(self, word: str) -> None:
        read = read_page_address(word, None, None)

        assert read.is_error
        error = read.expect_error()
        assert error.category.value == "validation"
        assert error.details.get("field") == "entity_type"

    @pytest.mark.parametrize("state", ["to_do", "turned_in"])
    def test_progress_is_chosen_with_the_revised_exercise_type(self, state: str) -> None:
        assert read_page_address(REVISED, state, None).value == SearchPageAddress(
            entity_type=REVISED, revision_state=state
        )

    @pytest.mark.parametrize("type_word", [None, "", "task"])
    def test_progress_without_the_revised_exercise_type_is_no_filter(
        self, type_word: str | None
    ) -> None:
        read = read_page_address(type_word, "to_do", None)

        assert read.is_ok
        assert read.value.revision_state is None

    @pytest.mark.parametrize("state", ["done", "To do", "todo"])
    def test_a_progress_word_outside_its_two_is_refused(self, state: str) -> None:
        read = read_page_address(REVISED, state, None)

        assert read.is_error
        assert read.expect_error().details.get("field") == "revision_state"

    def test_the_query_is_trimmed_and_cut(self) -> None:
        assert read_page_address(None, None, "  kestrel  ").value.query == "kestrel"
        long = "k" * (SEARCH_PAGE_QUERY_MAX + 50)
        assert read_page_address(None, None, long).value.query == "k" * SEARCH_PAGE_QUERY_MAX

    @pytest.mark.parametrize("blank", [None, "", "   "])
    def test_a_blank_word_chooses_nothing(self, blank: str | None) -> None:
        address = read_page_address(blank, blank, blank).value

        assert address == SearchPageAddress()
        assert not address.chooses_anything
        assert address.url() == "/search"


class TestTheAddressWritten:
    def test_the_three_names_in_one_order(self) -> None:
        address = SearchPageAddress(
            entity_type=REVISED, revision_state="to_do", query="field notes"
        )

        assert address.url() == (
            "/search?entity_type=revised_exercise&revision_state=to_do&query=field+notes"
        )

    @pytest.mark.parametrize(
        ("sent", "written"),
        [
            ((REVISED, None, None), "/search?entity_type=revised_exercise"),
            (
                (REVISED, "turned_in", None),
                "/search?entity_type=revised_exercise&revision_state=turned_in",
            ),
            ((None, None, "hedgerow"), "/search?query=hedgerow"),
            ((None, None, None), "/search"),
            (("bogus", None, None), "/search"),
            ((REVISED, "done", "kestrel"), "/search?entity_type=revised_exercise&query=kestrel"),
            (("task", "to_do", None), "/search?entity_type=task"),
        ],
    )
    def test_the_address_written_for_what_the_controls_sent(
        self, sent: tuple[str | None, str | None, str | None], written: str
    ) -> None:
        assert results_address(*sent).url() == written

    @pytest.mark.parametrize(
        "sent",
        [
            ("bogus", "to_do", "kestrel"),
            ("ku", None, None),
            (REVISED, "done", None),
            ("Revised-Exercise", "turned_in", "x" * 300),
        ],
    )
    def test_the_address_written_is_one_the_page_reads(
        self, sent: tuple[str | None, str | None, str | None]
    ) -> None:
        written = results_address(*sent)

        read_back = read_page_address(written.entity_type, written.revision_state, written.query)

        assert read_back.is_ok
        assert read_back.value == written


# ============================================================================
# The page, drawn from its address
# ============================================================================


def _request(path: str = "/search") -> SimpleNamespace:
    return SimpleNamespace(
        method="GET",
        session={"user_uid": "user_caller"},
        url=SimpleNamespace(path=path),
        headers={},
        query_params={},
        cookies={},
    )


def _revision_row() -> dict[str, Any]:  # boundary: a search result row, as the router answers it
    return {
        "uid": "re_one",
        "title": "Revision 1",
        "_domain": REVISED,
        "instructions": "Add the date of each sighting.",
        "revision_number": 1,
        "student_uid": "user_caller",
        "_graph_context": {"revises_exercise": [{"title": "Field notes on the kestrel"}]},
        "_row_facts": {
            "revision_state": "to_do",
            "owner_name": "Ms Rivera",
            "addressee_name": "Sam",
        },
    }


@pytest.fixture
def page() -> tuple[RegisteredHandlers, MagicMock]:
    rt, registry = route_collector()
    search_router = MagicMock()
    search_router.list_nous_subtopics = AsyncMock(return_value=Result.ok([]))
    search_router.list_tags = AsyncMock(return_value=Result.ok([]))
    search_router.faceted_search = AsyncMock(
        return_value=Result.ok(
            SearchResponse(results=[_revision_row()], total=1, limit=20, offset=0, search_time_ms=1)
        )
    )
    ku_service = MagicMock()
    ku_service.list_nous_topics = AsyncMock(return_value=Result.ok(["body"]))
    create_search_api_routes(rt=rt, search_router=search_router, ku_service=ku_service)
    return registry, search_router


def _select(markup: str, name: str) -> str:
    match = re.search(rf'<select[^>]*name="{name}".*?</select>', markup, re.DOTALL)
    assert match is not None, name
    return match.group(0)


def _chosen(markup: str, name: str) -> list[str]:
    return re.findall(r'<option value="([^"]*)" selected>', _select(markup, name))


class TestThePage:
    @pytest.mark.asyncio
    async def test_an_address_naming_nothing_draws_the_prompt_and_searches_nothing(
        self, page: tuple[RegisteredHandlers, MagicMock]
    ) -> None:
        registry, search_router = page

        markup = to_xml(await registry["/search", "GET"](_request()))

        assert "Enter a search query to begin" in markup
        assert _chosen(markup, "entity_type") == []
        search_router.faceted_search.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_the_type_the_address_chose_is_drawn_chosen_with_its_list(
        self, page: tuple[RegisteredHandlers, MagicMock]
    ) -> None:
        registry, search_router = page

        markup = to_xml(await registry["/search", "GET"](_request(), entity_type=REVISED))

        assert _chosen(markup, "entity_type") == [REVISED]
        # The component adopts the select's value: a plain x-model would write its own
        # empty Type over the server's choice.
        type_select = _select(markup, "entity_type")
        assert 'x-model.fill="entityType"' in type_select
        assert 'x-model="entityType"' not in type_select
        assert "Enter a search query to begin" not in markup
        assert 'data-revision-uid="re_one"' in markup
        (request, user_uid), _ = search_router.faceted_search.await_args
        assert user_uid == "user_caller"
        assert request.entity_types == [REVISED]

    @pytest.mark.asyncio
    async def test_progress_and_the_query_the_address_chose_are_drawn_and_searched(
        self, page: tuple[RegisteredHandlers, MagicMock]
    ) -> None:
        registry, search_router = page

        markup = to_xml(
            await registry["/search", "GET"](
                _request(), entity_type=REVISED, revision_state="to_do", query=" kestrel "
            )
        )

        assert _chosen(markup, "revision_state") == ["to_do"]
        assert re.search(r'name="query"[^>]*value="kestrel"', markup)
        # The box holds no more than the address carries, so the address the results
        # write back is the query they searched.
        assert re.search(rf'name="query"[^>]*maxlength="{SEARCH_PAGE_QUERY_MAX}"', markup)
        (request, _user), _ = search_router.faceted_search.await_args
        assert request.query_text == "kestrel"
        assert request.revision_to_do is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "address",
        [
            {"entity_type": "bogus"},
            {"entity_type": "ku"},
            {"entity_type": REVISED, "revision_state": "done"},
        ],
    )
    async def test_a_word_the_page_does_not_know_is_a_bare_400(
        self, page: tuple[RegisteredHandlers, MagicMock], address: dict[str, str]
    ) -> None:
        registry, search_router = page

        answer = await registry["/search", "GET"](_request(), **address)

        assert isinstance(answer, Response)
        assert answer.status_code == 400
        assert answer.media_type == "text/plain"
        search_router.faceted_search.assert_not_awaited()


class TestTheResultsWriteTheAddress:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("sent", "written"),
        [
            ({"entity_type": REVISED}, "/search?entity_type=revised_exercise"),
            (
                {"entity_type": REVISED, "revision_state": "to_do", "sort_order": "title_asc"},
                "/search?entity_type=revised_exercise&revision_state=to_do",
            ),
            ({"query": "hedgerow"}, "/search?query=hedgerow"),
            ({}, "/search"),
            ({"entity_type": "bogus"}, "/search"),
        ],
    )
    async def test_every_answer_replaces_the_address(
        self, page: tuple[RegisteredHandlers, MagicMock], sent: dict[str, str], written: str
    ) -> None:
        registry, _router = page

        answer = await registry["/search/results", "GET"](_request("/search/results"), **sent)

        assert isinstance(answer, tuple)
        _fragment, header = answer
        assert (header.k, header.v) == ("HX-Replace-Url", written)


# ============================================================================
# The ways in
# ============================================================================


def _exchange_row() -> StudentExchangeSummary:
    return {
        "exercise_uid": "ex.one",
        "exercise_title": "Field notes on the kestrel",
        "exercise_removed": False,
        "latest_entry_uid": "ue_one",
        "latest_entry_status": "revision_requested",
        "latest_entry_created_at": "2026-12-02T09:00:00+00:00",
        "latest_report_uid": "er_one",
        "latest_report_source": "human",
        "latest_report_created_at": "2026-12-02T10:00:00+00:00",
        "entry_count": 1,
        "report_count": 1,
        "exchange_status": "revision_requested",
        "latest_activity_at": "2026-12-02T10:00:00+00:00",
        "latest_entry_revised_after_feedback": False,
        "latest_entry_shared": False,
    }


def test_the_link_opens_the_search_page_on_revised_exercises() -> None:
    assert REVISED_EXERCISES_SEARCH_HREF == "/search?entity_type=revised_exercise"
    assert read_page_address(REVISED, None, None).value.url() == REVISED_EXERCISES_SEARCH_HREF


@pytest.mark.asyncio
@pytest.mark.parametrize("has_exchanges", [False, True], ids=["none", "some"])
async def test_the_gradebook_header_carries_your_revisions_for_every_reader(
    has_exchanges: bool,
) -> None:
    exercises: list[StudentExchangeSummary] = [_exchange_row()] if has_exchanges else []
    rt, registry = route_collector()
    orchestrator = SimpleNamespace(
        get_student_exchange_summaries=AsyncMock(
            return_value=Result.ok({"exercises": exercises, "other_feedback": []})
        ),
        get_activity_report_history=AsyncMock(return_value=Result.ok([])),
    )
    create_user_entry_ui_routes(
        rt, SimpleNamespace(), orchestrator=orchestrator, journal_batch=SimpleNamespace()
    )
    request = _request("/gradebook")

    markup = to_xml(await registry["/gradebook", "GET"](request))

    links = re.findall(
        rf'<a[^>]*href="{re.escape(html.escape(REVISED_EXERCISES_SEARCH_HREF))}"[^>]*>(.*?)</a>',
        markup,
        re.DOTALL,
    )
    assert len(links) == 1
    assert YOUR_REVISIONS_LABEL in links[0]


@pytest.mark.parametrize("by_owner", [False, True], ids=["student", "teacher"])
def test_the_revision_page_links_every_revision(by_owner: bool) -> None:
    revision = SimpleNamespace(
        uid="re_one", title="Revision 1", instructions="Add dates.", revision_number=1,
        original_exercise_uid="ex.a.b", report_uid=None, created_at=None, feedback_points=(),
        revision_rationale=None, student_uid="user_student", user_uid="user_teacher",
    )  # fmt: skip
    standing = {
        "revision_state": "to_do", "basis": None, "rests_on": None, "exercise_title": "An exercise",
        "last_title": None, "owner_name": "Ms Rivera", "addressee_name": "Lee",
        "owner_role": "teacher", "newer_revision": None, "student_exchange": True,
        "teacher_exchange": True,
    }  # fmt: skip

    markup = to_xml(
        render_revised_exercise_detail(revision, standing, by_owner=by_owner, teaches=by_owner)
    )

    links = re.findall(
        rf'<a[^>]*href="{re.escape(html.escape(REVISED_EXERCISES_SEARCH_HREF))}"[^>]*>(.*?)</a>',
        markup,
        re.DOTALL,
    )
    assert len(links) == 1
    assert html.unescape(links[0]).strip() == ALL_YOUR_REVISIONS_LABEL
