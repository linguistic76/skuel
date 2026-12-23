# skuel-lint: disable-file=SKUEL005 -- read-only aggregation views: compose fail-soft metric dicts, degraded layers render empty ("analytics aggregate, they don't create")
"""
Analytics Aggregation Service
==============================

Cross-layer synthesis and pattern detection for Life Analytics.

This service provides holistic analytics that synthesize insights across
ALL 4 architectural layers:
- Layer 0: Curriculum (Knowledge, Learning Paths)
- Layer 1: Activities (7 domains: Tasks, Habits, Goals, Events, Finance, Choices, Principles)
- Layer 2: Pipeline (Journals - reflection and metacognition)
- Layer 3: Meta-Analysis (Life Path alignment)

NEW in v2.0.0: Cross-Layer Synthesis
- Knowledge-activity correlations: "Which activities drive knowledge embodiment?"
- Journal-reflection impact: "How does reflection affect alignment?"
- Curriculum progress integration: "Am I learning what I'm practicing?"
- Complete 4-layer holistic view

Life Analytics answer questions like:
- "Show me my weekly life summary across ALL layers"
- "Which activities are driving my Life Path alignment?"
- "How is reflection impacting my growth?"
- "What patterns exist across knowledge, activities, and reflection?"
- "Am I learning what I'm living?"

Part of the 4-service Analytics architecture:
- AnalyticsMetricsService: ALL layers metrics (0, 1, 2)
- AnalyticsAggregationService: Cross-layer synthesis (this file)
- AnalyticsLifePathService: Life Path alignment tracking
- AnalyticsService: Facade orchestrating all services

Philosophy: "Everything flows toward the life path"
"""

from datetime import date
from typing import Any

from core.models.enums import Domain
from core.models.type_hints import UserUID
from core.ports.analytics_protocols import AnalyticsMetricsOperations
from core.utils.logging import get_logger
from core.utils.result_simplified import Result

logger = get_logger(__name__)


def _layer_metrics(layer_name: str, result: Result[dict[str, Any]]) -> dict[str, Any]:
    """
    Unwrap one layer's metrics into the plain dict every analysis helper expects.

    Every ``AnalyticsMetricsService.calculate_*_metrics`` method returns
    ``Result[dict]``, while the ``_analyze_*`` / ``_synthesize_*`` helpers below
    index and ``.get()`` their arguments directly — ``Result`` supports neither,
    so a ``Result`` reaching them raises rather than degrading.

    A failed layer becomes ``{}``, which the helpers' ``.get(key, default)``
    calls turn into the zero-valued view this file's fail-soft contract
    promises. It is logged on the way through, because an empty layer and a
    genuinely quiet week are indistinguishable in the rendered output.
    """
    return result.log_if_error(f"{layer_name} metrics unavailable, rendering empty layer").or_else(
        {}
    )


