"""A knowledge intelligence for a facade test that does not consult one.

Every Activity facade requires a ``KnowledgeIntelligenceOperations``, the shared signal its
four knowledge methods delegate to. A test that builds a facade for anything else passes
``UnconsultedKnowledgeIntelligence()``. Each of its methods records the call in ``calls``
and raises ``KnowledgeIntelligenceConsultedError``, so a test that reaches knowledge
intelligence through a facade fails at the call instead of reading an answer nobody wrote.
The integration ``services`` fixture passes the real ``ActivityKnowledgeIntelligenceService``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models.type_hints import EntityUID, UserUID
    from core.ports.intelligence_protocols import KnowledgeIntelligenceOperations
    from core.ports.query_types import (
        KnowledgeGenerationResult,
        KnowledgePrerequisitesResult,
        KnowledgeSuggestionsResult,
        LearningOpportunitiesResult,
    )
    from core.utils.result_simplified import Result


class KnowledgeIntelligenceConsultedError(AssertionError):
    """A facade test consulted the knowledge intelligence it passed as unconsulted."""


class UnconsultedKnowledgeIntelligence:
    """``KnowledgeIntelligenceOperations`` whose every method records its call and raises."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def _reached(self, method: str, *args: object) -> KnowledgeIntelligenceConsultedError:
        self.calls.append((method, args))
        return KnowledgeIntelligenceConsultedError(
            f"a facade test consulted knowledge_intelligence.{method}"
        )

    async def get_knowledge_suggestions(
        self, user_uid: UserUID, entity_uid: EntityUID | None = None
    ) -> Result[KnowledgeSuggestionsResult]:
        raise self._reached("get_knowledge_suggestions", user_uid, entity_uid)

    async def get_knowledge_prerequisites(
        self, entity_uid: EntityUID
    ) -> Result[KnowledgePrerequisitesResult]:
        raise self._reached("get_knowledge_prerequisites", entity_uid)

    async def generate_knowledge_from_entities(
        self, user_uid: UserUID, period_days: int = 30
    ) -> Result[KnowledgeGenerationResult]:
        raise self._reached("generate_knowledge_from_entities", user_uid, period_days)

    async def get_learning_opportunities(
        self, user_uid: UserUID
    ) -> Result[LearningOpportunitiesResult]:
        raise self._reached("get_learning_opportunities", user_uid)


if TYPE_CHECKING:
    # mypy holds the stand-in to the protocol, signatures included; a test passing it
    # to a facade is not checked (tests run with arg-type off).
    _IS_ITS_PROTOCOL: type[KnowledgeIntelligenceOperations] = UnconsultedKnowledgeIntelligence
