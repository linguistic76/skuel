"""Orchestration methods extracted from TasksService facade."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from core.utils.result_simplified import Result

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from core.models.task.task import Task
    from core.services.relationships import UnifiedRelationshipService


class _OrchestrationMixin:
    """Orchestration methods for TasksService."""

    # boundary: service-registry — the facade holds the relationship service the
    # factory builds as UnifiedRelationshipService[Any, Any, Any].
    relationships: UnifiedRelationshipService[Any, Any, Any]
    get_task: Callable[[str], Awaitable[Result[Task]]]  # Provided by TasksService facade

    async def analyze_task_knowledge_impact(self, task_uid: str) -> Result[dict[str, Any]]:
        """
        Analyze the knowledge impact of a specific task.

        The scores come from the Task's own fields and the knowledge it links, read
        from its graph edges.
        """
        from core.services.tasks.task_relationships import TaskRelationships

        task_result = await self.get_task(task_uid)
        if task_result.is_error:
            return Result.fail(task_result)

        task = task_result.value

        # GRAPH-NATIVE: Fetch relationship data from graph
        rels = await TaskRelationships.fetch(task.uid, self.relationships)

        knowledge_uids = rels.get_combined_knowledge_uids()
        impact_analysis = {
            "task_uid": task.uid,
            "title": task.title,
            "knowledge_complexity_score": task.calculate_knowledge_complexity(knowledge_uids),
            "learning_impact_score": task.calculate_learning_impact(knowledge_uids),
            "is_knowledge_bridge": task.is_knowledge_bridge(),
            "validates_mastery": task.validates_knowledge_mastery(),
            "combined_knowledge_uids": knowledge_uids,
        }

        return Result.ok(impact_analysis)
