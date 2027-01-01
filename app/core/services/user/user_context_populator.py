"""
User Context Populator - Populate UserContext from Query Results
=================================================================

**EXTRACTED (December 2025):** From user_context_builder.py for separation of concerns.

This module contains:
- UserContextPopulator class for populating UserContext fields

Architecture:
- Pure population logic, no database queries or extraction
- Takes structured data and assigns to UserContext fields
- Used by UserContextBuilder after extraction
"""

from __future__ import annotations

from datetime import date, datetime, tzinfo
from typing import TYPE_CHECKING, Any, Final

from core.models.enums.entity_enums import EntityStatus
from core.models.enums.goal_enums import GoalType
from core.models.enums.principle_enums import PrincipleStrength
from core.models.enums.scheduling_enums import RecurrencePattern
from core.models.event.standing import event_missed, event_repeats
from core.models.goal.pace import goal_at_risk
from core.models.habit.adherence import (
    completion_days,
    habit_adherence,
    habit_at_risk,
    inception_day,
    last_kept_day,
    stamp_day,
)
from core.models.habit.occurrence import recurs_on
from core.models.pathways.enrollment import current_learning_path, enrollment_completed
from core.models.pathways.knowledge_standing import knowledge_standing, standing_row_by_ku
from core.models.principle.choice_outcomes import PrincipleChoiceOutcomes
from core.models.search.scoring import score_priority_level
from core.models.user import UserPreferences
from core.utils.logging import get_logger
from core.utils.neo4j_props import coerce_int
from core.utils.sort_functions import get_updated_timestamp
from core.utils.timestamp_helpers import EARLIEST_INSTANT, as_utc, day_named, instant_of, today_in
from core.utils.type_converters import finite_float
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from collections.abc import Iterable

    from core.models.habit.habit import Habit
    from core.models.ku.ku import Ku
    from core.models.principle.principle import Principle
    from core.models.task.task import Task
    from core.ports.query_types import (
        EnrollmentRow,
        EntitiesRich,
        EntryKnowledgeAppliedRow,
        EventStandingRow,
        GoalPaceRow,
        HabitAdherenceRow,
        KnowledgeEdgeRow,
        RichEntityItem,
    )
    from core.services.user import UserContext
    from core.services.user.user_context_extractor import GraphSourcedData

logger = get_logger(__name__)

# The ``entities`` section's kinds, as ``UserContext.entities_rich`` keys them.
_ENTITY_KEYS: Final = (
    "tasks",
    "goals",
    "habits",
    "events",
    "choices",
    "principles",
    "learning_paths",
    "path_steps",
)

# The recurrences that make a habit one of the day's (``daily_habits``) or one of
# the week's (``weekly_habits``); a habit of any other recurrence is in neither.
_DAILY_CADENCES: Final = frozenset(
    {RecurrencePattern.DAILY, RecurrencePattern.WEEKDAYS, RecurrencePattern.WEEKENDS}
)
_WEEKLY_CADENCES: Final = frozenset({RecurrencePattern.WEEKLY, RecurrencePattern.BIWEEKLY})


def habit_adherence_rates(rows: Iterable[HabitAdherenceRow]) -> dict[str, float]:
    """Each active habit's adherence, from the window's completions its statement projected.

    A habit with no rate yet (``habit_adherence`` returns None — nothing due in
    its span, or a frequency the window cannot hold) is left out: it has no
    measurement, so nothing averages or classifies it.
    """
    zone = current_zone()
    today = today_in(zone)
    rates: dict[str, float] = {}
    for row in rows:
        rate = habit_adherence(
            row["recurrence_pattern"],
            row["target_days_per_week"],
            completion_days(row["completion_stamps"], zone),
            started_on=inception_day(row["started_at"], row["created_at"], zone),
            ends_on=day_named(row["recurrence_end_date"], zone),
            today=today,
        )
        if rate is not None:
            rates[row["uid"]] = rate
    return rates


def habits_at_risk(rows: Iterable[HabitAdherenceRow], rates: dict[str, float]) -> list[str]:
    """The at-risk habits among the adherence rows — the one definition, ``habit_at_risk``.

    ``rates`` is :func:`habit_adherence_rates` over the same rows: a habit absent
    from it has no rate and is judged on lateness alone. Lateness is measured
    from the last day the habit was kept on its cadence (its window completions
    and its stored ``last_completed``).
    """
    zone = current_zone()
    today = today_in(zone)
    at_risk: list[str] = []
    for row in rows:
        pattern = row["recurrence_pattern"]
        if habit_at_risk(
            row["status"],
            pattern,
            row["target_days_per_week"],
            rate=rates.get(row["uid"]),
            last_kept_on=last_kept_day(
                pattern,
                completion_days(row["completion_stamps"], zone),
                last_completed_on=stamp_day(row["last_completed"], zone),
                today=today,
            ),
            started_on=inception_day(row["started_at"], row["created_at"], zone),
            ends_on=day_named(row["recurrence_end_date"], zone),
            today=today,
        ):
            at_risk.append(row["uid"])
    return at_risk


