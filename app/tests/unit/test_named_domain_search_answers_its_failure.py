"""A search that names one domain answers that domain or its failure.

``SearchRouter.faceted_search`` resolves a request that names one domain —
``request.domain``, or one searchable ``entity_types`` entry — and answers only that
domain: its rows, or the error its search answered. No other strategy and no other
domain runs in its place. A signed-out request naming a domain that is not PUBLIC is
answered with no rows, the domain never asked. A request naming several domains or
none, or a ``domain`` value neither search carries, sweeps as before.

``intelligent_search`` names each of its target domains in turn: a domain whose search
failed is absent from ``results_by_domain`` and named in ``failed_domains``, and every
row it files sits under its own kind. (A search over several kinds and its failed kinds:
``tests/unit/test_multi_kind_search_names_failed_kinds.py``.)

The doubles below answer every call they get, so a call that should not happen shows
up as an await or as a row; the integration half, over a real graph and a real server
error, is ``tests/integration/test_failed_domain_search.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.models.enums import SearchVisibility
from core.models.enums.activity_enums import Priority
from core.models.enums.entity_enums import Domain, EntityType
from core.models.search_request import SearchRequest
from core.orchestrator.search_router import SearchRouter
from core.utils.result_simplified import ErrorCategory, Errors, Result

TIMED_OUT = "the transaction has been terminated (timeout)"


def _domain(
    rows: list[dict[str, object]],
    visibility: SearchVisibility = SearchVisibility.OWNER_ONLY,
    *,
    fails: bool = False,
) -> MagicMock:
    """A domain service double with both searches: graph-aware and text.

    Protocol ``isinstance`` reads members with ``getattr_static``, so each member is a
    real attribute here, not one a MagicMock creates on first access.
    """
    service = MagicMock()
    if fails:
        error = Errors.database(operation="faceted_search_raw", message=TIMED_OUT)
        service.graph_aware_faceted_search = AsyncMock(return_value=Result.fail(error))
        service.search = AsyncMock(return_value=Result.fail(error))
    else:
        service.graph_aware_faceted_search = AsyncMock(return_value=Result.ok(rows))
        service.search = AsyncMock(return_value=Result.ok([SimpleNamespace(**row) for row in rows]))
    service.search_visibility = visibility
    return service


def _others() -> dict[str, MagicMock]:
    """Every domain but tasks, each answering any caller with a row."""
    return {
        "goals": _domain([{"uid": "goal.a", "title": "G", "_domain": "goal"}]),
        "habits": _domain([{"uid": "habit.a", "title": "H", "_domain": "habit"}]),
        "ku": _domain(
            [{"uid": "ku.a", "title": "K", "_domain": "ku", "entity_type": EntityType.KU}],
            SearchVisibility.PUBLIC,
        ),
        "exercises": _domain(
            [{"uid": "ex.a", "title": "E", "_domain": "exercise"}], SearchVisibility.PUBLIC
        ),
    }


def _assert_not_asked(services: dict[str, MagicMock]) -> None:
    asked = {
        name
        for name, service in services.items()
        if service.graph_aware_faceted_search.await_count or service.search.await_count
    }
    assert not asked, f"a search that named one domain asked {sorted(asked)} as well"


NAMED_TASKS = [
    pytest.param(SearchRequest(query_text="zzq", domain=Domain.TASKS), id="domain-query"),
    pytest.param(
        SearchRequest(query_text="zzq", domain=Domain.TASKS, priority=Priority.HIGH),
        id="domain-query-priority",
    ),
    pytest.param(SearchRequest(domain=Domain.TASKS, priority=Priority.HIGH), id="domain-priority"),
    pytest.param(SearchRequest(domain=Domain.TASKS), id="domain-alone"),
    pytest.param(
        SearchRequest(query_text="zzq", entity_types=[EntityType.TASK]), id="one-type-query"
    ),
    pytest.param(
        SearchRequest(query_text="zzq", entity_types=[EntityType.TASK], priority=Priority.HIGH),
        id="one-type-query-priority",
    ),
]


class TestANamedDomainAnswersItsFailure:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("request_", NAMED_TASKS)
    async def test_a_failed_graph_aware_search_answers_its_error(
        self, request_: SearchRequest
    ) -> None:
        tasks = _domain([], fails=True)
        others = _others()
        router = SearchRouter(tasks=tasks, **others, event_bus=None)

        result = await router.faceted_search(request_, "user_a", log_event=False)

        assert result.is_error, f"a failed tasks search answered {result.value!r}"
        assert result.expect_error().category is ErrorCategory.DATABASE
        assert TIMED_OUT in result.expect_error().message
        tasks.graph_aware_faceted_search.assert_awaited_once()
        tasks.search.assert_not_awaited()  # no text-search retry of the same domain
        _assert_not_asked(others)

    @pytest.mark.asyncio
    async def test_a_failed_knowledge_search_answers_its_error(self) -> None:
        """``domain=knowledge`` is searched as Ku by its text search; a failure there is
        answered, not swept."""
        ku = _domain([], SearchVisibility.PUBLIC, fails=True)
        others = {name: service for name, service in _others().items() if name != "ku"}
        router = SearchRouter(ku=ku, **others, event_bus=None)

        result = await router.faceted_search(
            SearchRequest(query_text="zzq", domain=Domain.KNOWLEDGE), "user_a", log_event=False
        )

        assert result.is_error, f"a failed knowledge search answered {result.value!r}"
        assert TIMED_OUT in result.expect_error().message
        ku.search.assert_awaited_once()
        ku.graph_aware_faceted_search.assert_not_awaited()
        _assert_not_asked(others)

    @pytest.mark.asyncio
    async def test_a_named_domain_the_router_cannot_search_answers_not_found(self) -> None:
        others = _others()
        router = SearchRouter(**others, event_bus=None)  # no tasks service

        result = await router.faceted_search(
            SearchRequest(query_text="zzq", domain=Domain.TASKS), "user_a", log_event=False
        )

        assert result.is_error, f"an unsearchable tasks domain answered {result.value!r}"
        assert result.expect_error().category is ErrorCategory.NOT_FOUND
        _assert_not_asked(others)

    @pytest.mark.asyncio
    async def test_a_sound_named_search_answers_its_rows(self) -> None:
        """Positive control: nothing fails, the named domain's rows come back alone."""
        goals = _domain([{"uid": "goal.a", "title": "G", "_domain": "goal"}])
        others = {name: service for name, service in _others().items() if name != "goals"}
        router = SearchRouter(goals=goals, **others, event_bus=None)

        result = await router.faceted_search(
            SearchRequest(query_text="zzq", domain=Domain.GOALS, priority=Priority.HIGH),
            "user_a",
            log_event=False,
        )

        assert result.is_ok, result.expect_error()
        assert [row["uid"] for row in result.value.results] == ["goal.a"]
        assert result.value.domain == "goals"
        _assert_not_asked(others)


