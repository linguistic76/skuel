"""AI service wiring — conditional on INTELLIGENCE_TIER=FULL."""

from typing import TYPE_CHECKING

from core.models.enums.entity_enums import EntityType
from core.utils.logging import get_logger

if TYPE_CHECKING:
    from core.services.activity_services import ActivityServices
    from core.services.embeddings_service import EmbeddingsService
    from core.services.learning_services import LearningServices
    from core.services.llm_service import LLMService

logger = get_logger("skuel.bootstrap")


def _wire_ai_services(
    llm_service: LLMService | None,
    embeddings_service: EmbeddingsService | None,
    activity_services: ActivityServices,
    learning_services: LearningServices,
) -> None:
    """Create and wire AI services into domain facades (ADR-024: Two-Tier Intelligence).

    The only code that puts an AI service in the eight facades' ``.ai``: no facade
    constructor takes one, so each holds None from construction until this sets it.
    Every facade's ``.ai`` stays None if LLM, embeddings or vector search is
    unavailable — the curriculum pair rank through the vector index.
    """
    vector_search_service = learning_services["vector_search_service"]
    if not (llm_service and embeddings_service and vector_search_service):
        logger.info("⚠️ AI services skipped (LLM, embeddings or vector search not available)")
        return

    from core.services.choices.choices_ai_service import ChoicesAIService
    from core.services.events.events_ai_service import EventsAIService
    from core.services.goals.goals_ai_service import GoalsAIService
    from core.services.habits.habits_ai_service import HabitsAIService
    from core.services.lp.lp_ai_service import LpAIService
    from core.services.principles.principles_ai_service import PrinciplesAIService
    from core.services.ps.ps_ai_service import PsAIService
    from core.services.tasks.tasks_ai_service import TasksAIService

    # Create AI services for Activity Domains (6)
    activity_ai_classes = {
        EntityType.TASK: TasksAIService,
        EntityType.GOAL: GoalsAIService,
        EntityType.HABIT: HabitsAIService,
        EntityType.EVENT: EventsAIService,
        EntityType.CHOICE: ChoicesAIService,
        EntityType.PRINCIPLE: PrinciplesAIService,
    }
    for entity_type, ai_cls in activity_ai_classes.items():
        facade = activity_services[entity_type.plural_slug()]
        facade.ai = ai_cls(
            backend=facade.core.backend,
            llm_service=llm_service,
            embeddings_service=embeddings_service,
        )

    # Create AI services for Curriculum Domains (2)
    ps_ai = PsAIService(
        backend=learning_services["ps"].core.backend,
        llm_service=llm_service,
        embeddings_service=embeddings_service,
        vector_search=vector_search_service,
    )
    lp_ai = LpAIService(
        backend=learning_services["learning_paths"].core.backend,
        llm_service=llm_service,
        embeddings_service=embeddings_service,
        vector_search=vector_search_service,
    )
    # Wire AI services into Curriculum Domain facades (post-construction)
    learning_services["ps"].ai = ps_ai
    learning_services["learning_paths"].ai = lp_ai

    logger.info("✅ AI services created and wired (8 services: 6 Activity + 2 Curriculum)")