class AnalyticsAggregationService:
    """
    Cross-layer aggregation and pattern detection for Life Analytics.

    Version 2.0.0: Synthesizes data from ALL 4 layers to generate
    holistic insights about the user's life, learning, and growth.

    Cross-layer synthesis capabilities:
    - Layer 0 + Layer 1: Knowledge-activity correlations
    - Layer 2 + Layer 1: Journal-reflection impact on activities
    - Layer 0 + Layer 2: Learning-reflection patterns
    - Layer 3: Life Path alignment synthesis (via AnalyticsLifePathService)
    """

    def __init__(self, metrics_service: AnalyticsMetricsOperations) -> None:
        """
        Initialize with metrics service.

        Typed against the protocol rather than ``Any``: the untyped collaborator
        erased the ``Result`` return of all fifteen ``calculate_*_metrics`` calls
        below, which is why storing them into ``dict``-annotated parameters was
        invisible to mypy.

        Args:
            metrics_service: AnalyticsMetricsService for domain statistics
        """
        self.metrics = metrics_service

    # ========================================================================
    # LIFE SUMMARIES (ALL 7 DOMAINS)
    # ========================================================================

    async def aggregate_weekly_life_summary(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> dict[str, Any]:
        """
        Generate weekly life summary across ALL 4 layers.

        NEW in v2.0.0: Includes Layer 0 (knowledge), Layer 2 (journals),
        and cross-layer synthesis in addition to Layer 1 (7 domains).

        Returns comprehensive view of user's week showing:
        - Layer 1: Activity across 7 domains
        - Layer 0: Knowledge substance and curriculum progress
        - Layer 2: Journal reflections and themes
        - Cross-layer: Knowledge-activity correlations, reflection impact
        """
        logger.info(f"Generating weekly life summary (ALL layers) for user {user_uid}")

        # Layer 1: Collect metrics from all 6 activity domains
        tasks_metrics = _layer_metrics(
            "tasks", await self.metrics.calculate_task_metrics(user_uid, start_date, end_date)
        )
        habits_metrics = _layer_metrics(
            "habits", await self.metrics.calculate_habit_metrics(user_uid, start_date, end_date)
        )
        goals_metrics = _layer_metrics(
            "goals", await self.metrics.calculate_goal_metrics(user_uid, start_date, end_date)
        )
        events_metrics = _layer_metrics(
            "events", await self.metrics.calculate_event_metrics(user_uid, start_date, end_date)
        )
        choices_metrics = _layer_metrics(
            "choices", await self.metrics.calculate_choice_metrics(user_uid, start_date, end_date)
        )
        principles_metrics = _layer_metrics(
            "principles",
            await self.metrics.calculate_principle_metrics(user_uid, start_date, end_date),
        )

        # Layer 0: Knowledge and curriculum metrics
        knowledge_metrics = _layer_metrics(
            "knowledge",
            await self.metrics.calculate_knowledge_metrics(user_uid, start_date, end_date),
        )
        curriculum_metrics = _layer_metrics(
            "curriculum", (await self.metrics.calculate_curriculum_metrics(user_uid)).map(dict)
        )

        # Layer 2: Journal reflection metrics (NEW - )
        journal_metrics = _layer_metrics(
            "journal", await self.metrics.calculate_journal_metrics(user_uid, start_date, end_date)
        )

        # Layer 1: Aggregate activity statistics
        layer1_domains = {
            "tasks": tasks_metrics,
            "habits": habits_metrics,
            "goals": goals_metrics,
            "events": events_metrics,
            "choices": choices_metrics,
            "principles": principles_metrics,
        }

        total_activity = self._calculate_total_activity(layer1_domains)
        domain_activity_ranking = self._rank_domains_by_activity(layer1_domains)

        # NEW: Cross-layer synthesis
        cross_layer_insights = self._synthesize_cross_layer_insights(
            layer1_domains=layer1_domains,
            knowledge_metrics=knowledge_metrics,
            journal_metrics=journal_metrics,
            curriculum_metrics=curriculum_metrics,
        )

        return {
            "period": {"start": start_date.isoformat(), "end": end_date.isoformat()},
            "total_activity_score": total_activity,
            "domain_rankings": domain_activity_ranking,
            # Layer 1: Activity domains
            "layer_1_activities": layer1_domains,
            # Layer 0: Curriculum and knowledge (NEW)
            "layer_0_knowledge": {
                "substance_metrics": knowledge_metrics,
                "curriculum_progress": curriculum_metrics,
            },
            # Layer 2: Journals and reflection (NEW)
            "layer_2_reflection": journal_metrics,
            # Cross-layer synthesis (NEW)
            "cross_layer_insights": cross_layer_insights,
            # Enhanced summary with all layers
            "summary": self._generate_cross_layer_summary_text(
                domain_activity_ranking, knowledge_metrics, journal_metrics, cross_layer_insights
            ),
        }

    async def aggregate_monthly_life_review(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> dict[str, Any]:
        """
        Generate monthly life review across ALL 7 domains.

        Deeper analysis than weekly summary, includes trends and
        monthly patterns.
        """
        logger.info(f"Generating monthly life review for user {user_uid}")

        # Reuse weekly aggregation logic
        weekly_data = await self.aggregate_weekly_life_summary(user_uid, start_date, end_date)

        # Add monthly-specific analysis
        monthly_trends = self._analyze_monthly_trends(weekly_data["layer_1_activities"])
        goal_progress = self._analyze_goal_progress(weekly_data["layer_1_activities"]["goals"])

        return {
            **weekly_data,
            "monthly_trends": monthly_trends,
            "goal_progress_analysis": goal_progress,
            "summary": self._generate_monthly_review_text(
                weekly_data["domain_rankings"], monthly_trends, goal_progress
            ),
        }

    async def aggregate_quarterly_progress(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> dict[str, Any]:
        """
        Generate quarterly progress report across ALL 7 domains.

        Long-term trends and strategic assessment.
        """
        logger.info(f"Generating quarterly progress for user {user_uid}")

        # Collect domain metrics
        monthly_data = await self.aggregate_monthly_life_review(user_uid, start_date, end_date)

        # Add quarterly analysis
        strategic_insights = self._analyze_strategic_progress(monthly_data["layer_1_activities"])

        return {
            **monthly_data,
            "strategic_insights": strategic_insights,
            "quarter_summary": self._generate_quarterly_summary_text(
                monthly_data["domain_rankings"], strategic_insights
            ),
        }

    async def aggregate_yearly_review(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> dict[str, Any]:
        """
        Generate yearly review across ALL 7 domains.

        Annual retrospective and forward-looking assessment.
        """
        logger.info(f"Generating yearly review for user {user_uid}")

        # Collect domain metrics
        quarterly_data = await self.aggregate_quarterly_progress(user_uid, start_date, end_date)

        # Add yearly analysis
        year_achievements = self._analyze_year_achievements(quarterly_data["layer_1_activities"])
        growth_areas = self._identify_growth_opportunities(quarterly_data["layer_1_activities"])

        return {
            **quarterly_data,
            "year_achievements": year_achievements,
            "growth_opportunities": growth_areas,
            "year_summary": self._generate_yearly_summary_text(
                quarterly_data["domain_rankings"], year_achievements, growth_areas
            ),
        }

    # ========================================================================
    # PATTERN DETECTION
    # ========================================================================

    async def detect_cross_domain_patterns(
        self, user_uid: UserUID, start_date: date, end_date: date
    ) -> dict[str, Any]:
        """
        Detect patterns and relationships across domains.

        Examples:
        - Are choices aligned with principles?
        - Do goals have supporting habits?
        """
        logger.info(f"Detecting cross-domain patterns for user {user_uid}")

        # Collect all domain metrics
        tasks_metrics = _layer_metrics(
            "tasks", await self.metrics.calculate_task_metrics(user_uid, start_date, end_date)
        )
        habits_metrics = _layer_metrics(
            "habits", await self.metrics.calculate_habit_metrics(user_uid, start_date, end_date)
        )
        goals_metrics = _layer_metrics(
            "goals", await self.metrics.calculate_goal_metrics(user_uid, start_date, end_date)
        )
        events_metrics = _layer_metrics(
            "events", await self.metrics.calculate_event_metrics(user_uid, start_date, end_date)
        )
        choices_metrics = _layer_metrics(
            "choices", await self.metrics.calculate_choice_metrics(user_uid, start_date, end_date)
        )
        principles_metrics = _layer_metrics(
            "principles",
            await self.metrics.calculate_principle_metrics(user_uid, start_date, end_date),
        )

        # Detect patterns
        return {
            "choice_principle_alignment": self._analyze_choice_principle_alignment(
                choices_metrics, principles_metrics
            ),
            "goal_habit_support": self._analyze_goal_habit_support(goals_metrics, habits_metrics),
            "time_allocation": self._analyze_time_allocation(
                events_metrics, tasks_metrics, habits_metrics
            ),
            "domain_balance": self._assess_domain_balance(
                {
                    "tasks": tasks_metrics,
                    "habits": habits_metrics,
                    "goals": goals_metrics,
                    "events": events_metrics,
                    "choices": choices_metrics,
                    "principles": principles_metrics,
                }
            ),
        }

    # ========================================================================
    # ANALYSIS HELPERS
    # ========================================================================

    def _calculate_total_activity(self, domains: dict[str, dict]) -> float:
        """Calculate overall activity score across all domains"""
        scores = []

        # Tasks activity (0-100 based on completion rate)
        if "total_count" in domains["tasks"]:
            scores.append(min(domains["tasks"]["total_count"] * 10, 100))

        # Habits activity (0-100 based on active habits)
        if "total_active" in domains["habits"]:
            scores.append(min(domains["habits"]["total_active"] * 15, 100))

        # Goals activity (0-100 based on active goals)
        if "total_active" in domains["goals"]:
            scores.append(min(domains["goals"]["total_active"] * 20, 100))

        # Events activity (0-100 based on scheduled hours)
        if "total_hours_scheduled" in domains["events"]:
            scores.append(min(domains["events"]["total_hours_scheduled"] * 2, 100))

        # Choices activity (0-100 based on choice count)
        if "total_choices" in domains["choices"]:
            scores.append(min(domains["choices"]["total_choices"] * 25, 100))

        # Principles activity (0-100 based on active principles)
        if "active_principles" in domains["principles"]:
            scores.append(min(domains["principles"]["active_principles"] * 15, 100))

        return round(sum(scores) / len(scores), 1) if scores else 0.0

    def _rank_domains_by_activity(self, domains: dict[str, dict]) -> list[dict[str, Any]]:
        """Rank domains by activity level"""
        rankings = []

        for domain_name, metrics in domains.items():
            activity_score = 0

            if domain_name == Domain.TASKS.value:
                activity_score = metrics.get("total_count", 0)
            elif domain_name == Domain.HABITS.value:
                activity_score = metrics.get("total_active", 0) * 2
            elif domain_name == Domain.GOALS.value:
                activity_score = metrics.get("total_active", 0) * 3
            elif domain_name == Domain.EVENTS.value:
                activity_score = metrics.get("total_count", 0)
            elif domain_name == Domain.CHOICES.value:
                activity_score = metrics.get("total_choices", 0) * 2
            elif domain_name == Domain.PRINCIPLES.value:
                activity_score = metrics.get("active_principles", 0) * 2

            rankings.append({"domain": domain_name, "activity_score": activity_score})

        # Sort by activity score descending
        from core.utils.sort_functions import get_activity_score

        rankings.sort(key=get_activity_score, reverse=True)

        return rankings

    def _analyze_monthly_trends(self, domains: dict[str, dict]) -> dict[str, Any]:
        """Analyze trends over the month"""
        return {
            "completion_trends": {
                "tasks": domains["tasks"].get("completion_rate", 0),
                "habits": domains["habits"].get("completion_rate", 0),
                "goals": domains["goals"].get("avg_progress_percentage", 0),
            },
            "activity_distribution": self._rank_domains_by_activity(domains),
        }

    def _analyze_goal_progress(self, goal_metrics: dict) -> dict[str, Any]:
        """Analyze goal progress for monthly review"""
        return {
            "on_track": goal_metrics.get("on_track_count", 0),
            "at_risk": goal_metrics.get("at_risk_count", 0),
            "avg_progress": goal_metrics.get("avg_progress_percentage", 0),
            "completion_rate": goal_metrics.get("completion_rate", 0),
        }

    def _analyze_strategic_progress(self, domains: dict[str, dict]) -> dict[str, Any]:
        """Strategic analysis for quarterly review"""
        return {
            "goal_achievement": domains["goals"].get("completion_rate", 0),
            "habit_consistency": domains["habits"].get("consistency_rate", 0),
            "principle_alignment": domains["principles"].get("alignment_score", 0),
            "recommendation": "Focus on maintaining habit consistency to support goal progress",
        }

    def _analyze_year_achievements(self, domains: dict[str, dict]) -> dict[str, Any]:
        """What happened in the year: goals achieved, habits started, principles
        adopted, choices decided. Each counts the year it happened in, not the
        things in play through the year."""
        return {
            "goals_completed": domains["goals"].get("total_completed", 0),
            "habits_established": domains["habits"].get("started_count", 0),
            "principles_defined": domains["principles"].get("adopted_count", 0),
            "key_decisions": domains["choices"].get("decided_count", 0),
        }

    def _identify_growth_opportunities(self, domains: dict[str, dict]) -> list[str]:
        """Identify areas for growth"""
        opportunities = []

        # Check goal completion rate
        if domains["goals"].get("completion_rate", 0) < 50:
            opportunities.append(
                "Improve goal achievement rate - consider breaking goals into smaller milestones"
            )

        # Check habit consistency
        if domains["habits"].get("consistency_rate", 0) < 70:
            opportunities.append("Strengthen habit consistency - focus on keystone habits")

        # Check principle alignment
        if domains["principles"].get("alignment_score", 0) < 70:
            opportunities.append("Align choices more closely with core principles")

        return opportunities

    def _analyze_choice_principle_alignment(
        self, choices_metrics: dict, principles_metrics: dict
    ) -> dict[str, Any]:
        """Analyze how well choices align with principles"""
        return {
            "alignment_score": principles_metrics.get("alignment_score", 0),
            "choices_count": choices_metrics.get("total_choices", 0),
            "principles_count": principles_metrics.get("active_principles", 0),
        }

    def _analyze_goal_habit_support(
        self, goals_metrics: dict, habits_metrics: dict
    ) -> dict[str, Any]:
        """Analyze if habits support goals"""
        return {
            "goals_active": goals_metrics.get("total_active", 0),
            "habits_active": habits_metrics.get("total_active", 0),
            "support_ratio": habits_metrics.get("total_active", 0)
            / max(goals_metrics.get("total_active", 1), 1),
        }

    def _analyze_time_allocation(
        self, events_metrics: dict, tasks_metrics: dict, habits_metrics: dict
    ) -> dict[str, Any]:
        """Analyze how time is allocated"""
        return {
            "total_scheduled_hours": events_metrics.get("total_hours_scheduled", 0),
            "tasks_count": tasks_metrics.get("total_count", 0),
            "habits_count": habits_metrics.get("total_active", 0),
        }

    def _assess_domain_balance(self, domains: dict[str, dict]) -> dict[str, Any]:
        """Assess balance across domains"""
        activity_levels = self._rank_domains_by_activity(domains)

        # Check if any domain is significantly more active than others
        if len(activity_levels) > 0:
            top_activity = activity_levels[0]["activity_score"]
            bottom_activity = (
                activity_levels[-1]["activity_score"] if len(activity_levels) > 1 else 0
            )

            imbalance = top_activity > (bottom_activity * 3) if bottom_activity > 0 else False

            return {
                "balanced": not imbalance,
                "most_active_domain": activity_levels[0]["domain"],
                "least_active_domain": activity_levels[-1]["domain"]
                if len(activity_levels) > 1
                else None,
                "recommendation": "Consider increasing activity in underutilized domains"
                if imbalance
                else "Good balance across domains",
            }

        return {"balanced": True, "recommendation": "No activity detected"}

    # ========================================================================
    # CROSS-LAYER SYNTHESIS
    # ========================================================================

    def _synthesize_cross_layer_insights(
        self,
        layer1_domains: dict[str, dict],
        knowledge_metrics: dict[str, Any],
        journal_metrics: dict[str, Any],
        curriculum_metrics: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Synthesize insights across ALL 4 architectural layers.

        This is the core - identifies patterns and
        correlations that span multiple layers.

        Returns:
            dict with cross-layer insights:
            - knowledge_activity_correlation: Which activities drive embodiment?
            - journal_reflection_impact: How does reflection affect alignment?
            - learning_doing_alignment: Am I practicing what I'm learning?
            - curriculum_activity_mapping: Which domains support which learning paths?
        """
        return {
            "knowledge_activity_correlation": self._correlate_knowledge_activities(
                knowledge_metrics, layer1_domains
            ),
            "journal_reflection_impact": self._analyze_journal_impact(
                journal_metrics, layer1_domains, knowledge_metrics
            ),
            "learning_doing_alignment": self._assess_learning_doing_alignment(
                curriculum_metrics, layer1_domains
            ),
            "curriculum_activity_mapping": self._map_curriculum_to_activities(
                curriculum_metrics, knowledge_metrics, layer1_domains
            ),
        }

    def _correlate_knowledge_activities(
        self, knowledge_metrics: dict[str, Any], layer1_domains: dict[str, dict]
    ) -> dict[str, Any]:
        """
        Analyze which Layer 1 activities drive knowledge embodiment (Layer 0).

        This answers: "Which activities are making my knowledge REAL?"

        Returns correlation between activity levels and substance scores.
        """
        avg_substance = knowledge_metrics.get("avg_substance_score", 0.0)
        embodied_count = knowledge_metrics.get("embodied_knowledge", 0)
        total_knowledge = knowledge_metrics.get("total_knowledge_units", 0)

        # Calculate activity intensity for domains that drive substance
        habits_activity = layer1_domains["habits"].get("total_active", 0)
        tasks_activity = layer1_domains["tasks"].get("total_count", 0)
        events_activity = layer1_domains["events"].get("total_count", 0)

        # Substance-driving domains ranked by weight (from substance philosophy)
        # Habits: 0.10, Journals: 0.07, Choices: 0.07, Events: 0.05, Tasks: 0.05
        substance_drivers = {
            "habits": {
                "activity_level": habits_activity,
                "weight": 0.10,
                "contribution_estimate": habits_activity * 0.10,
            },
            "tasks": {
                "activity_level": tasks_activity,
                "weight": 0.05,
                "contribution_estimate": tasks_activity * 0.05,
            },
            "events": {
                "activity_level": events_activity,
                "weight": 0.05,
                "contribution_estimate": events_activity * 0.05,
            },
        }

        # Identify highest-contributing domain. The `default=` never fires — the
        # mapping above always has all three keys — so on a week with no activity
        # `max` still returns a domain, at a contribution of 0.0. Naming that
        # domain would assert a driver the data does not support ("Prioritize
        # habits" to a learner who logged nothing), so a zero total means no
        # driver, which is the state the "No significant activity" path exists for.
        from core.utils.sort_functions import get_contribution_estimate

        top_name: str | None = None
        if any(driver["contribution_estimate"] > 0 for driver in substance_drivers.values()):
            top_name = max(substance_drivers.items(), key=get_contribution_estimate)[0]

        return {
            "avg_substance_score": round(avg_substance, 2),
            "embodiment_rate": round(embodied_count / max(total_knowledge, 1), 2),
            "substance_drivers": substance_drivers,
            "top_substance_driver": top_name if top_name else "none",
            "insight": self._generate_knowledge_activity_insight(
                avg_substance, substance_drivers, top_name
            ),
        }

    def _analyze_journal_impact(
        self,
        journal_metrics: dict[str, Any],
        layer1_domains: dict[str, dict],
        knowledge_metrics: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Analyze how Layer 2 (journals/reflection) impacts Layer 0 and Layer 1.

        This answers: "How is reflection helping me grow?"

        Correlates reflection frequency with knowledge substance and activity quality.
        """
        reflection_frequency = journal_metrics.get("reflection_frequency", 0.0)
        entry_count = journal_metrics.get("total_entries", 0)
        metacognition_score = journal_metrics.get("metacognition_score", 0.0)

        avg_substance = knowledge_metrics.get("avg_substance_score", 0.0)
        layer1_domains["tasks"].get("completion_rate", 0)
        habit_consistency = layer1_domains["habits"].get("consistency_rate", 0)

        # Estimate journal contribution to substance (weight: 0.07)
        journal_substance_contribution = entry_count * 0.07

        # Simple correlation heuristic:
        # Higher reflection frequency should correlate with higher substance & consistency
        reflection_quality = (
            "low"
            if reflection_frequency < 0.3
            else "medium"
            if reflection_frequency < 0.7
            else "high"
        )

        return {
            "reflection_frequency": round(reflection_frequency, 2),
            "reflection_quality": reflection_quality,
            "metacognition_score": round(metacognition_score, 2),
            "estimated_substance_contribution": round(journal_substance_contribution, 2),
            "correlations": {
                "reflection_to_substance": "positive"
                if (reflection_frequency > 0.5 and avg_substance > 0.5)
                else "neutral",
                "reflection_to_consistency": "positive"
                if (reflection_frequency > 0.5 and habit_consistency > 70)
                else "neutral",
            },
            "insight": self._generate_journal_impact_insight(
                reflection_frequency, reflection_quality, metacognition_score
            ),
        }

    def _assess_learning_doing_alignment(
        self, curriculum_metrics: dict[str, Any], layer1_domains: dict[str, dict]
    ) -> dict[str, Any]:
        """
        Assess alignment between what user is learning (Layer 0) and doing (Layer 1).

        This answers: "Am I practicing what I'm learning?"

        Compares active learning paths with activity patterns.
        """
        active_paths = curriculum_metrics.get("active_learning_paths", 0)
        in_progress_steps = curriculum_metrics.get("in_progress_path_steps", 0)
        mastered_kus = curriculum_metrics.get("mastered_knowledge_units", 0)

        # Activity in knowledge-application domains
        tasks_count = layer1_domains["tasks"].get("total_count", 0)
        habits_count = layer1_domains["habits"].get("total_active", 0)
        events_count = layer1_domains["events"].get("total_count", 0)

        # Heuristic: If learning actively (steps > 0), expect corresponding activity
        learning_activity_ratio = (tasks_count + habits_count + events_count) / max(
            in_progress_steps, 1
        )

        alignment_status = (
            "high"
            if learning_activity_ratio >= 5
            else "medium"
            if learning_activity_ratio >= 2
            else "low"
        )

        return {
            "active_learning_paths": active_paths,
            "in_progress_steps": in_progress_steps,
            "mastered_knowledge": mastered_kus,
            "activity_levels": {
                "tasks": tasks_count,
                "habits": habits_count,
                "events": events_count,
            },
            "learning_activity_ratio": round(learning_activity_ratio, 1),
            "alignment_status": alignment_status,
            "insight": self._generate_learning_doing_insight(
                in_progress_steps, learning_activity_ratio, alignment_status
            ),
        }

    def _map_curriculum_to_activities(
        self,
        curriculum_metrics: dict[str, Any],
        knowledge_metrics: dict[str, Any],
        layer1_domains: dict[str, dict],
    ) -> dict[str, Any]:
        """
        Map Layer 0 curriculum elements to Layer 1 activity domains.

        This answers: "Which domains support which learning paths?"

        Shows how different activity types contribute to curriculum progress.
        """
        knowledge_by_domain = knowledge_metrics.get("knowledge_by_domain", {})
        curriculum_metrics.get("active_learning_paths", 0)

        # For each domain, estimate contribution to curriculum
        domain_curriculum_contributions = {}

        for domain_name, domain_metrics in layer1_domains.items():
            activity_count = 0

            if domain_name == Domain.TASKS.value:
                activity_count = domain_metrics.get("total_count", 0)
            elif domain_name == Domain.HABITS.value:
                activity_count = domain_metrics.get("total_active", 0)
            elif domain_name == Domain.EVENTS.value:
                activity_count = domain_metrics.get("total_count", 0)
            elif domain_name == Domain.CHOICES.value:
                activity_count = domain_metrics.get("total_choices", 0)

            # Simple contribution heuristic
            contribution_level = (
                "high" if activity_count >= 10 else "medium" if activity_count >= 5 else "low"
            )

            domain_curriculum_contributions[domain_name] = {
                "activity_count": activity_count,
                "contribution_level": contribution_level,
            }

        return {
            "knowledge_by_domain": knowledge_by_domain,
            "domain_contributions": domain_curriculum_contributions,
            "insight": "Activity patterns show learning is being applied across multiple domains",
        }

    # Helper methods for generating cross-layer insights

    def _generate_knowledge_activity_insight(
        self,
        avg_substance: float,
        substance_drivers: dict[str, dict[str, Any]],
        top_driver: str | None,
    ) -> str:
        """
        Generate insight about knowledge-activity correlation.

        Uses substance_drivers dict to show detailed breakdown of how different
        activity types contribute to knowledge embodiment.

        Each driver's figure is its SHARE of the total estimated contribution, so
        the parts read as percentages and sum to 100%. The raw
        ``contribution_estimate`` is ``activity_count * weight`` — an unbounded
        magnitude (20 active habits gives 2.0), which as a bare "%" would render
        "Habits: 200%".

        ``top_driver`` is None exactly when no driver contributed, so the share
        denominator below is non-zero on every path that reaches it.
        """
        from core.utils.sort_functions import get_contribution_estimate

        if not top_driver:
            return "No significant activity detected for knowledge embodiment"

        # Build detailed breakdown from substance_drivers
        total_contribution = sum(
            driver["contribution_estimate"] for driver in substance_drivers.values()
        )

        breakdown_parts = []
        for driver_type, driver in sorted(
            substance_drivers.items(), key=get_contribution_estimate, reverse=True
        ):
            contribution = driver["contribution_estimate"]
            if contribution > 0:
                percentage = contribution / total_contribution * 100
                breakdown_parts.append(f"{driver_type.title()}: {percentage:.0f}%")

        breakdown_text = ", ".join(breakdown_parts) if breakdown_parts else "no breakdown available"

        if avg_substance >= 0.7:
            return f"Excellent embodiment (avg: {avg_substance:.2f})! Primary drivers: {breakdown_text}"
        elif avg_substance >= 0.5:
            return f"Good progress (avg: {avg_substance:.2f}). Activity breakdown: {breakdown_text}. Focus more on {top_driver} to increase embodiment"
        else:
            return f"Low embodiment (avg: {avg_substance:.2f}). Current drivers: {breakdown_text}. Prioritize {top_driver} activities to make knowledge real"

    def _generate_journal_impact_insight(
        self, reflection_frequency: float, reflection_quality: str, metacognition_score: float
    ) -> str:
        """
        Generate insight about journal reflection impact.

        Incorporates metacognition_score to assess depth of self-awareness from journaling.
        """
        # Assess metacognition level
        meta_level = (
            "strong"
            if metacognition_score >= 0.7
            else "developing"
            if metacognition_score >= 0.4
            else "emerging"
        )

        if reflection_frequency >= 0.7:
            return f"High reflection frequency ({reflection_quality}, metacognition: {meta_level} at {metacognition_score:.2f}) is supporting growth. Your self-awareness is {'well-developed' if metacognition_score >= 0.7 else 'growing'}"
        elif reflection_frequency >= 0.3:
            return f"Regular reflection detected ({reflection_quality}, metacognition: {meta_level}). Increase frequency and depth for deeper insights (current meta-score: {metacognition_score:.2f})"
        else:
            return f"Low reflection activity (metacognition: {meta_level} at {metacognition_score:.2f}). Journaling can accelerate learning, alignment, and self-awareness"

    def _generate_learning_doing_insight(
        self, in_progress_steps: int, learning_activity_ratio: float, alignment_status: str
    ) -> str:
        """
        Generate insight about learning-doing alignment.

        Uses learning_activity_ratio to assess balance between theory and practice:
        - ~1.0: Balanced learning and application
        - >1.5: Theory-heavy (more learning than doing)
        - <0.7: Practice-heavy (more doing than structured learning)
        """
        if in_progress_steps == 0:
            return "No active learning paths. Consider starting a learning journey"

        # Assess learning-doing balance
        if learning_activity_ratio > 1.5:
            balance = "theory-heavy (more learning than practice)"
        elif learning_activity_ratio < 0.7:
            balance = "practice-heavy (more doing than structured learning)"
        else:
            balance = "well-balanced"

        if alignment_status == "high":
            return f"Great alignment! Activities match {in_progress_steps} active path steps. Learning-doing ratio: {learning_activity_ratio:.2f} ({balance})"
        elif alignment_status == "medium":
            return f"Moderate alignment with {in_progress_steps} path steps (ratio: {learning_activity_ratio:.2f}, {balance}). {'Apply knowledge more in practice' if learning_activity_ratio > 1.5 else 'Add structured learning to guide practice' if learning_activity_ratio < 0.7 else 'Increase application activities'}"
        else:
            return f"Low alignment. {in_progress_steps} path steps need more practical application (current ratio: {learning_activity_ratio:.2f}, {balance}). {'Balance theory with practice' if learning_activity_ratio > 1.5 else 'Add learning structure to guide your practice'}"

    # ========================================================================
    # TEXT GENERATION
    # ========================================================================

    def _generate_cross_layer_summary_text(
        self,
        rankings: list[dict],
        knowledge_metrics: dict[str, Any],
        journal_metrics: dict[str, Any],
        cross_layer_insights: dict[str, Any],
    ) -> str:
        """
        Generate human-readable summary including ALL layers.

        NEW in : Includes Layer 0 (knowledge), Layer 2 (journals),
        and cross-layer synthesis.
        """
        if not rankings:
            return "No activity detected across layers."

        # Layer 1 summary
        most_active = rankings[0]["domain"]
        summary = f"Most active domain: {most_active}. "

        # Layer 0 summary
        avg_substance = knowledge_metrics.get("avg_substance_score", 0.0)
        embodied = knowledge_metrics.get("embodied_knowledge", 0)
        summary += f"Knowledge embodiment: {int(avg_substance * 100)}% ({embodied} embodied). "

        # Layer 2 summary
        reflection_freq = journal_metrics.get("reflection_frequency", 0.0)
        entry_count = journal_metrics.get("total_entries", 0)
        summary += f"Reflection: {entry_count} entries ({round(reflection_freq, 1)}/day). "

        # Cross-layer insights
        knowledge_correlation = cross_layer_insights.get("knowledge_activity_correlation", {})
        top_driver = knowledge_correlation.get("top_substance_driver", "unknown")
        summary += f"Top substance driver: {top_driver}."

        return summary

    # ========================================================================
    # TEXT GENERATION (Layer 1 only - original methods)
    # ========================================================================

    def _generate_life_summary_text(self, rankings: list[dict], patterns: dict) -> str:
        """Generate human-readable life summary"""
        if not rankings:
            return "No activity detected across domains."

        most_active = rankings[0]["domain"]
        summary = f"Most active domain: {most_active}. "

        if patterns:
            summary += f"Detected {len(patterns)} cross-domain patterns. "

        return summary

    def _generate_monthly_review_text(
        self, rankings: list[dict], trends: dict, goal_progress: dict
    ) -> str:
        """
        Generate monthly review summary.

        Uses trends dict to show month-over-month changes in activity patterns.
        Trends typically contain direction indicators (improving/declining/stable)
        for various metrics.
        """
        summary = self._generate_life_summary_text(rankings, {})

        # Add trend insights if available
        if trends:
            trend_parts = []
            for metric, direction in trends.items():
                if isinstance(direction, str) and direction in ["improving", "declining", "stable"]:
                    trend_parts.append(f"{metric}: {direction}")

            if trend_parts:
                summary += f"Trends: {', '.join(trend_parts)}. "

        summary += f"Goal progress: {goal_progress['avg_progress']}%. "
        summary += f"On track: {goal_progress['on_track']}, At risk: {goal_progress['at_risk']}."
        return summary

    def _generate_quarterly_summary_text(self, rankings: list[dict], strategic: dict) -> str:
        """
        Generate quarterly summary.

        Uses rankings to show top-performing domains in the quarter,
        providing context for strategic metrics.
        """
        summary = ""

        # Add domain ranking context
        if rankings:
            top_domains = [r["domain"] for r in rankings[:3]]  # Top 3 domains
            summary += f"Top domains this quarter: {', '.join(top_domains)}. "

        summary += f"Goal achievement: {strategic['goal_achievement']}%. "
        summary += f"Habit consistency: {strategic['habit_consistency']}%. "
        summary += strategic["recommendation"]
        return summary

    def _generate_yearly_summary_text(
        self, rankings: list[dict], achievements: dict, opportunities: list[str]
    ) -> str:
        """
        Generate yearly summary.

        Uses rankings to show year-long domain activity patterns,
        highlighting areas of sustained focus and achievements.
        """
        summary = ""

        # Add year-long domain activity context
        if rankings:
            top_domains = [r["domain"] for r in rankings[:3]]  # Top 3 domains for the year
            summary += f"Year's focus areas: {', '.join(top_domains)}. "

        summary += f"Goals completed: {achievements['goals_completed']}. "
        summary += f"Habits established: {achievements['habits_established']}. "
        if opportunities:
            summary += f"Growth opportunities: {len(opportunities)}."
        return summary