class TestASignedOutRequestNamingAnOwnerOnlyDomain:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "request_",
        [
            pytest.param(SearchRequest(query_text="zzq", domain=Domain.TASKS), id="domain-query"),
            pytest.param(SearchRequest(domain=Domain.TASKS), id="domain-alone"),
            pytest.param(
                SearchRequest(query_text="zzq", entity_types=[EntityType.TASK]), id="one-type"
            ),
        ],
    )
    async def test_answers_nothing_and_asks_no_domain(self, request_: SearchRequest) -> None:
        tasks = _domain([{"uid": "task.someone", "title": "T", "_domain": "task"}])
        others = _others()
        router = SearchRouter(tasks=tasks, **others, event_bus=None)

        result = await router.faceted_search(request_, None, log_event=False)

        assert result.is_ok, result.expect_error()
        assert result.value.results == []
        tasks.graph_aware_faceted_search.assert_not_awaited()
        tasks.search.assert_not_awaited()
        _assert_not_asked(others)


class TestTheSweepIsUnchanged:
    @pytest.mark.asyncio
    async def test_a_domain_neither_search_carries_still_sweeps(self) -> None:
        """A ``domain`` value outside both searches (``health``) sweeps, failure or not."""
        others = _others()
        router = SearchRouter(**others, event_bus=None)

        result = await router.faceted_search(
            SearchRequest(query_text="zzq", domain=Domain.HEALTH, priority=Priority.HIGH),
            "user_a",
            log_event=False,
        )

        assert result.is_ok, result.expect_error()
        assert result.value.domain is None
        assert {row["uid"] for row in result.value.results} >= {"goal.a", "habit.a"}

    @pytest.mark.asyncio
    async def test_several_types_skip_a_failed_domain(self) -> None:
        """A multi-domain search does not answer for a failed domain: the others answer,
        and the failed one is named in ``failed_domains``."""
        tasks = _domain([], fails=True)
        goals = _domain([{"uid": "goal.a", "title": "G", "_domain": "goal"}])
        router = SearchRouter(tasks=tasks, goals=goals, event_bus=None)

        result = await router.faceted_search(
            SearchRequest(
                query_text="zzq",
                entity_types=[EntityType.TASK, EntityType.GOAL],
                priority=Priority.HIGH,
            ),
            "user_a",
            log_event=False,
        )

        assert result.is_ok, result.expect_error()
        assert [row["uid"] for row in result.value.results] == ["goal.a"]
        assert result.value.failed_domains == ["task"]