def habit_pending_on(row: HabitAdherenceRow, day: date, zone: tzinfo) -> bool:
    """Whether the habit recurs on ``day`` in ``zone`` and holds no completion on it.

    Recurring is the calendar's own day test (``recurs_on``), from the habit's
    pattern, its inception and the last day of its schedule. Done is a completion
    among the row's stamps that fell on ``day``. The stamps cover the trailing
    adherence window, which ends with today: the answer is whole for a day inside it.
    """
    return recurs_on(
        row["recurrence_pattern"],
        began_on=inception_day(row["started_at"], row["created_at"], zone),
        ends_on=day_named(row["recurrence_end_date"], zone),
        day=day,
    ) and day not in completion_days(row["completion_stamps"], zone)


class UserContextPopulator:
    """
    Populate UserContext from query results.

    This class handles the final step of context building:
    assigning extracted data to UserContext fields.

    All methods are pure (no side effects beyond context mutation).
    """

    def populate_standard_fields(self, context: UserContext, uids_data: dict[str, Any]) -> None:
        """
        Populate standard context fields (UIDs, relationships) from MEGA-QUERY results.

        Args:
            context: UserContext to populate
            uids_data: The "uids" section from MEGA-QUERY results
        """
        # Tasks
        context.active_task_uids = uids_data.get("active_task_uids", [])
        context.completed_task_uids = set(uids_data.get("completed_task_uids", []))
        context.overdue_task_uids = uids_data.get("overdue_task_uids", [])
        context.today_task_uids = uids_data.get("today_task_uids", [])
        context.this_week_task_uids = uids_data.get("this_week_task_uids", [])

        # Goals
        context.active_goal_uids = [uid for uid in uids_data.get("active_goal_uids", []) if uid]
        context.completed_goal_uids = set(
            uid for uid in uids_data.get("completed_goal_uids", []) if uid
        )
        goal_rows: list[GoalPaceRow] = [
            item
            for item in uids_data.get("goal_progress", [])
            if item and item.get("uid") is not None
        ]
        context.goal_progress = {row["uid"]: row["progress"] for row in goal_rows}
        self.populate_goal_pace(context, goal_rows)

        # Habits
        context.active_habit_uids = [uid for uid in uids_data.get("active_habit_uids", []) if uid]
        habit_metadata = uids_data.get("habit_metadata", [])
        context.habit_streaks = {
            item["uid"]: item["streak"]
            for item in habit_metadata
            if item and item.get("uid") is not None
        }
        # Derived here, never read off the node (habit_adherence). An empty
        # ``uids`` section is the unknown-user sentinel; any other must carry the
        # adherence rows — a missing key is a statement or fake out of shape, and
        # raises rather than reading every habit as 0.0.
        habit_rows: list[HabitAdherenceRow] = uids_data["habit_adherence"] if uids_data else []
        context.habit_completion_rates = habit_adherence_rates(habit_rows)
        self.populate_habit_kinds(context, habit_rows)

        self.populate_focus(context, uids_data.get("focus_uids", []))

        # Knowledge - one row per edge the user holds to a Ku. Mastered and in
        # progress are the edge (knowledge_standing); the score, the date and the
        # confidence say how well, each read off the Ku's one standing row.
        knowledge_edge_rows: list[KnowledgeEdgeRow] = [
            item
            for item in uids_data.get("knowledge_mastery", [])
            if item and item.get("uid") is not None
        ]
        standing = knowledge_standing((row["uid"], row["edge"]) for row in knowledge_edge_rows)
        context.mastered_knowledge_uids = standing.mastered
        context.in_progress_knowledge_uids = standing.in_progress
        standing_rows = standing_row_by_ku(knowledge_edge_rows)
        context.knowledge_mastery = {uid: row["score"] for uid, row in standing_rows.items()}
        context.mastery_timestamps = {
            uid: row["mastered_at"] for uid, row in standing_rows.items() if row.get("mastered_at")
        }
        context.mastery_confidence_scores = {
            uid: row["confidence"]
            for uid, row in standing_rows.items()
            if row.get("confidence") is not None
        }

        # KU Tracking - view counts, recently viewed, marked as read (MVP - Phase B)
        ku_view_data = uids_data.get("ku_view_data", [])
        context.ku_view_counts = {
            item["uid"]: item["view_count"]
            for item in ku_view_data
            if item and item.get("uid") is not None
        }
        # Recently viewed KUs - sort by last_viewed_at descending, take last 10
        viewed_with_timestamps = [
            (item["uid"], item["last_viewed_at"])
            for item in ku_view_data
            if item and item.get("uid") is not None and item.get("last_viewed_at") is not None
        ]

        zone = current_zone()

        def by_timestamp(item: tuple[str, object]) -> datetime:
            return instant_of(item[1], zone) or EARLIEST_INSTANT

        viewed_with_timestamps.sort(key=by_timestamp, reverse=True)
        context.recently_viewed_ku_uids = [uid for uid, _ in viewed_with_timestamps[:10]]

        # Marked as read KUs
        context.ku_marked_as_read_uids = set(
            uid for uid in uids_data.get("ku_marked_as_read_uids", []) if uid
        )

        # Bookmarked KUs
        context.ku_bookmarked_uids = set(
            uid for uid in uids_data.get("ku_bookmarked_uids", []) if uid
        )

        # KU time spent (from view data)
        context.ku_time_spent_seconds = {
            item["uid"]: item.get("time_spent_seconds", 0)
            for item in ku_view_data
            if item and item.get("uid") is not None
        }

        # Learning Paths
        context.enrolled_path_uids = uids_data.get("enrolled_path_uids", [])

        # Events
        context.upcoming_event_uids = uids_data.get("upcoming_event_uids", [])
        context.today_event_uids = uids_data.get("today_event_uids", [])
        self.populate_event_standing(context, uids_data.get("event_standing", []))

        # Principles
        context.core_principle_uids = [
            uid for uid in uids_data.get("core_principle_uids", []) if uid
        ]

        # Choices
        context.pending_choice_uids = [
            uid for uid in uids_data.get("pending_choice_uids", []) if uid
        ]
        context.resolved_choice_uids = {
            uid for uid in uids_data.get("resolved_choice_uids", []) if uid
        }

    def populate_entities_rich(self, context: UserContext, entities_data: dict[str, Any]) -> None:
        """
        Populate activity domain entities from MEGA-QUERY 'entities' section.

        One field holds every kind, keyed as ``EntitiesRich`` keys them. Every item is
        ``{"entity": <the node read as its model>, "graph_context": {...}}``; the
        executor read each node (``read_rich_context_nodes``). Status is on every
        entity — consumers filter as needed.

        Three fields are read off the entities here: the goal kinds (``goal_type``),
        ``principle_priorities`` (each principle's ``strength`` as
        ``PrincipleStrength.importance()``; an unset strength reads as MODERATE) and
        ``task_priorities`` (each open task's ``priority`` as
        ``score_priority_level`` numbers it; a task that states none reads as MEDIUM).
        The rich build's task rows hold the open tasks whatever their dates, so
        a uid in ``active_task_uids`` has a number.

        Args:
            context: UserContext to populate
            entities_data: The "entities" section from MEGA-QUERY results
        """
        entities: EntitiesRich = {}
        for key in _ENTITY_KEYS:
            if key in entities_data:
                entities[key] = entities_data[key]
        context.entities_rich = entities
        self.populate_goal_kinds(
            context,
            {item["entity"].uid: item["entity"].goal_type for item in entities.get("goals", [])},
        )
        context.principle_priorities = {
            item["entity"].uid: PrincipleStrength.from_value(item["entity"].strength).importance()
            for item in entities.get("principles", [])
        }
        open_task_uids = set(context.active_task_uids)
        context.task_priorities = {
            item["entity"].uid: score_priority_level(item["entity"].priority).normalized
            for item in entities.get("tasks", [])
            if item["entity"].uid in open_task_uids
        }

    def populate_goal_pace(self, context: UserContext, rows: Iterable[GoalPaceRow]) -> None:
        """
        Write ``goal_deadlines`` and ``at_risk_goals`` for the active goals.

        An active goal with a target date has a deadline. It is at risk when its
        progress is under the share of its time already used, or the date has
        passed (``core.models.goal.pace.goal_at_risk``), as of today in the current
        zone. A progress that is not a finite number is no progress, as the Goal
        model reads it. Both keep the order of ``active_goal_uids``.

        Args:
            context: UserContext whose ``active_goal_uids`` are already populated
            rows: One row per goal the user owns, as both builds read them (an
                active goal with no row joins neither field)
        """
        zone = current_zone()
        today = today_in(zone)
        row_by_uid = {row["uid"]: row for row in rows}
        deadlines: dict[str, date] = {}
        at_risk: list[str] = []
        for goal_uid in context.active_goal_uids:
            row = row_by_uid.get(goal_uid)
            if row is None:
                continue
            target_date = day_named(row["target_date"], zone)
            if target_date is None:
                continue
            deadlines[goal_uid] = target_date
            start_date = day_named(row["start_date"], zone)
            progress = finite_float(row["progress"]) or 0.0
            if goal_at_risk(progress, start_date, target_date, today):
                at_risk.append(goal_uid)
        context.goal_deadlines = deadlines
        context.at_risk_goals = at_risk

    def populate_goal_kinds(
        self, context: UserContext, goal_types: dict[str, GoalType | None]
    ) -> None:
        """
        Sort the active goals into ``learning_goals`` / ``outcome_goals`` / ``process_goals``.

        Args:
            context: UserContext whose ``active_goal_uids`` are already populated
            goal_types: goal uid -> its stored ``goal_type`` (absent or another kind
                joins none of the three)
        """
        kinds: dict[str, list[str]] = {
            GoalType.LEARNING: [],
            GoalType.OUTCOME: [],
            GoalType.PROCESS: [],
        }
        for goal_uid in context.active_goal_uids:
            kind = goal_types.get(goal_uid)
            if kind in kinds:
                kinds[kind].append(goal_uid)
        context.learning_goals = kinds[GoalType.LEARNING]
        context.outcome_goals = kinds[GoalType.OUTCOME]
        context.process_goals = kinds[GoalType.PROCESS]

    def populate_habit_kinds(self, context: UserContext, rows: Iterable[HabitAdherenceRow]) -> None:
        """
        Sort the active habits into ``daily_habits`` / ``weekly_habits`` / ``keystone_habits``,
        and the daily ones still to do today into ``pending_daily_habits``.

        A habit recurring daily, on weekdays or on weekends is daily; one recurring
        weekly or every two weeks is weekly; any other recurrence, or none, joins
        neither. A habit marked as an identity habit is keystone, whatever its
        recurrence. A daily habit is pending when it recurs today, in the current
        zone, and is not done today (``habit_pending_on``). Each list keeps the
        order of ``active_habit_uids``.

        Args:
            context: UserContext whose ``active_habit_uids`` are already populated
            rows: One row per active habit, as both builds read them (an active
                habit with no row joins no list)
        """
        zone = current_zone()
        today = today_in(zone)
        row_by_uid = {row["uid"]: row for row in rows}
        daily: list[str] = []
        pending: list[str] = []
        weekly: list[str] = []
        keystone: list[str] = []
        for habit_uid in context.active_habit_uids:
            row = row_by_uid.get(habit_uid)
            if row is None:
                continue
            if row["recurrence_pattern"] in _DAILY_CADENCES:
                daily.append(habit_uid)
                if habit_pending_on(row, today, zone):
                    pending.append(habit_uid)
            elif row["recurrence_pattern"] in _WEEKLY_CADENCES:
                weekly.append(habit_uid)
            if row["is_identity_habit"] is True:
                keystone.append(habit_uid)
        context.daily_habits = daily
        context.pending_daily_habits = pending
        context.weekly_habits = weekly
        context.keystone_habits = keystone

    def populate_event_standing(
        self, context: UserContext, rows: Iterable[EventStandingRow]
    ) -> None:
        """
        Write ``completed_event_uids``, ``missed_event_uids`` and ``recurring_event_uids``.

        Completed is every event whose status is completed, whatever its date. Missed
        is every event dated in the seven days before today, in the current zone, that
        is neither completed nor cancelled (``core.models.event.standing.event_missed``).
        Recurring is the events of ``upcoming_event_uids`` that repeat
        (``event_repeats``), in its order: a part of that list, never an event outside it.

        Args:
            context: UserContext whose ``upcoming_event_uids`` are already populated
            rows: One row per event the user owns, as both builds read them (an
                upcoming event with no row is not recurring)
        """
        zone = current_zone()
        today = today_in(zone)
        row_by_uid = {row["uid"]: row for row in rows}
        context.completed_event_uids = {
            uid for uid, row in row_by_uid.items() if row["status"] == EntityStatus.COMPLETED.value
        }
        context.missed_event_uids = {
            uid
            for uid, row in row_by_uid.items()
            if event_missed(day_named(row["event_date"], zone), row["status"], today)
        }
        context.recurring_event_uids = [
            uid
            for uid in context.upcoming_event_uids
            if uid in row_by_uid and event_repeats(row_by_uid[uid]["recurrence_pattern"])
        ]

    def populate_path_standing(
        self, context: UserContext, enrollments: Iterable[EnrollmentRow]
    ) -> None:
        """
        Write ``completed_path_uids`` and ``current_learning_path_uid``.

        Completed is every enrollment whose status is completed
        (``core.models.pathways.enrollment.enrollment_completed``). The current path is
        the enrolled, uncompleted path holding the step most recently put in progress;
        with none, the most recently enrolled (``current_learning_path``).

        Args:
            context: UserContext whose ``current_path_steps`` are already populated
            enrollments: One row per path the user is enrolled in, as both builds read them
        """
        rows = list(enrollments)
        context.completed_path_uids = {
            row["uid"] for row in rows if enrollment_completed(row["status"])
        }
        context.current_learning_path_uid = current_learning_path(
            rows, context.current_path_steps, current_zone()
        )

    def populate_recently_mastered(self, context: UserContext, window_start: datetime) -> None:
        """
        Write ``recently_mastered_uids``: the knowledge mastered inside the window.

        A member of ``mastered_knowledge_uids``, as the context holds it, whose
        ``mastery_timestamps`` entry is at or after ``window_start``. Mastered knowledge
        with no stamp is not in it.

        Args:
            context: UserContext whose mastered knowledge and mastery stamps are populated
            window_start: The instant the rich build's window opens
        """
        zone = current_zone()
        window_opens = as_utc(window_start)
        recently_mastered: set[str] = set()
        for uid in context.mastered_knowledge_uids:
            mastered = instant_of(context.mastery_timestamps.get(uid), zone)
            if mastered is not None and mastered >= window_opens:
                recently_mastered.add(uid)
        context.recently_mastered_uids = recently_mastered

    def populate_curriculum_rich(self, context: UserContext, rich_data: dict[str, Any]) -> None:
        """
        Populate curriculum domain rich fields (KU, LP, PS) from MEGA-QUERY 'rich' section.

        Curriculum domains have different ownership and shape from activity domains;
        they remain in their own fields separate from entities_rich.

        Args:
            context: UserContext to populate
            rich_data: The "rich" section from MEGA-QUERY results (curriculum only)
        """
        # Knowledge rich data (convert list to dict keyed by uid)
        context.knowledge_units_rich = {
            item["uid"]: {"ku": item["ku"], "graph_context": item["graph_context"]}
            for item in rich_data.get("knowledge", [])
        }

        # Learning paths and steps rich data
        context.enrolled_paths_rich = rich_data.get("learning_paths", [])
        context.active_path_steps_rich = rich_data.get("path_steps", [])

    def populate_ku_window_entities(
        self,
        context: UserContext,
        uids_data: dict[str, Any],
        rich_data: dict[str, Any],
        window_start: datetime,
    ) -> None:
        """
        Populate entities_rich['ku'] with KUs engaged in the activity window.

        Derives from already-fetched data — no additional query needed:
          - context.mastery_timestamps: KUs mastered with timestamps
          - uids_data["ku_view_data"]: KUs viewed with last_viewed_at
          - rich_data["knowledge"]: each Ku the knowledge statement read, as its model

        Only a Ku the knowledge statement read is listed: a viewed node with no
        knowledge row (a viewed path step) is no Ku item.

        Shape: [{"entity": Ku, "graph_context": {interaction_type, score, ...}}]
        """
        ku_by_uid: dict[str, Ku] = {
            item["uid"]: item["ku"] for item in rich_data.get("knowledge", [])
        }

        ku_entities: list[RichEntityItem[Ku]] = []
        engaged_uids: set[str] = set()
        zone = current_zone()
        window_opens = as_utc(window_start)

        # Mastered in window
        for uid, mastered_at in context.mastery_timestamps.items():
            ku = ku_by_uid.get(uid)
            if ku is None or not mastered_at or uid in engaged_uids:
                continue
            mastered = instant_of(mastered_at, zone)
            if mastered is None or mastered < window_opens:
                continue
            ku_entities.append(
                {
                    "entity": ku,
                    "graph_context": {
                        "interaction_type": "mastered",
                        "mastered_at": mastered_at,
                        "score": context.knowledge_mastery.get(uid, 1.0),
                    },
                }
            )
            engaged_uids.add(uid)

        # Viewed in window (exclude already mastered)
        for view_item in uids_data.get("ku_view_data", []):
            uid = view_item.get("uid")
            last_viewed_at = view_item.get("last_viewed_at")
            ku = ku_by_uid.get(uid) if uid else None
            if ku is None or not last_viewed_at or uid in engaged_uids:
                continue
            viewed = instant_of(last_viewed_at, zone)
            if viewed is None or viewed < window_opens:
                continue
            ku_entities.append(
                {
                    "entity": ku,
                    "graph_context": {
                        "interaction_type": "viewed",
                        "last_viewed_at": last_viewed_at,
                        "view_count": view_item.get("view_count", 1),
                        "score": context.knowledge_mastery.get(uid, 0.0),
                    },
                }
            )
            engaged_uids.add(uid)

        context.entities_rich["ku"] = ku_entities

    def populate_graph_sourced_fields(
        self, context: UserContext, graph_data: GraphSourcedData
    ) -> None:
        """
        Populate graph-sourced relationship fields from extracted data.

        Args:
            context: UserContext to populate
            graph_data: GraphSourcedData from UserContextExtractor
        """
        # Task relationships
        context.task_dependencies = graph_data.tasks.dependencies
        context.task_blockers = graph_data.tasks.blockers
        context.task_knowledge_applied = graph_data.tasks.knowledge_applied

        # Goal relationships
        context.goal_knowledge_required = graph_data.goals.knowledge_required
        context.goal_knowledge_mastered = graph_data.goals.knowledge_mastered
        context.goal_completion_from_graph = graph_data.goals.completion_from_graph

        # Habit relationships
        context.habit_knowledge_applied = graph_data.habits.knowledge_applied
        context.habit_prerequisites = graph_data.habits.prerequisites

        # Event relationships
        context.event_knowledge_applied = graph_data.events.knowledge_applied
        context.events_by_habit = graph_data.events.by_habit

        # Choice relationships
        context.choice_knowledge_informed = graph_data.choices.knowledge_informed

        # Principle relationships
        context.principle_knowledge_grounded = graph_data.principles.knowledge_grounded
        context.principle_supported_goals = graph_data.principles.supported_goals
        context.principles_by_goal = graph_data.principles.by_goal
        context.principles_by_task = graph_data.principles.by_task
        context.principles_by_habit = graph_data.principles.by_habit

        # Knowledge relationships
        context.ready_to_learn_uids = graph_data.knowledge.ready_to_learn_uids
        context.ku_prerequisites = graph_data.knowledge.ku_prerequisites

    def populate_entry_knowledge_applied(
        self, context: UserContext, raw: list[EntryKnowledgeAppliedRow] | None
    ) -> None:
        """
        Populate entry→Ku applied-knowledge map from the applied-knowledge rows.

        Source edges are ``(UserEntry)-[:APPLIES_KNOWLEDGE]->(Ku)``, written by
        the EXTRACT_ACTIVITIES pipeline (ADR-069). Consumed by the substance
        "entries" channel and the ZPD entry_application signal.

        Args:
            context: UserContext to populate
            raw: Rows of ``ENTRY_KNOWLEDGE_APPLIED_QUERY``
                 (``UserContextQueryOperations.fetch_entry_knowledge_applied``)
        """
        if not raw:
            return
        applied: dict[str, list[str]] = {}
        for item in raw:
            if not isinstance(item, dict):
                continue
            entry_uid = item.get("uid")
            ku_uids = [uid for uid in (item.get("ku_uids") or []) if uid]
            if entry_uid and ku_uids:
                # Preserve order, drop duplicates (PathStep rollup can repeat Kus)
                applied[entry_uid] = list(dict.fromkeys(ku_uids))
        context.entry_knowledge_applied = applied

    def populate_focus(self, context: UserContext, focus_uids: list[str]) -> None:
        """Write the task and the goal the user focuses on, from what their focus edges reach.

        A focus is read only among the uids the context already lists: a task the
        user holds open, a goal they hold active. A focus edge onto anything else —
        a task since completed, cancelled or paused, a goal since achieved or paused —
        reads as no focus, whichever write changed the status, and reads as the focus
        again if the thing returns to the list. The same membership tells the task's
        edge from the goal's.

        Called after the active task and goal lists are written.
        """
        open_tasks = set(context.active_task_uids)
        active_goals = set(context.active_goal_uids)
        context.current_task_focus = next((uid for uid in focus_uids if uid in open_tasks), None)
        context.primary_goal_focus = next((uid for uid in focus_uids if uid in active_goals), None)

    def populate_from_consolidated_data(self, context: UserContext, data: dict[str, Any]) -> None:
        """
        Populate UserContext from consolidated query results (standard path).

        This is the simpler path that populates UIDs only, without rich data.

        Args:
            context: UserContext to populate
            data: Consolidated data from execute_consolidated_query()
        """
        # Tasks
        tasks_data = data.get("tasks", {})
        context.active_task_uids = tasks_data.get("active_uids", [])
        context.completed_task_uids = tasks_data.get("completed_uids", set())
        context.overdue_task_uids = tasks_data.get("overdue_uids", [])
        context.today_task_uids = tasks_data.get("today_uids", [])
        context.this_week_task_uids = tasks_data.get("this_week_uids", [])

        # Habits
        habits_data = data.get("habits", {})
        context.active_habit_uids = habits_data.get("active_uids", [])
        context.habit_streaks = habits_data.get("habit_streaks", {})
        context.habit_completion_rates = habit_adherence_rates(habits_data["adherence"])
        self.populate_habit_kinds(context, habits_data["adherence"])

        # Goals
        goals_data = data.get("goals", {})
        context.active_goal_uids = goals_data.get("active_uids", [])
        context.completed_goal_uids = goals_data.get("completed_uids", set())
        context.goal_progress = goals_data.get("goal_progress", {})
        self.populate_goal_kinds(context, goals_data.get("goal_types", {}))
        self.populate_goal_pace(context, goals_data.get("pace", []))
        self.populate_focus(context, data.get("focus_uids", []))

        # Knowledge
        knowledge_data = data.get("knowledge", {})
        # Mastered and in progress are the edge at this depth too; the score map
        # holds the mastered Kus' scores.
        standing = knowledge_standing(knowledge_data.get("knowledge_edges", []))
        context.mastered_knowledge_uids = standing.mastered
        context.in_progress_knowledge_uids = standing.in_progress
        context.enrolled_path_uids = knowledge_data.get("enrolled_path_uids", [])
        context.knowledge_mastery = knowledge_data.get("knowledge_mastery", {})
        context.ku_view_counts = knowledge_data.get("ku_view_counts", {})
        context.recently_viewed_ku_uids = knowledge_data.get("recently_viewed_ku_uids", [])
        context.ku_marked_as_read_uids = knowledge_data.get("ku_marked_as_read_uids", set())
        context.ku_bookmarked_uids = knowledge_data.get("ku_bookmarked_uids", set())
        context.ku_time_spent_seconds = knowledge_data.get("ku_time_spent_seconds", {})

        # Events
        events_data = data.get("events", {})
        context.upcoming_event_uids = events_data.get("upcoming_uids", [])
        context.today_event_uids = events_data.get("today_uids", [])
        self.populate_event_standing(context, events_data.get("standing", []))

        # Principles (active) — drive daily alignment decisions
        principles_data = data.get("principles", {})
        context.core_principle_uids = [uid for uid in principles_data.get("core_uids", []) if uid]

        # Choices (pending) — block forward motion until resolved
        choices_data = data.get("choices", {})
        context.pending_choice_uids = [uid for uid in choices_data.get("pending_uids", []) if uid]
        context.resolved_choice_uids = set(choices_data.get("resolved_uids", ()))

        # Organizers (emergent MOCs — owned entities with ORGANIZES edges)
        mocs_data = data.get("mocs", {})
        context.active_moc_uids = mocs_data.get("active_uids", [])
        context.recently_viewed_moc_uids = mocs_data.get("recently_viewed_uids", [])

        # Activity report (latest)
        self.populate_activity_report(context, data.get("activity_report"))

    def populate_user_preferences(self, context: UserContext, preferences: UserPreferences) -> None:
        """
        Populate user preference fields from the parsed ``User.preferences`` model.

        The :User node stores preferences as a JSON-string blob (the
        ``preferences`` property, written by ``to_neo4j_node`` and ``to_neo4j_patch``), and
        ``from_neo4j_node`` is the ONE parser of that blob — so the builder
        hands the already-parsed ``UserPreferences`` here.

        NOT populated from preferences (context defaults stand):
        - ``preferred_personality`` / ``preferred_tone`` /
          ``preferred_guidance`` — not ``UserPreferences`` fields, written
          nowhere and read by no production code (staged:
          /docs/roadmap/staged-context-fields.md).

        Args:
            context: UserContext to populate
            preferences: Parsed ``User.preferences`` (authoritative source)
        """
        context.learning_level = preferences.learning_level
        context.preferred_time = preferences.preferred_time_of_day

        try:
            context.available_minutes_daily = int(preferences.available_minutes_daily)
        except TypeError, ValueError:
            logger.debug(
                f"Invalid available_minutes_daily value: {preferences.available_minutes_daily!r}"
            )

    def populate_life_path(self, context: UserContext, life_path_data: dict[str, Any]) -> None:
        """
        Populate life path fields from MEGA-QUERY life_path section.

        Args:
            context: UserContext to populate
            life_path_data: The "life_path" section from MEGA-QUERY results
        """
        if not life_path_data:
            return

        # Life path UID
        if life_path_uid := life_path_data.get("uid"):
            context.life_path_uid = life_path_uid

        # Alignment score
        if alignment_score := life_path_data.get("alignment_score"):
            context.life_path_alignment_score = float(alignment_score)

    def populate_life_path_knowledge(
        self,
        context: UserContext,
        # boundary: the merged map's "rich" section — the tier-C ruling on
        # execute_mega_query's return (see merge_partial_context)
        rich_data: dict[str, Any],
    ) -> None:
        """
        Populate the life path's knowledge, its prerequisites and the goals that serve it.

        Args:
            context: UserContext to populate
            rich_data: The "rich" section, carrying the life-path knowledge statement's
                ``life_path_knowledge`` (``{uid, prerequisite_uids}`` per Ku) and
                ``life_path_goal_uids``
        """
        context.life_path_prerequisites = {
            item["uid"]: set(item.get("prerequisite_uids") or [])
            for item in rich_data.get("life_path_knowledge") or []
        }
        context.life_path_knowledge_uids = set(context.life_path_prerequisites)
        context.life_path_goal_uids = set(rich_data.get("life_path_goal_uids") or [])

    def populate_group_awareness(self, context: UserContext, data: dict[str, Any]) -> None:
        """Populate group membership and ownership fields.

        data: dict from UserContextQueryExecutor.fetch_user_groups() with keys
        user_groups and teacher_groups.
        """
        context.user_groups = list(data.get("user_groups") or [])
        context.teacher_groups = list(data.get("teacher_groups") or [])

    def populate_activity_report(self, context: UserContext, record: dict[str, Any] | None) -> None:
        """Populate latest activity report reference fields.

        record: single dict from MEGA-QUERY activity_report key, or None if
        user has no activity reports yet. None → all fields remain None.
        """
        if not record or not record.get("uid"):
            return
        context.latest_activity_report_uid = record["uid"]
        context.latest_activity_report_period = record.get("period")
        context.latest_activity_report_generated_at = instant_of(
            record.get("period_end"), current_zone()
        )
        context.latest_activity_report_content = record.get("content")
        context.latest_activity_report_user_annotation = record.get("user_annotation")

    def populate_submission_stats(self, context: UserContext, stats: dict[str, Any] | None) -> None:
        """Populate submission & feedback awareness fields from the submission_stats map.

        stats: the map ``SUBMISSION_STATS_QUERY`` returns
        (``UserContextQueryOperations.fetch_submission_stats``), or empty / None
        if no data → all fields remain at defaults (0 / None / []).
        """
        if not stats:
            return
        context.total_submission_count = int(stats.get("total_submission_count", 0))
        context.submissions_in_window = int(stats.get("submissions_in_window", 0))
        context.last_submission_date = instant_of(stats.get("last_submission_date"), current_zone())
        context.feedback_received_count = int(stats.get("feedback_received_count", 0))
        context.feedback_in_window = int(stats.get("feedback_in_window", 0))
        context.pending_feedback_count = int(stats.get("pending_feedback_count", 0))
        context.assigned_exercise_count = int(stats.get("assigned_exercise_count", 0))
        context.completed_exercise_count = int(stats.get("completed_exercise_count", 0))
        raw_exercises = stats.get("unsubmitted_exercises", [])
        context.unsubmitted_exercises = [
            {
                "uid": ex["uid"],
                "title": ex.get("title", "Untitled Exercise"),
                "due_date": str(ex["due_date"]) if ex.get("due_date") else None,
            }
            for ex in raw_exercises
            if ex and ex.get("uid")
        ]
        raw_revisions = stats.get("pending_revised_exercises", [])
        context.pending_revised_exercises = [
            {
                "uid": rev["uid"],
                "title": rev.get("title", "Revision"),
                "instructions": rev.get("instructions"),
                "original_exercise_uid": rev.get("original_exercise_uid"),
                "report_uid": rev.get("report_uid"),
                "revision_number": rev.get("revision_number", 1),
                "created_at": str(rev["created_at"]) if rev.get("created_at") else None,
            }
            for rev in raw_revisions
            if rev and rev.get("uid")
        ]

    def populate_cross_domain_insights(
        self, context: UserContext, insights_raw: list[dict[str, Any]] | None
    ) -> None:
        """Populate cross_domain_insights from MEGA-QUERY active_insights_raw key.

        insights_raw: list of active insight dicts (up to 10), or None/empty.
        Sorts by confidence descending; top 5 become top_insights.

        See: /docs/architecture/UNIFIED_USER_ARCHITECTURE.md
        """
        if not insights_raw:
            context.cross_domain_insights = {"active_count": 0, "top_insights": []}
            return

        def by_confidence(x: dict[str, Any]) -> float:
            return float(x.get("confidence", 0.0))

        sorted_insights: list[dict[str, Any]] = sorted(
            insights_raw, key=by_confidence, reverse=True
        )[:5]
        context.cross_domain_insights = {
            "active_count": len(insights_raw),
            "top_insights": sorted_insights,  # type: ignore[typeddict-item]  # raw dicts match CrossDomainInsightItem shape
        }

    def populate_moc_fields(self, context: UserContext, uids_data: dict[str, Any]) -> None:
        """
        Populate organizer (emergent MOC) fields from MEGA-QUERY uids section.

        Args:
            context: UserContext to populate
            uids_data: The "uids" section from MEGA-QUERY results
        """
        # Owned entities with outgoing ORGANIZES edges
        context.active_moc_uids = [uid for uid in uids_data.get("active_moc_uids", []) if uid]

        # Most recently updated organizers (by updated_at)
        moc_metadata = uids_data.get("moc_metadata", [])
        context.recently_viewed_moc_uids = [
            item["uid"]
            for item in sorted(
                [i for i in moc_metadata if i and i.get("uid")],
                key=get_updated_timestamp,
                reverse=True,
            )[:10]
        ]

    def populate_progress_metrics(
        self, context: UserContext, progress_counts: dict[str, Any]
    ) -> None:
        """
        Populate progress metrics from MEGA-QUERY progress_counts section.

        Args:
            context: UserContext to populate
            progress_counts: The "progress_counts" section from MEGA-QUERY results
        """
        if not progress_counts:
            return

        tasks_total = progress_counts.get("tasks_total", 0)
        tasks_completed = progress_counts.get("tasks_completed", 0)

        if tasks_total > 0:
            context.overall_progress = tasks_completed / tasks_total

    def populate_derived_fields(
        self,
        context: UserContext,
        tasks_rich: list[RichEntityItem[Task]],
        habits_rich: list[RichEntityItem[Habit]],
        habit_adherence: Iterable[HabitAdherenceRow],
    ) -> None:
        """
        Populate derived fields (tasks_by_goal, habits_by_goal, etc.) from rich data.

        Args:
            context: UserContext to populate
            tasks_rich: Rich task items from MEGA-QUERY
            habits_rich: Rich habit items from MEGA-QUERY
            habit_adherence: The adherence rows the rates were derived from
                (``HABIT_ADHERENCE_QUERY``) — the at-risk rule reads them
        """
        # Build tasks_by_goal: each goal lists the tasks that contribute to it
        tasks_by_goal: dict[str, list[str]] = {}
        blocked_task_uids: set[str] = set()

        for task_item in tasks_rich:
            task_uid = task_item["entity"].uid
            # Every goal the task contributes to lists it
            for goal_ctx in task_item["graph_context"].get("contributing_goals") or []:
                if goal_ctx and goal_ctx.get("uid"):
                    tasks_by_goal.setdefault(goal_ctx["uid"], []).append(task_uid)

        context.tasks_by_goal = tasks_by_goal

        # Build habits_by_goal from habits_rich
        habits_by_goal: dict[str, list[str]] = {}

        for habit_item in habits_rich:
            habit_uid = habit_item["entity"].uid
            for goal in habit_item["graph_context"].get("linked_goals", []):
                if goal and goal.get("uid"):
                    habits_by_goal.setdefault(goal["uid"], []).append(habit_uid)

        context.habits_by_goal = habits_by_goal
        # At risk: the one definition (habit_at_risk) over the adherence rows —
        # each active habit's window completions, cadence and stamps.
        context.at_risk_habits = habits_at_risk(habit_adherence, context.habit_completion_rates)

        # Compute blocked_task_uids from task_blockers (already populated by graph-sourced)
        for blocked_uids in context.task_blockers.values():
            blocked_task_uids.update(blocked_uids)
        context.blocked_task_uids = blocked_task_uids

    def populate_principle_choice_integration(
        self,
        context: UserContext,
        principles_rich: list[RichEntityItem[Principle]],
        # boundary: the merged map's "rich" section — the tier-C ruling on
        # UserContextQueryOperations.execute_mega_query's return
        rich_data: dict[str, Any],
    ) -> None:
        """
        Populate principle-choice integration fields.

        The counts, the satisfaction averages, the integration score,
        ``decisions_aligned_with_principles`` (the score's numerator: the user's choices
        a principle they own informs) and ``decisions_against_principles`` (the user's
        choices that went against a principle they own) come from the
        principle-choice-outcomes statement, over every link: one
        ``PrincipleChoiceOutcomes`` per principle that informs a choice. The aligned
        choice list comes from the principles row's ``guided_choices``, a display
        projection of up to ten per principle.

        Args:
            context: UserContext to populate
            principles_rich: Rich principle data from MEGA-QUERY
            rich_data: The merged map's ``rich`` section (``principle_choice_outcomes``,
                ``choices_owned``, ``choices_principle_informed``,
                ``choices_against_a_principle``); empty for an unknown user
        """
        principle_guided_choice_counts: dict[str, int] = {}
        principle_choice_satisfaction_avg: dict[str, float] = {}
        for row in rich_data.get("principle_choice_outcomes") or []:
            outcomes = PrincipleChoiceOutcomes.from_row(row)
            principle_guided_choice_counts[row["uid"]] = outcomes.choices_guided
            if outcomes.satisfaction is not None:
                principle_choice_satisfaction_avg[row["uid"]] = outcomes.satisfaction
        context.principle_guided_choice_counts = principle_guided_choice_counts
        context.principle_choice_satisfaction_avg = principle_choice_satisfaction_avg

        choices_owned = coerce_int(rich_data.get("choices_owned"))
        choices_informed = coerce_int(rich_data.get("choices_principle_informed"))
        context.principle_integration_score = (
            choices_informed / choices_owned if choices_owned > 0 else 0.0
        )
        context.decisions_aligned_with_principles = choices_informed
        context.decisions_against_principles = coerce_int(
            rich_data.get("choices_against_a_principle")
        )

        principle_aligned_choices: list[str] = []
        for principle_item in principles_rich:
            for choice in principle_item["graph_context"].get("guided_choices", []):
                if choice and choice.get("uid"):
                    principle_aligned_choices.append(choice["uid"])
        context.recent_principle_aligned_choices = principle_aligned_choices[:10]
