"""A search over several kinds names each kind whose search failed.

``SearchRouter`` answers a search over several kinds — the cross-domain sweep under
``faceted_search`` (the scored text sweep and the faceted sweep), ``intelligent_search``
and ``advanced_search`` — with the kinds it could search, and names each kind whose
search FAILED in ``failed_domains`` (canonical values, sorted). A kind refused by rule
(the owner gate, no service) is neither searched nor named. When every kind it searched
failed, the search answers the failure, whatever was refused beside them; when no kind
was searched at all, it answers no rows, as before. A search that failed, or names a
failed kind, publishes no ``search.executed``.

The search page names the failed kinds in a polite warning above what it found, and
says "Nothing found in the kinds that could be searched." when the rest found nothing.

The integration half, over a real graph and a real server refusal, is
``tests/integration/test_multi_kind_search_names_failed_kinds.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import to_xml

from core.models.enums import SearchVisibility
from core.models.enums.activity_enums import Priority
from core.models.enums.entity_enums import EntityType
from core.models.search_request import SearchRequest, SearchResponse
from core.orchestrator.search_router import KindTally, SearchRouter, is_search_failure
from core.ports.query_types import SearchCard, SearchHit
from core.utils.result_simplified import ErrorCategory, ErrorContext, Errors, Result
from tests.helpers.search_rows import search_card, search_hit
from ui.search.components import render_search_results

TIMED_OUT = "the transaction has been terminated (timeout)"
NOTHING_FOUND_IN_SEARCHED_KINDS = "Nothing found in the kinds that could be searched."


def _domain(
    rows: list[SearchHit],
    visibility: SearchVisibility = SearchVisibility.OWNER_ONLY,
    *,
    fails: bool = False,
    error: ErrorContext | None = None,
) -> MagicMock:
    """A domain service double with both searches: graph-aware and text.

    Protocol ``isinstance`` reads members with ``getattr_static``, so each member is a
    real attribute here, not one a MagicMock creates on first access.
    """
    service = MagicMock()
    if fails:
        error = error or Errors.database(operation="faceted_search_raw", message=TIMED_OUT)
        service.graph_aware_faceted_search = AsyncMock(return_value=Result.fail(error))
        service.search = AsyncMock(return_value=Result.fail(error))
    else:
        service.graph_aware_faceted_search = AsyncMock(return_value=Result.ok(rows))
        service.search = AsyncMock(return_value=Result.ok([row.entity for row in rows]))
    service.search_visibility = visibility
    return service


def _goal() -> MagicMock:
    return _domain([search_hit("goal", "goal.a", "G")])


def _ku(*, fails: bool = False) -> MagicMock:
    return _domain([search_hit("ku", "ku.a", "K")], SearchVisibility.PUBLIC, fails=fails)


def _router(**services: MagicMock) -> tuple[SearchRouter, AsyncMock]:
    """The router over ``services``, and the stand-in its events are published to."""
    router = SearchRouter(**services, event_bus=None)
    publish = AsyncMock()
    router._publish_search_event = publish  # type: ignore[method-assign]
    return router, publish


TEXT_SWEEP = SearchRequest(query_text="zzq", entity_types=[EntityType.TASK, EntityType.GOAL])
FACETED_SWEEP = SearchRequest(
    query_text="zzq", entity_types=[EntityType.TASK, EntityType.GOAL], priority=Priority.HIGH
)
SWEEPS = [pytest.param(TEXT_SWEEP, id="text-sweep"), pytest.param(FACETED_SWEEP, id="faceted")]


class TestTheTally:
    def test_a_refusal_is_not_a_failure(self) -> None:
        assert not is_search_failure(Errors.validation("needs a user", field="user_uid"))
        assert not is_search_failure(Errors.not_found(resource="Search service", identifier="x"))
        assert is_search_failure(Errors.database(operation="search", message=TIMED_OUT))
        assert is_search_failure(Errors.system(message="boom", operation="search"))

    def test_the_failed_kinds_are_named_in_value_order(self) -> None:
        tally = KindTally()
        tally.errored(EntityType.TASK, Errors.database(operation="s", message=TIMED_OUT))
        tally.answered()
        tally.errored(EntityType.GOAL, Errors.database(operation="s", message=TIMED_OUT))

        assert tally.failed == (EntityType.GOAL, EntityType.TASK)
        assert tally.searched == 3
        assert not tally.every_kind_failed

    def test_refused_kinds_beside_failed_ones_still_make_every_kind_failed(self) -> None:
        tally = KindTally()
        tally.errored(EntityType.TASK, Errors.validation("needs a user", field="user_uid"))
        tally.errored(EntityType.KU, Errors.database(operation="s", message=TIMED_OUT))

        assert tally.failed == (EntityType.KU,)
        assert tally.searched == 1
        assert tally.every_kind_failed

    def test_no_kind_searched_is_not_every_kind_failed(self) -> None:
        tally = KindTally()
        tally.errored(EntityType.TASK, Errors.validation("needs a user", field="user_uid"))

        assert tally.failed == ()
        assert tally.searched == 0
        assert not tally.every_kind_failed


class TestTheSweep:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("request_", SWEEPS)
    async def test_a_failed_kind_is_named_and_the_others_answer(
        self, request_: SearchRequest
    ) -> None:
        router, publish = _router(tasks=_domain([], fails=True), goals=_goal())

        result = await router.faceted_search(request_, "user_a")

        assert result.is_ok, result.expect_error()
        assert result.value.failed_domains == ["task"]
        assert [row.uid for row in result.value.results] == ["goal.a"]
        publish.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("request_", SWEEPS)
    async def test_nothing_failed_names_nothing_and_publishes(
        self, request_: SearchRequest
    ) -> None:
        """The control: the same sweep with every kind sound."""
        router, publish = _router(tasks=_domain([search_hit("task", "task.a", "T")]), goals=_goal())

        result = await router.faceted_search(request_, "user_a")

        assert result.is_ok, result.expect_error()
        assert result.value.failed_domains == []
        assert {row.uid for row in result.value.results} == {"task.a", "goal.a"}
        publish.assert_awaited_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("request_", SWEEPS)
    async def test_every_kind_failed_answers_the_failure(self, request_: SearchRequest) -> None:
        router, publish = _router(tasks=_domain([], fails=True), goals=_domain([], fails=True))

        result = await router.faceted_search(request_, "user_a")

        assert result.is_error, f"every kind failed and the sweep answered {result.value!r}"
        assert result.expect_error().category is ErrorCategory.DATABASE
        publish.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("request_", SWEEPS)
    async def test_signed_out_refused_kinds_and_every_searched_kind_failed(
        self, request_: SearchRequest
    ) -> None:
        """Signed out, the owner-only kind is refused and the one PUBLIC kind fails:
        every kind searched failed, so the search answers the failure."""
        request_ = request_.model_copy(update={"entity_types": [EntityType.TASK, EntityType.KU]})
        tasks = _domain([search_hit("task", "task.a", "T")])
        router, publish = _router(tasks=tasks, ku=_ku(fails=True))

        result = await router.faceted_search(request_, None)

        assert result.is_error, f"the only searched kind failed and it answered {result.value!r}"
        tasks.graph_aware_faceted_search.assert_not_awaited()
        publish.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("request_", SWEEPS)
    async def test_signed_out_and_every_kind_refused_answers_no_rows(
        self, request_: SearchRequest
    ) -> None:
        """No kind searched at all: no rows, nothing named, as before this rule."""
        router, publish = _router(tasks=_domain([], fails=True), goals=_domain([], fails=True))

        result = await router.faceted_search(request_, None)

        assert result.is_ok, result.expect_error()
        assert result.value.results == []
        assert result.value.failed_domains == []
        publish.assert_awaited_once()


class TestTheFailureEveryKindAnswers:
    THREE = SearchRequest(
        query_text="zzq", entity_types=[EntityType.TASK, EntityType.GOAL, EntityType.HABIT]
    )

    @staticmethod
    def _three(error: ErrorContext | None = None) -> dict[str, MagicMock]:
        return {name: _domain([], fails=True, error=error) for name in ("tasks", "goals", "habits")}

    @pytest.mark.asyncio
    async def test_the_text_sweep_names_every_failed_kind_in_one_database_error(self) -> None:
        router, _publish = _router(**self._three())

        result = await router.faceted_search(self.THREE, "user_a")

        assert result.is_error
        assert result.expect_error().category is ErrorCategory.DATABASE
        assert result.expect_error().message == "search failed for goal, habit, task"

    @pytest.mark.asyncio
    async def test_the_text_sweep_answers_database_whatever_the_kinds_own_category(self) -> None:
        router, _publish = _router(**self._three(Errors.system(message="boom")))

        result = await router.faceted_search(self.THREE, "user_a")

        assert result.expect_error().category is ErrorCategory.DATABASE

    @pytest.mark.asyncio
    async def test_the_faceted_sweep_answers_the_first_failed_kinds_own_error(self) -> None:
        router, _publish = _router(**self._three(Errors.system(message="boom")))

        result = await router.faceted_search(
            self.THREE.model_copy(update={"priority": Priority.HIGH}), "user_a"
        )

        assert result.expect_error().category is ErrorCategory.SYSTEM
        assert result.expect_error().message == "boom"


class TestIntelligentSearch:
    @pytest.mark.asyncio
    async def test_a_failed_kind_is_named(self) -> None:
        router, publish = _router(tasks=_domain([], fails=True), goals=_goal(), ku=_ku(fails=True))

        result = await router.intelligent_search("zzq", user_uid="user_a")

        assert result.is_ok, result.expect_error()
        assert result.value.failed_domains == (EntityType.KU, EntityType.TASK)
        assert EntityType.TASK not in result.value.results_by_domain
        assert [item.uid for item in result.value.results_by_domain[EntityType.GOAL]] == ["goal.a"]
        publish.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_nothing_failed_names_nothing_and_publishes(self) -> None:
        router, publish = _router(tasks=_domain([search_hit("task", "task.a", "T")]), goals=_goal())

        result = await router.intelligent_search("zzq", user_uid="user_a")

        assert result.is_ok, result.expect_error()
        assert result.value.failed_domains == ()
        publish.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_every_kind_failed_answers_the_failure(self) -> None:
        router, publish = _router(tasks=_domain([], fails=True), goals=_domain([], fails=True))

        result = await router.intelligent_search("zzq", user_uid="user_a")

        assert result.is_error, f"every kind failed and it answered {result.value!r}"
        publish.assert_not_awaited()


class TestAdvancedSearch:
    @pytest.mark.asyncio
    async def test_a_failed_kind_is_named(self) -> None:
        router, publish = _router(tasks=_domain([], fails=True), goals=_goal())

        result = await router.advanced_search(
            SearchRequest(
                query_text="zzq", entity_types=[EntityType.TASK, EntityType.GOAL], user_uid="user_a"
            )
        )

        assert result.is_ok, result.expect_error()
        assert result.value.failed_domains == (EntityType.TASK,)
        assert list(result.value.results_by_domain) == [EntityType.GOAL]
        publish.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_every_kind_failed_answers_the_failure(self) -> None:
        router, publish = _router(tasks=_domain([], fails=True), goals=_domain([], fails=True))

        result = await router.advanced_search(
            SearchRequest(
                query_text="zzq", entity_types=[EntityType.TASK, EntityType.GOAL], user_uid="user_a"
            )
        )

        assert result.is_error, f"every kind failed and it answered {result.value!r}"
        publish.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_nothing_failed_names_nothing_and_publishes(self) -> None:
        router, publish = _router(tasks=_domain([search_hit("task", "task.a", "T")]), goals=_goal())

        result = await router.advanced_search(
            SearchRequest(
                query_text="zzq", entity_types=[EntityType.TASK, EntityType.GOAL], user_uid="user_a"
            )
        )

        assert result.is_ok, result.expect_error()
        assert result.value.failed_domains == ()
        publish.assert_awaited_once()


def _response(rows: list[SearchHit | SearchCard], failed: list[str]) -> SearchResponse:
    return SearchResponse(
        results=rows,
        total=len(rows),
        limit=20,
        offset=0,
        query_text="zzq",
        search_time_ms=1.0,
        failed_domains=failed,
    )


class TestTheSearchPageSays:
    def test_a_failed_kind_is_named_politely_above_the_results(self) -> None:
        xml = to_xml(
            render_search_results(_response([search_card("goal", "goal.a", "G")], ["task"]))
        )

        notice = xml[xml.index('id="search-unsearched"') :]
        assert "Tasks could not be searched just now." in notice
        assert 'role="status"' in notice[: notice.index("Tasks could not")]
        assert 'role="alert"' not in xml
        assert xml.index('id="search-unsearched"') < xml.index("1 result")

    def test_two_failed_kinds_are_named_as_the_page_names_them(self) -> None:
        xml = to_xml(render_search_results(_response([], ["ku", "task"])))

        assert "Kus and Tasks could not be searched just now." in xml

    def test_nothing_found_beside_a_failed_kind_says_so(self) -> None:
        xml = to_xml(render_search_results(_response([], ["task"])))

        assert "No results found for &#x27;zzq&#x27;" in xml or "No results found for 'zzq'" in xml
        assert NOTHING_FOUND_IN_SEARCHED_KINDS in xml
        assert "Try adjusting your filters or search terms" not in xml

    def test_nothing_failed_shows_no_notice_and_the_usual_advice(self) -> None:
        """The control: the same empty and full answers with every kind searched."""
        empty = to_xml(render_search_results(_response([], [])))
        full = to_xml(render_search_results(_response([search_card("goal", "goal.a", "G")], [])))

        assert "Try adjusting your filters or search terms" in empty
        assert NOTHING_FOUND_IN_SEARCHED_KINDS not in empty
        for xml in (empty, full):
            assert 'id="search-unsearched"' not in xml
            assert "could not be searched" not in xml