class TestAFailedNamedSearchIsNotLogged:
    @pytest.mark.asyncio
    async def test_no_search_event_for_a_failure_and_one_for_an_answer(self) -> None:
        """A failed search is not a zero-result search: it publishes no ``search.executed``,
        so the search-gap report never reads an outage as a content gap."""
        tasks = _domain([], fails=True)
        goals = _domain([{"uid": "goal.a", "title": "G", "_domain": "goal"}])
        router = SearchRouter(tasks=tasks, goals=goals, event_bus=None)
        router._publish_search_event = AsyncMock()  # type: ignore[method-assign]

        failed = await router.faceted_search(
            SearchRequest(query_text="zzq", entity_types=[EntityType.TASK]), "user_a"
        )
        assert failed.is_error
        router._publish_search_event.assert_not_awaited()

        answered = await router.faceted_search(
            SearchRequest(query_text="zzq", entity_types=[EntityType.GOAL]), "user_a"
        )
        assert answered.is_ok, answered.expect_error()
        router._publish_search_event.assert_awaited_once()


def _kind_of(entity: object) -> str | None:
    """The kind a filed row says it is: a faceted row's ``_domain`` stamp, a text-search
    model's ``entity_type``."""
    if isinstance(entity, dict):
        return str(entity.get("_domain"))
    entity_type = getattr(entity, "entity_type", None)
    return entity_type.value if isinstance(entity_type, EntityType) else None


class TestIntelligentSearchFilesEachRowUnderItsOwnKind:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("query", ["zzq", "urgent zzq", "active zzq"])
    async def test_a_failed_kind_is_absent_and_no_row_is_misfiled(self, query: str) -> None:
        tasks = _domain([], fails=True)
        others = _others()
        router = SearchRouter(tasks=tasks, **others, event_bus=None)

        result = await router.intelligent_search(query, user_uid="user_a")

        assert result.is_ok, result.expect_error()
        filed = result.value.results_by_domain
        assert EntityType.TASK not in filed, (
            f"the failed tasks search filed {[i.uid for i in filed[EntityType.TASK]]}"
        )
        assert result.value.failed_domains == (EntityType.TASK,)
        misfiled = [
            (key.value, item.uid, _kind_of(item.entity))
            for key, items in filed.items()
            for item in items
            if _kind_of(item.entity) != key.value
        ]
        assert not misfiled, f"rows filed under another kind: {misfiled}"
        # Positive control: the sound kinds still answer, under their own keys.
        assert [item.uid for item in filed[EntityType.GOAL]] == ["goal.a"]
