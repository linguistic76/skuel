"""Only ``_wire_ai_services`` puts an AI service in a facade's ``.ai``.

The six Activity facades and the PathStep and LearningPath facades each carry an ``.ai``
slot for their domain's ``*AIService``. No constructor takes one: the composition root
builds the facades, then ``_wire_ai_services`` builds the eight AI services and sets each
on its facade, only when the LLM, the embeddings service and the vector search all exist.
So a facade holds ``None`` from its construction until that wiring runs, and still
``None`` after it when any of the three is missing.
"""

from __future__ import annotations

import inspect
from annotationlib import Format
from collections.abc import Callable
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

from core.services.activity_services import ActivityServices
from core.services.choices.choices_ai_service import ChoicesAIService
from core.services.choices_service import ChoicesService
from core.services.events.events_ai_service import EventsAIService
from core.services.events_service import EventsService
from core.services.goals.goals_ai_service import GoalsAIService
from core.services.goals_service import GoalsService
from core.services.habits.habits_ai_service import HabitsAIService
from core.services.habits_service import HabitsService
from core.services.learning_services import LearningServices
from core.services.lp.lp_ai_service import LpAIService
from core.services.lp_service import LpService
from core.services.principles.principles_ai_service import PrinciplesAIService
from core.services.principles_service import PrinciplesService
from core.services.ps.ps_ai_service import PsAIService
from core.services.ps_service import PsService
from core.services.tasks.tasks_ai_service import TasksAIService
from core.services.tasks_service import TasksService
from services_bootstrap._ai_wiring import _wire_ai_services
from tests.helpers.knowledge_intelligence_stand_in import UnconsultedKnowledgeIntelligence

if TYPE_CHECKING:
    from core.services.embeddings_service import EmbeddingsService
    from core.services.llm_service import LLMService

# Each facade, the key its set holds it under, and the AI service its ``.ai`` takes.
ACTIVITY = (
    (TasksService, "tasks", TasksAIService),
    (GoalsService, "goals", GoalsAIService),
    (HabitsService, "habits", HabitsAIService),
    (EventsService, "events", EventsAIService),
    (ChoicesService, "choices", ChoicesAIService),
    (PrinciplesService, "principles", PrinciplesAIService),
)
CURRICULUM = (
    (PsService, "ps", PsAIService),
    (LpService, "learning_paths", LpAIService),
)
FACADES = tuple(facade for facade, _, _ in ACTIVITY + CURRICULUM)
Facade = (
    TasksService
    | GoalsService
    | HabitsService
    | EventsService
    | ChoicesService
    | PrinciplesService
    | PsService
    | LpService
)

# The three the wiring needs before it builds any AI service.
WIRING_INPUTS = ("llm_service", "embeddings_service", "vector_search_service")


def _facade_name(facade: type) -> str:
    return facade.__name__


def ai_parameters(init: Callable[..., object]) -> list[str]:
    """The constructor parameters that could hand a facade its AI service.

    A parameter counts when its name says so or its annotation names an ``*AIService``;
    annotations are read as strings, so a ``TYPE_CHECKING``-only import does not raise.
    """
    signature = inspect.signature(init, annotation_format=Format.STRING)
    return [
        name
        for name, parameter in signature.parameters.items()
        if name == "ai_service" or "AIService" in str(parameter.annotation)
    ]


def _build(facade: type) -> Facade:
    """The facade on mocks, with every dependency its constructor refuses to go without."""
    if facade is PsService:
        return PsService(
            backend=MagicMock(), graph_intel=MagicMock(), ps_intelligence_backend=MagicMock()
        )
    if facade is LpService:
        return LpService(backend=MagicMock(), ps_service=MagicMock(), graph_intel=MagicMock())
    signature = inspect.signature(facade.__init__, annotation_format=Format.FORWARDREF)
    arguments: dict[str, object] = {
        name: MagicMock()
        for name, parameter in signature.parameters.items()
        if name != "self" and parameter.default is parameter.empty
    }
    arguments["activity_knowledge_intelligence"] = UnconsultedKnowledgeIntelligence()
    built: Facade = facade(**arguments)
    return built


def _wired(*, missing: str | None = None) -> dict[str, Facade]:
    """The eight facades, built and then handed to ``_wire_ai_services``.

    ``missing`` names one of the wiring's three inputs to pass as ``None``.
    """
    facades = {key: _build(facade) for facade, key, _ in ACTIVITY + CURRICULUM}
    inputs: dict[str, MagicMock | None] = {name: MagicMock() for name in WIRING_INPUTS}
    if missing is not None:
        inputs[missing] = None
    activity = cast("ActivityServices", {key: facades[key] for _, key, _ in ACTIVITY})
    learning = cast(
        "LearningServices",
        {key: facades[key] for _, key, _ in CURRICULUM}
        | {"vector_search_service": inputs["vector_search_service"]},
    )
    _wire_ai_services(
        llm_service=cast("LLMService | None", inputs["llm_service"]),
        embeddings_service=cast("EmbeddingsService | None", inputs["embeddings_service"]),
        activity_services=activity,
        learning_services=learning,
    )
    return facades


@pytest.mark.parametrize("facade", FACADES, ids=_facade_name)
def test_no_facade_constructor_takes_an_ai_service(facade: type) -> None:
    assert ai_parameters(facade.__init__) == []


def test_control_a_parameter_named_or_typed_for_an_ai_service_is_named() -> None:
    """The control: the sweep names a parameter by its name and one by its annotation."""

    class _Facade:
        def __init__(
            self,
            backend: object,
            ai_service: object = None,
            helper: TasksAIService | None = None,
        ) -> None: ...

    assert ai_parameters(_Facade.__init__) == ["ai_service", "helper"]


@pytest.mark.parametrize("facade", FACADES, ids=_facade_name)
def test_a_built_facade_holds_no_ai_service(facade: type) -> None:
    assert _build(facade).ai is None


def test_the_wiring_sets_each_facade_its_domain_ai_service() -> None:
    facades = _wired()

    for _, key, ai_class in ACTIVITY + CURRICULUM:
        ai = facades[key].ai
        assert type(ai) is ai_class, key
        assert ai is not None
        assert ai.backend is facades[key].core.backend, key


@pytest.mark.parametrize("missing", WIRING_INPUTS)
def test_the_wiring_without_one_of_its_three_leaves_every_ai_none(missing: str) -> None:
    facades = _wired(missing=missing)

    assert {key: facade.ai for key, facade in facades.items() if facade.ai is not None} == {}
