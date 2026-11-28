"""
Productivity Mixin — TasksIntelligenceService
=============================================

Analytics engine methods: learning patterns, knowledge-aware priorities,
task insights, mastery progression.

Part of tasks_intelligence_service.py decomposition (April 2026).
See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from core.constants import QueryLimit
from core.models.enums import EntityStatus
from core.models.task.task import Task
from core.ports.domain_protocols import TasksOperations
from core.services.base_analytics_service import BaseAnalyticsService
from core.services.tasks.task_relationships import TASK_KNOWLEDGE_KEYS, TaskRelationships
from core.services.tasks_types import KnowledgePatternAnalysis
from core.services.whole_set_read import find_all_by
from core.utils.bounded_gather import gather_bounded
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from core.models.type_hints import UserUID
    from core.services.tasks.task_knowledge_analyzer import TaskKnowledgeAnalyzer


class _ProductivityMixin(BaseAnalyticsService[TasksOperations, Task]):
    """
    Analytics engine methods for TasksIntelligenceService.

    Delegates to TaskKnowledgeAnalyzer for pattern detection, priority calculation,
    insight generation, and mastery tracking.

    Inherits the analytics base its host is built on, so the attributes and
    helpers these methods read carry the base's types; it declares only what
    its host sets beyond the base.
    """

    # Populated by TasksIntelligenceService.__init__
    _knowledge_analyzer: TaskKnowledgeAnalyzer

    async def analyze_learning_patterns(
        self, user_uid: UserUID, timeframe_days: int = 30
    ) -> Result[list[Any]]:
        """
        Analyze learning patterns across user's task activities.

        Args:
            user_uid: User to analyze
            timeframe_days: Analysis timeframe in days

        Returns:
            Result containing detected learning patterns
        """
        tasks_result = await find_all_by(
            self.backend, self.logger, "Task learning-pattern analysis", user_uid=user_uid
        )
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        return await self._knowledge_analyzer.analyze_learning_patterns(
            tasks_result.value, timeframe_days
        )

    async def calculate_knowledge_aware_priorities(
        self, user_uid: UserUID, task_uids: list[str] | None = None
    ) -> Result[list[Any]]:
        """
        Calculate knowledge-aware priority scores for tasks.

        Args:
            user_uid: User whose tasks to prioritize
            task_uids: Specific task UIDs to prioritize (None for all)

        Returns:
            Result containing knowledge-aware priority scores
        """
        from operator import attrgetter

        tasks_result = await find_all_by(
            self.backend, self.logger, "Knowledge-aware task priorities", user_uid=user_uid
        )
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        all_tasks = tasks_result.value

        if task_uids:
            tasks_to_prioritize = [t for t in all_tasks if t.uid in task_uids]
        else:
            tasks_to_prioritize = [
                t
                for t in all_tasks
                if t.status in [EntityStatus.DRAFT, EntityStatus.ACTIVE, EntityStatus.SCHEDULED]
            ]

        patterns_result = await self.analyze_learning_patterns(user_uid)
        patterns = patterns_result.value if patterns_result.is_ok else []

        knowledge_result = await self._knowledge_by_task(all_tasks)
        if knowledge_result.is_error:
            return Result.fail(knowledge_result)
        knowledge_by_task = knowledge_result.value

        mastery_result = self._knowledge_analyzer.track_knowledge_mastery_progression(
            all_tasks, knowledge_by_task, set().union(*knowledge_by_task.values())
        )
        if mastery_result.is_error:
            return Result.fail(mastery_result)
        mastery_progressions = mastery_result.value

        # One sel_category batch for the tasks being scored — the per-task scorer
        # would otherwise issue one lookup per task. The uids the scorer reads (what
        # each task applies, owner-linked or inferred), over the tasks it scores.
        assert self.relationships is not None  # _require_relationships = True
        rels_list = await gather_bounded(
            TaskRelationships.fetch(task.uid, self.relationships) for task in tasks_to_prioritize
        )
        linked_uids: set[str] = set()
        for rels in rels_list:
            linked_uids.update(rels.applies_knowledge_uids)
        ku_categories = await self._knowledge_analyzer.resolve_ku_categories(list(linked_uids))

        priorities = []
        for task in tasks_to_prioritize:
            priority_result = await self._knowledge_analyzer.calculate_knowledge_aware_priority(
                task, mastery_progressions, patterns, ku_categories=ku_categories
            )
            if priority_result.is_ok:
                priorities.append(priority_result.value)

        priorities.sort(key=attrgetter("final_priority_score"), reverse=True)
        return Result.ok(priorities)

    async def generate_task_insights(
        self, user_uid: UserUID, timeframe_days: int = 30
    ) -> Result[list[Any]]:
        """
        Generate insights from user's completed tasks.

        Args:
            user_uid: User to analyze
            timeframe_days: Analysis timeframe in days

        Returns:
            Result containing generated task insights
        """
        tasks_result = await find_all_by(
            self.backend, self.logger, "Task insight generation", user_uid=user_uid
        )
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        cutoff_date = today_in(current_zone()) - timedelta(days=timeframe_days)
        completed_tasks = [
            task
            for task in tasks_result.value
            if task.status == EntityStatus.COMPLETED
            and task.completion_date
            and task.completion_date >= cutoff_date
        ]

        patterns_result = await self.analyze_learning_patterns(user_uid, timeframe_days)
        patterns = patterns_result.value if patterns_result.is_ok else []

        return await self._knowledge_analyzer.generate_task_insights(completed_tasks, patterns)

    async def track_knowledge_mastery_progression(
        self, user_uid: UserUID, knowledge_uids: list[str] | None = None
    ) -> Result[dict[str, Any]]:
        """
        Track knowledge mastery progression for user.

        Args:
            user_uid: User to analyze
            knowledge_uids: Specific knowledge UIDs to track (None for all)

        Returns:
            Result containing mastery progressions by knowledge UID
        """
        tasks_result = await find_all_by(
            self.backend, self.logger, "Task knowledge-mastery progression", user_uid=user_uid
        )
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        all_tasks = tasks_result.value

        knowledge_result = await self._knowledge_by_task(all_tasks)
        if knowledge_result.is_error:
            return Result.fail(knowledge_result)
        knowledge_by_task = knowledge_result.value

        return self._knowledge_analyzer.track_knowledge_mastery_progression(
            all_tasks,
            knowledge_by_task,
            set().union(*knowledge_by_task.values()) if knowledge_uids is None else knowledge_uids,
        )

    async def _knowledge_by_task(self, tasks: list[Task]) -> Result[dict[str, set[str]]]:
        """The knowledge each task links, read for the whole set in one batch per key.

        A task's knowledge is what it applies — its owner's links and the ones
        grounding inferred — and what it requires (``TASK_KNOWLEDGE_KEYS``): the
        published curriculum ``TaskRelationships`` reads for one task, read here for
        every task at once.

        Backend: batch_get_related_uids, once per key
        """
        knowledge_by_task: dict[str, set[str]] = {task.uid: set() for task in tasks}
        if not tasks:
            return Result.ok(knowledge_by_task)
        assert self.relationships is not None  # _require_relationships = True

        task_uids = list(knowledge_by_task)
        reads = await asyncio.gather(
            *(
                self.relationships.batch_get_related_uids(key, task_uids)
                for key in TASK_KNOWLEDGE_KEYS
            )
        )
        for read in reads:
            if read.is_error:
                return Result.fail(read)
            for task_uid, knowledge_uids in read.value.items():
                knowledge_by_task[task_uid].update(knowledge_uids)
        return Result.ok(knowledge_by_task)

    async def analyze_task_learning_metrics(
        self, _filters: dict[str, Any] | None = None
    ) -> Result[list[dict[str, Any]]]:
        """
        Analyze learning metrics from tasks using Task model capabilities.

        Scores each task for knowledge complexity, learning impact, bridge-task
        detection, and mastery validation. Different from
        get_learning_opportunities() which uses graph intelligence for discovery;
        this is per-task scoring, sorted by learning impact.

        GRAPH-NATIVE: A task's learning opportunities are the Kus it links — read
        from its knowledge edges, then handed to the Task model methods.
        """
        tasks_result = await self.backend.list(limit=QueryLimit.SMALL)
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        tasks, _ = tasks_result.value
        if not tasks:
            return Result.ok([])

        assert self.relationships is not None  # _require_relationships = True
        rels_list = await gather_bounded(
            TaskRelationships.fetch(task.uid, self.relationships) for task in tasks
        )

        opportunities: list[dict[str, Any]] = []
        for task, rels in zip(tasks, rels_list, strict=False):
            knowledge_uids = rels.get_combined_knowledge_uids()
            if not knowledge_uids:
                continue
            opportunities.append(
                {
                    "task_uid": task.uid,
                    "title": task.title,
                    "opportunities_count": len(knowledge_uids),
                    # knowledge_patterns inferred from relationships, not a stored field
                    "knowledge_patterns": [],
                    "complexity_score": task.calculate_knowledge_complexity(knowledge_uids),
                    "learning_impact": task.calculate_learning_impact(knowledge_uids),
                    "is_bridge_task": task.is_knowledge_bridge(),
                    "validates_mastery": task.validates_knowledge_mastery(),
                }
            )

        opportunities.sort(key=itemgetter("learning_impact"), reverse=True)
        return Result.ok(opportunities)

    async def generate_task_knowledge_insights(
        self, _domain_filter: str | None = None
    ) -> Result[dict[str, Any]]:
        """
        Generate knowledge insights summary across all user tasks.

        Aggregates bridge-task count, mastery-validation count, high-complexity
        count, and total learning opportunities; derives ratios and knowledge
        pattern analysis.

        GRAPH-NATIVE: Fetches relationships for each task, a bounded number at a time.
        """
        tasks_result = await self.backend.list(limit=QueryLimit.COMPREHENSIVE)
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        all_tasks, _ = tasks_result.value

        if not all_tasks:
            return Result.ok(
                {
                    "total_tasks_analyzed": 0,
                    "knowledge_bridge_tasks": 0,
                    "mastery_validation_tasks": 0,
                    "high_complexity_tasks": 0,
                    "total_learning_opportunities": 0,
                    "average_learning_opportunities": 0,
                    "bridge_task_ratio": 0,
                    "mastery_validation_ratio": 0,
                    "knowledge_discovery_patterns": {},
                }
            )

        assert self.relationships is not None  # _require_relationships = True
        rels_list = await gather_bounded(
            TaskRelationships.fetch(task.uid, self.relationships) for task in all_tasks
        )

        knowledge_bridge_tasks: list[Task] = []
        mastery_validation_tasks: list[Task] = []
        high_complexity_tasks: list[Task] = []
        total_learning_opportunities = 0

        for task, rels in zip(all_tasks, rels_list, strict=False):
            knowledge_uids = rels.get_combined_knowledge_uids()
            if task.is_knowledge_bridge():
                knowledge_bridge_tasks.append(task)
            if task.validates_knowledge_mastery():
                mastery_validation_tasks.append(task)
            if task.calculate_knowledge_complexity(knowledge_uids) > 0.7:
                high_complexity_tasks.append(task)
            total_learning_opportunities += len(knowledge_uids)

        insights = {
            "total_tasks_analyzed": len(all_tasks),
            "knowledge_bridge_tasks": len(knowledge_bridge_tasks),
            "mastery_validation_tasks": len(mastery_validation_tasks),
            "high_complexity_tasks": len(high_complexity_tasks),
            "total_learning_opportunities": total_learning_opportunities,
            "average_learning_opportunities": total_learning_opportunities / len(all_tasks),
            "bridge_task_ratio": len(knowledge_bridge_tasks) / len(all_tasks),
            "mastery_validation_ratio": len(mastery_validation_tasks) / len(all_tasks),
            "knowledge_discovery_patterns": self._analyze_task_knowledge_patterns(rels_list),
        }

        return Result.ok(insights)

    def _analyze_task_knowledge_patterns(
        self, rels_list: list[TaskRelationships]
    ) -> KnowledgePatternAnalysis:
        """Derive knowledge-combination frequencies across tasks."""
        pattern_counts: dict[str, int] = {}
        knowledge_combinations: dict[tuple[str, ...], int] = {}

        for rels in rels_list:
            all_knowledge = rels.get_combined_knowledge_uids()
            if len(all_knowledge) > 1:
                combo_key = tuple(sorted(all_knowledge))
                knowledge_combinations[combo_key] = knowledge_combinations.get(combo_key, 0) + 1

        return KnowledgePatternAnalysis(
            common_patterns=dict(
                sorted(pattern_counts.items(), key=itemgetter(1), reverse=True)[:10]
            ),
            frequent_knowledge_combinations=dict(
                sorted(knowledge_combinations.items(), key=itemgetter(1), reverse=True)[:5]
            ),
            total_unique_patterns=len(pattern_counts),
            total_knowledge_combinations=len(knowledge_combinations),
        )
