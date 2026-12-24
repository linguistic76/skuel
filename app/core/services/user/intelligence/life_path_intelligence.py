"""
Life Path Intelligence Mixin
=============================

Method 7 of UserContextIntelligence:
- calculate_life_path_alignment() - Multi-dimensional life path alignment scoring

**Philosophy:** "Everything flows toward the life path"

This module measures how well a user's daily activities, knowledge,
habits, goals, and principles align with their ultimate life path.
"""

from __future__ import annotations

from core.models.context_types import LifePathAlignment
from core.services.user.intelligence._base import IntelligenceMixinBase
from core.utils.result_simplified import Result
from core.utils.sort_functions import make_dict_score_getter


class LifePathIntelligenceMixin(IntelligenceMixinBase):
    """
    Mixin providing life path alignment methods.

    Requires self.context (RichUserContext — rich-only fields are needed).
    """

    # =========================================================================
    # METHOD 7: Life Path Alignment
    # =========================================================================

    async def calculate_life_path_alignment(
        self,
    ) -> Result[
        LifePathAlignment
    ]:  # skuel-lint: disable=SKUEL029 -- askesis_protocols protocol method + facade-delegated
        """
        Calculate comprehensive life path alignment.

        **Philosophy:** "Everything flows toward the life path"

        **Alignment Dimensions (5):**
        1. Knowledge Alignment (25%): Mastery of life path knowledge
        2. Activity Alignment (25%): Tasks/habits supporting life path
        3. Goal Alignment (20%): Active goals contributing to life path
        4. Principle Alignment (15%): Values supporting life path direction
        5. Momentum (15%): Recent activity trend toward life path

        **Use Cases:**
        - "Am I living in alignment with my life purpose?"
        - "Where am I drifting from my path?"
        - "What should I prioritize to get back on track?"

        Returns:
            Result containing LifePathAlignment with overall score, dimension scores, and insights
        """
        # Rich context is compile-time enforced via `context: RichUserContext`.
        # Check if user has a life path defined
        if not self.context.life_path_uid:
            return Result.ok(
                LifePathAlignment(
                    overall_score=0.0,
                    alignment_level="undefined",
                    knowledge_score=0.0,
                    activity_score=0.0,
                    goal_score=0.0,
                    principle_score=0.0,
                    momentum_score=0.0,
                    gaps=("No life path defined - consider defining your ultimate direction",),
                    recommendations=("Define your life path to enable alignment tracking",),
                )
            )

        # Calculate dimension scores
        knowledge_score = self._calculate_knowledge_alignment()
        activity_score = self._calculate_activity_alignment()
        goal_score = self._calculate_goal_alignment()
        principle_score = self._calculate_principle_alignment()
        momentum_score = self._calculate_momentum_score()

        # PS-engagement boost on activity/goal: spawned-from-engagement items are
        # taught movement on the life path, not native drift, so they earn extra
        # credit beyond native learning-goal linkage. Bonus is shared across
        # activity and goal dimensions because the spawn pool spans both.
        engagement_bonus = self._engagement_alignment_bonus()
        activity_score = min(1.0, activity_score * engagement_bonus)
        goal_score = min(1.0, goal_score * engagement_bonus)

        # Weighted average for overall score
        overall_score = (
            knowledge_score * 0.25
            + activity_score * 0.25
            + goal_score * 0.20
            + principle_score * 0.15
            + momentum_score * 0.15
        )

        # Determine alignment level
        alignment_level = self._determine_alignment_level(overall_score)

        # Generate insights
        strengths = self._identify_alignment_strengths(
            knowledge_score, activity_score, goal_score, principle_score, momentum_score
        )
        gaps = self._identify_alignment_gaps(
            knowledge_score, activity_score, goal_score, principle_score, momentum_score
        )
        recommendations = self._generate_alignment_recommendations(
            knowledge_score, activity_score, goal_score, principle_score, momentum_score
        )

        # Gather supporting data
        aligned_goals = self._get_life_path_aligned_goals()
        supporting_habits = self._get_life_path_supporting_habits()
        knowledge_gaps = self.context.get_life_path_gaps()

        # Calculate milestone progress
        milestones_total = len(self.context.life_path_milestones)
        milestones_completed = self._count_completed_milestones()

        return Result.ok(
            LifePathAlignment(
                overall_score=overall_score,
                alignment_level=alignment_level,
                knowledge_score=knowledge_score,
                activity_score=activity_score,
                goal_score=goal_score,
                principle_score=principle_score,
                momentum_score=momentum_score,
                strengths=tuple(strengths),
                gaps=tuple(gaps),
                recommendations=tuple(recommendations),
                life_path_uid=self.context.life_path_uid,
                life_path_milestones_completed=milestones_completed,
                life_path_milestones_total=milestones_total,
                aligned_goals=tuple(aligned_goals),
                supporting_habits=tuple(supporting_habits),
                knowledge_gaps=tuple(knowledge_gaps),
            )
        )

    def _calculate_knowledge_alignment(self) -> float:
        """
        Calculate knowledge alignment score (0.0-1.0).

        The mean mastery over the life path's knowledge (``life_path_knowledge_uids``),
        a Ku the user has not started counting 0. A life path whose steps compose no
        knowledge scores by the stored alignment score.
        """
        life_path_knowledge = self.context.life_path_knowledge_uids
        if not life_path_knowledge:
            return self.context.life_path_alignment_score

        total_mastery = sum(
            self.context.knowledge_mastery.get(ku_uid, 0.0) for ku_uid in life_path_knowledge
        )
        return total_mastery / len(life_path_knowledge)

    def _calculate_activity_alignment(self) -> float:
        """
        Calculate activity alignment score (0.0-1.0).

        Based on tasks and habits supporting life-path goals (``get_life_path_goal_uids``).
        """
        if not self.context.active_task_uids and not self.context.active_habit_uids:
            return 0.0

        aligned_activities = 0
        total_activities = len(self.context.active_task_uids) + len(self.context.active_habit_uids)
        life_path_goals = self.context.get_life_path_goal_uids()

        for task_uid in self.context.active_task_uids:
            for goal_uid in life_path_goals:
                if task_uid in self.context.get_tasks_for_goal(goal_uid):
                    aligned_activities += 1
                    break

        for habit_uid in self.context.active_habit_uids:
            for goal_uid in life_path_goals:
                if habit_uid in self.context.get_habits_for_goal(goal_uid):
                    aligned_activities += 1
                    break

        return aligned_activities / total_activities if total_activities > 0 else 0.0

    def _calculate_goal_alignment(self) -> float:
        """
        Calculate goal alignment score (0.0-1.0).

        Based on active goals serving the life path (``get_life_path_goal_uids``).
        """
        if not self.context.active_goal_uids:
            return 0.0

        aligned_count = len(self.context.get_life_path_goal_uids())
        total_goals = len(self.context.active_goal_uids)

        # Also consider goal progress
        total_progress = sum(self.context.goal_progress.values())
        avg_progress = (
            total_progress / len(self.context.goal_progress) if self.context.goal_progress else 0.0
        )

        # Combine alignment ratio with progress
        alignment_ratio = aligned_count / total_goals if total_goals > 0 else 0.0
        return (alignment_ratio * 0.7) + (avg_progress * 0.3)

    def _calculate_principle_alignment(self) -> float:
        """
        Calculate principle alignment score (0.0-1.0).

        Enhanced three-component calculation:
        1. Choice-principle alignment ratio (40%) - How many choices align with principles
        2. Principle alignment by domain (30%) - Domain-level principle alignment
        3. Principle integration score (30%) - Overall principle-choice integration

        Based on values supporting life path direction.
        """
        if not self.context.core_principle_uids:
            return 0.5  # Neutral if no principles defined

        scores: list[float] = []

        # Component 1: Choice-principle alignment (40% weight)
        total_decisions = (
            self.context.decisions_aligned_with_principles
            + self.context.decisions_against_principles
        )
        if total_decisions > 0:
            choice_alignment = self.context.decisions_aligned_with_principles / total_decisions
            scores.append(choice_alignment * 0.40)
        else:
            scores.append(0.20)  # Neutral contribution when no decision data

        # Component 2: Domain alignment (30% weight)
        if self.context.principle_alignment_by_domain:
            domain_avg = sum(self.context.principle_alignment_by_domain.values()) / len(
                self.context.principle_alignment_by_domain
            )
            scores.append(domain_avg * 0.30)
        else:
            scores.append(0.15)  # Neutral contribution when no domain data

        # Component 3: Principle integration score (30% weight)
        scores.append(self.context.get_principle_integration_score() * 0.30)

        return sum(scores)

    def _calculate_momentum_score(self) -> float:
        """
        Calculate momentum score (0.0-1.0).

        Four factors, each 0.0-1.0:

        - **Habits:** the share of the active habits on a streak of 3 or more. Only a
          learner with an active habit has it.
        - **Workload:** 0.75 with no load down to 0.25 at capacity. Every learner has it.
        - **At risk:** 1.0 less 0.2 for each habit needing reinforcement, never below 0.
          Only a learner with such a habit has it.
        - **Learning:** 0.2 for each recently mastered Ku, capped at 1.0.

        The score is the average of the first three, or the average of all four when
        that is the larger. So the learning factor counts when it is at or above the
        average of the others and is left out otherwise: mastering knowledge never
        lowers the score.
        """
        # Habits: streak health
        streak_ratio: float | None = None
        if self.context.active_habit_uids:
            maintained_habits = len(
                [
                    h
                    for h in self.context.active_habit_uids
                    if self.context.habit_streaks.get(h, 0) >= 3
                ]
            )
            streak_ratio = maintained_habits / len(self.context.active_habit_uids)

        # Workload: a lower load reads as more recently completed (0.25-0.75)
        workload_inverse = 1.0 - min(1.0, self.context.current_workload_score)
        workload_factor = workload_inverse * 0.5 + 0.25

        # Learning: new knowledge being acquired
        learning_momentum = min(1.0, len(self.context.recently_mastered_uids) * 0.2)

        # At risk: a negative indicator
        at_risk_penalty: float | None = None
        at_risk_habits = self.context.get_habits_needing_reinforcement()
        if at_risk_habits:
            at_risk_penalty = max(0.0, 1.0 - len(at_risk_habits) * 0.2)

        others = [
            factor
            for factor in (streak_ratio, workload_factor, at_risk_penalty)
            if factor is not None
        ]
        with_learning = [
            factor
            for factor in (streak_ratio, workload_factor, learning_momentum, at_risk_penalty)
            if factor is not None
        ]
        return max(sum(others) / len(others), sum(with_learning) / len(with_learning))

    def _determine_alignment_level(self, score: float) -> str:
        """Determine alignment level from score."""
        if score >= 0.9:
            return "flourishing"
        elif score >= 0.7:
            return "aligned"
        elif score >= 0.4:
            return "exploring"
        else:
            return "drifting"

    def _identify_alignment_strengths(
        self,
        knowledge: float,
        activity: float,
        goal: float,
        principle: float,
        momentum: float,
    ) -> list[str]:
        """Identify areas where alignment is strong."""
        strengths = []

        if knowledge >= 0.7:
            strengths.append("Strong knowledge foundation for life path")
        if activity >= 0.7:
            strengths.append("Daily activities well aligned with life purpose")
        if goal >= 0.7:
            strengths.append("Goals actively supporting life path direction")
        if principle >= 0.7:
            strengths.append("Values strongly guiding life path decisions")
        if momentum >= 0.7:
            strengths.append("Positive momentum toward life path goals")

        if not strengths:
            # Find the best dimension even if below 0.7
            scores = {
                "knowledge": knowledge,
                "activity": activity,
                "goal": goal,
                "principle": principle,
                "momentum": momentum,
            }
            score_getter = make_dict_score_getter(scores)
            best = max(scores, key=score_getter)
            strengths.append(f"Best alignment in {best} dimension ({scores[best]:.0%})")

        return strengths

    def _identify_alignment_gaps(
        self,
        knowledge: float,
        activity: float,
        goal: float,
        principle: float,
        momentum: float,
    ) -> list[str]:
        """Identify areas where alignment is lacking."""
        gaps = []

        if knowledge < 0.5:
            gaps.append("Knowledge gaps in life path areas")
        if activity < 0.5:
            gaps.append("Daily activities not aligned with life purpose")
        if goal < 0.5:
            gaps.append("Active goals not supporting life path")
        if principle < 0.5:
            gaps.append("Values not clearly guiding decisions")
        if momentum < 0.5:
            gaps.append("Losing momentum toward life path goals")

        return gaps

    def _generate_alignment_recommendations(
        self,
        knowledge: float,
        activity: float,
        goal: float,
        principle: float,
        momentum: float,
    ) -> list[str]:
        """Generate actionable recommendations to improve alignment."""
        recommendations = []

        # Knowledge recommendations
        if knowledge < 0.5:
            recommendations.append("Focus on learning life path prerequisites")
        elif knowledge < 0.7:
            recommendations.append("Deepen mastery in key life path knowledge areas")

        # Activity recommendations
        if activity < 0.5:
            recommendations.append("Align more daily tasks with life path goals")
        elif activity < 0.7:
            recommendations.append("Add habits that reinforce life path direction")

        # Goal recommendations
        if goal < 0.5:
            recommendations.append("Set more goals aligned with your life path")
        elif goal < 0.7:
            recommendations.append("Prioritize progress on life path goals")

        # Principle recommendations
        if principle < 0.5:
            recommendations.append("Clarify core principles guiding your life path")
        elif principle < 0.7:
            recommendations.append("Make more decisions aligned with your principles")

        # Momentum recommendations
        if momentum < 0.5:
            recommendations.append("Build consistent habits to maintain momentum")
            at_risk_habits = self.context.get_habits_needing_reinforcement()
            if at_risk_habits:
                recommendations.append(f"Address {len(at_risk_habits)} at-risk habits")

        # If doing well, encourage continuation
        if not recommendations:
            recommendations.append("Continue current trajectory - you're well aligned!")
            recommendations.append("Consider setting more ambitious life path milestones")

        return recommendations[:5]  # Limit to 5 recommendations

    def _get_life_path_aligned_goals(self) -> list[str]:
        """Get the active goals that serve the life path."""
        return self.context.get_life_path_goal_uids()

    def _get_life_path_supporting_habits(self) -> list[str]:
        """Get habits supporting life path goals."""
        supporting = []
        life_path_goals = self.context.get_life_path_goal_uids()
        for habit_uid in self.context.active_habit_uids:
            for goal_uid in life_path_goals:
                if habit_uid in self.context.get_habits_for_goal(goal_uid):
                    supporting.append(habit_uid)
                    break
        return supporting

    def _engagement_alignment_bonus(self) -> float:
        """Multiplier reflecting share of active activities/goals spawned by PS engagements.

        Returns a value in [1.0, 1.20]: 1.0 when no spawned items are active,
        scaling to 1.20 when 100% of active tasks/habits/goals were spawned from
        engagements. Abandoned engagements have their spawned items deleted per
        ADR-059, so their UIDs naturally don't appear in active_* sets.

        Applied to activity_score and goal_score by the caller — the spawn pool
        crosses both dimensions, so one shared multiplier is the honest reading.
        """
        spawned_index = self.context.spawned_uid_to_ps_uid
        if not spawned_index:
            return 1.0

        active_uids = (
            self.context.active_task_uids
            + self.context.active_habit_uids
            + self.context.active_goal_uids
        )
        total = len(active_uids)
        if total == 0:
            return 1.0

        spawned_count = sum(1 for uid in active_uids if uid in spawned_index)
        spawned_share = spawned_count / total
        return 1.0 + (spawned_share * 0.20)

    def _count_completed_milestones(self) -> int:
        """Count completed life path milestones.

        ``life_path_milestones`` is staged (no writer yet), so this counts 0 — see
        /docs/roadmap/life-path-milestones.md.
        """
        completed = 0
        for milestone_uid in self.context.life_path_milestones:
            # Check if milestone is in completed goals or mastered knowledge
            if (
                milestone_uid in self.context.mastered_knowledge_uids
                or self.context.goal_progress.get(milestone_uid, 0) >= 1.0
            ):
                completed += 1
        return completed


__all__ = ["LifePathIntelligenceMixin"]
