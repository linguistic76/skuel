"""``POST /api/search/unified`` reads ``entity_types`` word by word, or refuses the list.

The reader (``_read_entity_types``): a blank list is no filter; each word is read by
``EntityType.from_string`` or ``NonEntityDomain.from_string``; a word neither reads is a
validation error naming it. The door hands a refused list back as the 400 and never
calls the router. The route itself, over real HTTP, is
``tests/integration/routes/test_unified_search_entity_types.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from adapters.inbound.search_routes import _read_entity_types, create_search_api_routes
from core.models.enums.entity_enums import _ENTITY_TYPE_ALIASES, EntityType, NonEntityDomain
from core.utils.result_simplified import Result
from tests.fixtures.csrf import attach_csrf
from tests.helpers.route_collector import Handler, route_collector


class TestReadEntityTypes:
    @pytest.mark.parametrize("blank", ["", "   ", ",", " , "])
    def test_a_blank_list_is_no_filter(self, blank: str) -> None:
        read = _read_entity_types(blank)
        assert read.is_ok
        assert read.value == []

    @pytest.mark.parametrize("word", sorted(_ENTITY_TYPE_ALIASES))
    def test_every_entity_type_spelling_reads_as_its_member(self, word: str) -> None:
        assert _read_entity_types(word).value == [_ENTITY_TYPE_ALIASES[word]]

    @pytest.mark.parametrize("domain", list(NonEntityDomain))
    def test_every_non_entity_domain_reads_as_its_member(self, domain: NonEntityDomain) -> None:
        assert _read_entity_types(domain.value).value == [domain]

    def test_a_list_reads_in_order(self) -> None:
        read = _read_entity_types("ku, Task ,ps,finance")
        assert read.value == [
            EntityType.KU,
            EntityType.TASK,
            EntityType.PATH_STEP,
            NonEntityDomain.FINANCE,
        ]

    @pytest.mark.parametrize(
        ("words", "outside"),
        [
            ("tasks", "tasks"),
            ("task,tasks", "tasks"),
            ("tasks, goalz ,ku", "tasks, goalz"),
        ],
    )
    def test_a_word_naming_no_type_refuses_the_list(self, words: str, outside: str) -> None:
        error = _read_entity_types(words).expect_error()
        assert error.message == f"entity_types names no entity type: {outside}"
        assert error.details == {"field": "entity_types", "value": outside}


def _door() -> tuple[Handler, MagicMock]:
    rt, registry = route_collector()
    search_router = MagicMock()
    search_router.advanced_search = AsyncMock(
        return_value=Result.ok(
            SimpleNamespace(
                query="Alpha",
                total_count=0,
                results_by_domain={},
                top_results=[],
                failed_domains=(),
            )
        )
    )
    create_search_api_routes(rt=rt, search_router=search_router)
    return registry["/api/search/unified", "POST"], search_router


def _request() -> SimpleNamespace:
    return attach_csrf(
        SimpleNamespace(
            method="POST",
            session={"user_uid": "user_caller"},
            url=SimpleNamespace(path="/api/search/unified"),
            headers={},
        )
    )


class TestTheDoor:
    @pytest.mark.asyncio
    async def test_a_refused_list_is_a_400_and_no_search(self) -> None:
        handler, search_router = _door()

        response = await handler(_request(), query="Alpha", entity_types="task,tasks")

        assert response.status_code == 400, response.body
        assert b"entity_types names no entity type: tasks" in response.body
        search_router.advanced_search.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_the_control_a_known_list_reaches_the_router(self) -> None:
        handler, search_router = _door()

        response = await handler(_request(), query="Alpha", entity_types="task,ps")

        assert response.status_code == 200, response.body
        sent = search_router.advanced_search.await_args.args[0]
        assert sent.entity_types == [EntityType.TASK.value, EntityType.PATH_STEP.value]
