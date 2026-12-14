"""
Path Step Application Discovery Service - Reverse Relationship Queries
=======================================================================

Answers "where is this path step applied/required/reinforced?" by querying
reverse relationships from activity domains back to path steps.

Generic method `find_activities_connected_to_knowledge()` handles all 6 activity
domains. Thin wrappers preserve the existing API for callers.

2 curriculum methods (Learning Steps, Learning Paths) remain separate as they
don't follow the same user-owned activity pattern.

The knowledge end of every read is an ``:Entity`` by uid — a Ku or a PathStep,
whichever the caller holds (the hub's method 1 hands Ku uids from the ZPD and
vector sources, PathStep uids from the ready-to-learn read). No read verifies
that end first: the backend's match yields no row for an unknown uid, so an
unknown uid is an empty answer, not a refusal.

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from typing import TYPE_CHECKING, Any

from core.models.enums.activity_enums import ActivitySortKey
from core.models.enums.entity_enums import EntityStatus
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.models.type_hints import UserUID
from core.ports.curriculum_protocols import PsOperations
from core.utils.decorators import with_error_handling
from core.utils.logging import get_logger
from core.utils.result_simplified import Result
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Still in play: what an active-only or upcoming-only read leaves out.
_TERMINAL_STATUSES = sorted(EntityStatus.terminal_values())


class PsApplicationDiscoveryService:
    """
    Reverse relationship queries for knowledge application discovery.

    These methods answer "where is this knowledge being used?" by traversing
    graph relationships from activity domains back to the Ku or PathStep.
    """

    def __init__(self, repo: PsOperations) -> None:
        """
        Initialize with backend.

        Args:
            repo: Backend for path step operations
        """
        if not repo:
            raise ValueError("KU repository is required")

        self.repo = repo
        self.logger = get_logger("skuel.services.ps.application_discovery")

    # ========================================================================
    # GENERIC ACTIVITY DISCOVERY
    # ========================================================================

    @with_error_handling(
        "find_activities_connected_to_knowledge", error_type="database", uid_param="ku_uid"
    )
    async def find_activities_connected_to_knowledge(
        self,
        ku_uid: str,
        user_uid: UserUID,
        node_label: NeoLabel,
        relationship_types: list[str],
        filters: dict[str, Any] | None = None,
        order_by: ActivitySortKey = ActivitySortKey.CREATED_AT,
        limit: int = 10,
        reverse_direction: bool = False,
        exclude_statuses: Sequence[str] | None = None,
    ) -> Result[list[str]]:
        """
        Find activity entities connected to a Ku or PathStep via graph relationships.

        Generic method that replaces 6 structurally identical per-domain methods.

        Args:
            ku_uid: UID of the knowledge end — a Ku or a PathStep
            user_uid: User UID to filter activities
            node_label: Neo4j node label (e.g., "Task", "Goal", "Habit")
            relationship_types: Relationship types to traverse (e.g., ["APPLIES_KNOWLEDGE"])
            filters: Optional domain-specific conditions as {cypher_fragment: params_dict}
                     e.g., {"n.status = $status_filter": {"status_filter": "active"}}
            order_by: Sort key for the results, one per activity domain
            limit: Maximum results to return (default 10)
            reverse_direction: If True, use (n)<-[:REL]-(ku) instead of (n)-[:REL]->(ku)
            exclude_statuses: Statuses to leave out; the backend owns the predicate

        Returns:
            Result containing list of entity UIDs
        """
        self.logger.debug(
            f"Finding {node_label} entities connected to knowledge {ku_uid} "
            f"via {'|'.join(relationship_types)} (user={user_uid})"
        )

        results = await self.repo.find_connected_activities(
            ku_uid=ku_uid,
            user_uid=user_uid,
            node_label=node_label,
            rel_types=relationship_types,
            filters=filters,
            order_by=order_by,
            limit=limit,
            reverse_direction=reverse_direction,
            exclude_statuses=exclude_statuses,
        )

        if results.is_error:
            return Result.fail(results)

        entity_uids = [record["entity_uid"] for record in results.value if record.get("entity_uid")]

        self.logger.debug(
            f"Found {len(entity_uids)} {node_label} entities connected to knowledge {ku_uid}"
        )
        return Result.ok(entity_uids)

    # ========================================================================
    # ACTIVITY DOMAIN WRAPPERS (delegate to generic method)
    # ========================================================================

    async def find_events_applying_knowledge(
        self, ku_uid: str, user_uid: UserUID, upcoming_only: bool = True
    ) -> Result[list[str]]:
        """Find events that apply or reinforce this path step.

        "Upcoming" is an event dated today or later and still to happen (neither
        completed nor cancelled): ``event_date`` is the event's calendar day, read
        against ``$today``. ``start_time`` is a time of day with no date in it, so it
        cannot say whether an event is still to come.
        """
        filters: dict[str, Any] | None = None
        if upcoming_only:
            filters = {
                "date(left(toString(n.event_date), 10)) >= date($today)": {
                    "today": today_in(current_zone()).isoformat()
                }
            }
        return await self.find_activities_connected_to_knowledge(
            ku_uid=ku_uid,
            user_uid=user_uid,
            node_label=NeoLabel.EVENT,
            relationship_types=[
                RelationshipName.APPLIES_KNOWLEDGE.value,
                RelationshipName.REINFORCES_KNOWLEDGE.value,
            ],
            filters=filters,
            order_by=ActivitySortKey.START_TIME,
            exclude_statuses=_TERMINAL_STATUSES if upcoming_only else None,
        )

    async def find_habits_reinforcing_knowledge(
        self, ku_uid: str, user_uid: UserUID, only_active: bool = True
    ) -> Result[list[str]]:
        """Find habits that reinforce this path step."""
        filters: dict[str, Any] | None = None
        if only_active:
            filters = {"n.status = $status_val": {"status_val": "active"}}
        return await self.find_activities_connected_to_knowledge(
            ku_uid=ku_uid,
            user_uid=user_uid,
            node_label=NeoLabel.HABIT,
            relationship_types=[RelationshipName.REINFORCES_KNOWLEDGE.value],
            filters=filters,
            order_by=ActivitySortKey.CREATED_AT,
        )

    async def find_tasks_applying_knowledge(
        self, ku_uid: str, user_uid: UserUID, status_filter: str | None = None
    ) -> Result[list[str]]:
        """Find tasks that apply this path step."""
        filters: dict[str, Any] | None = None
        if status_filter:
            filters = {"n.status = $status_val": {"status_val": status_filter}}
        return await self.find_activities_connected_to_knowledge(
            ku_uid=ku_uid,
            user_uid=user_uid,
            node_label=NeoLabel.TASK,
            relationship_types=[RelationshipName.APPLIES_KNOWLEDGE.value],
            filters=filters,
            order_by=ActivitySortKey.DUE_DATE,
        )

    async def find_goals_requiring_knowledge(
        self, ku_uid: str, user_uid: UserUID, status_filter: str | None = None
    ) -> Result[list[str]]:
        """Find goals that require this path step."""
        filters: dict[str, Any] | None = None
        if status_filter:
            filters = {"n.status = $status_val": {"status_val": status_filter}}
        return await self.find_activities_connected_to_knowledge(
            ku_uid=ku_uid,
            user_uid=user_uid,
            node_label=NeoLabel.GOAL,
            relationship_types=[RelationshipName.REQUIRES_KNOWLEDGE.value],
            filters=filters,
            order_by=ActivitySortKey.TARGET_DATE,
        )

    async def find_choices_informed_by_knowledge(
        self, ku_uid: str, user_uid: UserUID, pending_only: bool = False
    ) -> Result[list[str]]:
        """Find choices informed by this path step."""
        filters: dict[str, Any] | None = None
        if pending_only:
            filters = {"n.status IN ['pending', 'active']": {}}
        return await self.find_activities_connected_to_knowledge(
            ku_uid=ku_uid,
            user_uid=user_uid,
            node_label=NeoLabel.CHOICE,
            relationship_types=[RelationshipName.INFORMS_CHOICE.value],
            filters=filters,
            order_by=ActivitySortKey.CREATED_AT,
            reverse_direction=True,
        )

    async def find_principles_embodying_knowledge(
        self, ku_uid: str, user_uid: UserUID, only_active: bool = True
    ) -> Result[list[str]]:
        """Find the user's principles grounded in this knowledge.

        A principle's knowledge edge is ``GROUNDED_IN_KNOWLEDGE``. ``only_active``
        keeps the principles still held: a status that is not terminal.
        """
        return await self.find_activities_connected_to_knowledge(
            ku_uid=ku_uid,
            user_uid=user_uid,
            node_label=NeoLabel.PRINCIPLE,
            relationship_types=[RelationshipName.GROUNDED_IN_KNOWLEDGE.value],
            order_by=ActivitySortKey.STRENGTH,
            exclude_statuses=_TERMINAL_STATUSES if only_active else None,
        )

    # ========================================================================
    # CURRICULUM DISCOVERY (non-activity, no user_uid)
    # ========================================================================

    @with_error_handling("find_path_steps_containing", error_type="database", uid_param="ku_uid")
    async def find_path_steps_containing(self, ku_uid: str, limit: int = 10) -> Result[list[str]]:
        """
        Find path steps that contain/teach this path step.

        Graph Pattern: (Ls)-[:CONTAINS_KNOWLEDGE]->(Ku)
        """
        self.logger.debug(f"Finding path steps containing path step {ku_uid} (limit={limit})")

        results = await self.repo.find_path_steps_containing_ku(ku_uid, limit)

        if results.is_error:
            return Result.fail(results)

        step_uids = [record["step_uid"] for record in results.value if record.get("step_uid")]

        self.logger.debug(f"Found {len(step_uids)} path steps containing path step {ku_uid}")
        return Result.ok(step_uids)

    @with_error_handling("find_learning_paths_teaching", error_type="database", uid_param="ku_uid")
    async def find_learning_paths_teaching(self, ku_uid: str, limit: int = 10) -> Result[list[str]]:
        """
        Find learning paths that teach this path step (via path steps).

        Graph Pattern: (Lp)-[:HAS_STEP]->(Ls)-[:CONTAINS_KNOWLEDGE]->(Ku)
        """
        self.logger.debug(f"Finding learning paths teaching path step {ku_uid} (limit={limit})")

        results = await self.repo.find_learning_paths_teaching_ku(ku_uid, limit)

        if results.is_error:
            return Result.fail(results)

        path_uids = [record["path_uid"] for record in results.value if record.get("path_uid")]

        self.logger.debug(f"Found {len(path_uids)} learning paths teaching path step {ku_uid}")
        return Result.ok(path_uids)
