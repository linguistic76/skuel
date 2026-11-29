"""Every Activity facade requires the shared knowledge intelligence, and its four
knowledge methods reach the one it was given.

A facade's ``knowledge_intelligence`` is the ``KnowledgeIntelligenceOperations`` that
``KnowledgeIntelligenceDelegationMixin``'s four methods delegate to. The constructor
requires it, so a build that omits it is refused at construction instead of failing
when a knowledge method is called.
"""

from __future__ import annotations

import inspect
from annotationlib import Format
from unittest.mock import MagicMock

import pytest

from core.models.type_hints import EntityUID
from core.services.choices_service import ChoicesService
from core.services.events_service import EventsService
from core.services.goals_service import GoalsService
from core.services.habits_service import HabitsService
from core.services.mixins.knowledge_intelligence_mixin import KnowledgeIntelligenceDelegationMixin
from core.services.principles_service import PrinciplesService
from core.services.tasks_service import TasksService
from tests.helpers.knowledge_intelligence_stand_in import (
    KnowledgeIntelligenceConsultedError,
    UnconsultedKnowledgeIntelligence,
)
from tests.helpers.seed_uids import seed_user_uid

FACADES = (
    TasksService,
    GoalsService,
    HabitsService,
    EventsService,
    ChoicesService,
    PrinciplesService,
)
KNOWLEDGE_PARAMETER = "activity_knowledge_intelligence"

USER = seed_user_uid("knowledge-signal")
ENTITY = EntityUID("task_knowledge_signal")

# Each knowledge method, called with arguments none of its defaults would supply.
DELEGATIONS = (
    ("get_knowledge_suggestions", (USER, ENTITY)),
    ("generate_knowledge_from_entities", (USER, 7)),
    ("get_knowledge_prerequisites", (ENTITY,)),
    ("get_learning_opportunities", (USER,)),
)


def _facade_name(facade: type) -> str:
    return facade.__name__


def _every_other_required_argument(facade: type) -> dict[str, MagicMock]:
    """A mock for each argument the constructor requires, the knowledge intelligence aside."""
    signature = inspect.signature(facade.__init__, annotation_format=Format.FORWARDREF)
    return {
        name: MagicMock()
        for name, parameter in signature.parameters.items()
        if name not in {"self", KNOWLEDGE_PARAMETER} and parameter.default is parameter.empty
    }


def _build(
    facade: type, knowledge: UnconsultedKnowledgeIntelligence
) -> KnowledgeIntelligenceDelegationMixin:
    return facade(**_every_other_required_argument(facade), **{KNOWLEDGE_PARAMETER: knowledge})


@pytest.mark.parametrize("facade", FACADES, ids=_facade_name)
def test_a_facade_built_without_a_knowledge_intelligence_is_refused(facade: type) -> None:
    with pytest.raises(TypeError, match=KNOWLEDGE_PARAMETER):
        facade(**_every_other_required_argument(facade))


@pytest.mark.parametrize("facade", FACADES, ids=_facade_name)
def test_control_a_facade_built_with_one_holds_it(facade: type) -> None:
    knowledge = UnconsultedKnowledgeIntelligence()

    assert _build(facade, knowledge).knowledge_intelligence is knowledge


@pytest.mark.parametrize("facade", FACADES, ids=_facade_name)
@pytest.mark.parametrize(("method", "arguments"), DELEGATIONS, ids=[d[0] for d in DELEGATIONS])
async def test_each_knowledge_method_reaches_the_injected_one(
    facade: type, method: str, arguments: tuple[object, ...]
) -> None:
    knowledge = UnconsultedKnowledgeIntelligence()
    built = _build(facade, knowledge)

    with pytest.raises(KnowledgeIntelligenceConsultedError):
        await getattr(built, method)(*arguments)

    assert knowledge.calls == [(method, arguments)]
