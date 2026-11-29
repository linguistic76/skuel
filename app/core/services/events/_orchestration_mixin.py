"""
Orchestration Mixin — EventsService
=====================================

Multi-service coordination methods: attendee management, cross-domain
linking, and context-aware event creation.

Part of events_service.py decomposition (April 2026).
See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from core.events import GoalContributionsChanged, publish_event
from core.events.calendar_event_events import EventAttendeeAdded, EventAttendeeRemoved
from core.models.enums import AttendanceStatus, RecurrencePattern
from core.models.event.event import Event
from core.models.event.event_dto import EventDTO
from core.models.relationship_names import RelationshipName
from core.models.type_hints import EntityUID, UserUID
from core.services.mixins.link_edge_guard import (
    GOAL_FAR_END,
    HABIT_FAR_END,
    KNOWLEDGE_FAR_END,
    REFLECTED_KNOWLEDGE_LABELS,
    LinkEdge,
    keep_permitted_link_edges,
)
from core.utils.result_simplified import Errors, Result

if TYPE_CHECKING:
    from structlog.typing import FilteringBoundLogger

    from core.models.event.event_request import (
        AddAttendeeRequest,
        EventCreateRequest,
        RemoveAttendeeRequest,
    )
    from core.ports.domain_protocols import EventsOperations
    from core.ports.infrastructure_protocols import EventBusOperations
    from core.services.events.events_core_service import EventsCoreService
    from core.services.relationships import UnifiedRelationshipService
    from core.services.user import UserContext


class _OrchestrationMixin:
    """
    Multi-service coordination methods for EventsService.

    Covers attendee management, cross-domain relationship linking, and the
    context-aware creation flow. Status transitions are NOT here — the one
    status path is ``update_event(uid, EventUpdateIntent(status=...))`` via
    the generic status API route (events_api.py).

    Declares class-level attributes used by these methods so mypy
    resolves them without runtime cost.
    """

    # Populated by EventsService.__init__ / BaseService
    backend: EventsOperations
    core: EventsCoreService
    # boundary: service-registry — the facade holds the relationship service the
    # factory builds as UnifiedRelationshipService[Any, Any, Any].
    relationships: UnifiedRelationshipService[Any, Any, Any]
    event_bus: EventBusOperations | None
    logger: FilteringBoundLogger

    # ========================================================================
    # GRAPH RELATIONSHIPS — Cross-domain linking
    # ========================================================================

    async def link_event_to_goal(self, event_uid: str, goal_uid: str) -> Result[bool]:
        """Link an event to a goal it contributes to (``CONTRIBUTES_TO_GOAL``, no properties).

        Announces ``GoalContributionsChanged`` so the goal's tally counts the event.
        """
        result = await self.relationships.create_relationship(
            "goals", event_uid, goal_uid, far_end=GOAL_FAR_END
        )
        if result.is_ok:
            await self._announce_goal_contributions(event_uid, (goal_uid,))
        return result

    async def unlink_event_from_goal(self, event_uid: str, goal_uid: str) -> Result[bool]:
        """Remove an event's contribution to a goal.

        The keyed delete names the far end's kind (``Goal``), so it removes only this
        event's ``CONTRIBUTES_TO_GOAL`` edge. Announces ``GoalContributionsChanged`` for
        the goal, which can no longer be found from the event.
        """
        result = await self.relationships.delete_relationship("goals", event_uid, goal_uid)
        if result.is_ok:
            await self._announce_goal_contributions(event_uid, (goal_uid,))
        return result

    async def _announce_goal_contributions(
        self, event_uid: str, goal_uids: tuple[str, ...] = ()
    ) -> None:
        """Publish ``GoalContributionsChanged`` for an event, under its owner.

        Best-effort: an event that no longer resolves is logged — its link is already
        written or removed.
        """
        event = await self.core.get_event(event_uid)
        if event.is_error:
            self.logger.warning(
                "Goal contributions of event %s not announced: %s", event_uid, event.error
            )
            return
        await publish_event(
            self.event_bus,
            GoalContributionsChanged(
                user_uid=event.value.user_uid, goal_uids=goal_uids, contributor_uids=(event_uid,)
            ),
            self.logger,
        )

    async def link_event_to_habit(self, event_uid: str, habit_uid: str) -> Result[bool]:
        """Link event to habit it reinforces."""
        return await self.relationships.create_relationship(
            "habits", event_uid, habit_uid, far_end=HABIT_FAR_END
        )

    async def link_event_to_knowledge(
        self, event_uid: str, knowledge_uids: list[str]
    ) -> Result[bool]:
        """Link event to the Kus it applies (``APPLIES_KNOWLEDGE``).

        Credits nothing at the link: an event's knowledge is credited as practice when
        the event is completed (``PsPracticeService.handle_event_completed`` reads these
        edges), so a credit here would count one event twice
        (``KNOWLEDGE_CREDIT_EDGES``).
        """
        result = await self.relationships.create_relationships_batch(
            EntityUID(event_uid),
            {"knowledge": knowledge_uids},
            far_ends={"knowledge": KNOWLEDGE_FAR_END},
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok(result.value > 0)

    # ========================================================================
    # ATTENDEE MANAGEMENT — (User)-[:ATTENDS]->(Event), ADR-086 (staged)
    # ========================================================================
    # STAGED: no route reaches this triple yet (PLANNED_METHODS). The actor is
    # always resolved by the caller from the auth layer (current_user) — never
    # from the request body. Wiring-PR obligations recorded in ADR-086: the
    # self-add eligibility gate ("open to the actor" events), max_attendees
    # enforcement, a role enum, and the soft-delete ghost-attendee filter.

    async def get_event_attendees(self, event_uid: str) -> Result[list[str]]:
        """Get attendee user UIDs for an event.

        Attendees hold a ``(User)-[:ATTENDS]->(Event)`` edge — read as an
        *incoming* ``ATTENDS`` traversal on the backend. Returns attendees in
        every consent status; status-aware reads and the live-user ghost filter
        are wiring obligations (ADR-086).
        """
        return await self.backend.get_related_uids(
            event_uid, RelationshipName.ATTENDS, direction="incoming"
        )

    async def add_attendee(self, request: AddAttendeeRequest, actor_uid: UserUID) -> Result[bool]:
        """
        Add an attendee to an event — the consent-aware attendance write.

        The ADR-086 state machine decides what the write may say:
        - actor == target (self-add): writes ``accepted`` — self-add IS the
          attendee's consent, and it also accepts the actor's own pending
          invite (the target is the only actor who transitions status).
        - actor == event owner (organizer): creates ``invited`` — an organizer
          can never write acceptance for someone else; re-inviting an existing
          attendance changes nothing.
        - anyone else: refused (Forbidden).

        Args:
            request: target ``user_uid`` + ``event_uid`` + ``role`` +
                ``send_notification`` (the target, never the actor).
            actor_uid: The acting user, from the auth layer.

        Returns:
            Result[bool] — success of the attendance write.
        """
        event_result = await self.core.get(request.event_uid)
        if event_result.is_error:
            return Result.fail(event_result)
        event = event_result.value
        if event is None:
            return Result.fail(Errors.not_found("event", request.event_uid))

        if actor_uid == request.user_uid:
            # Self-add is the attendee's own consent. Eligibility gate (whether
            # this event is open to the actor) is a wiring obligation — see the
            # section comment.
            status = AttendanceStatus.ACCEPTED
            set_status_on_match = True
        elif event.user_uid == actor_uid:
            status = AttendanceStatus.INVITED
            set_status_on_match = False
        else:
            return Result.fail(
                Errors.forbidden(
                    f"add attendee to event {request.event_uid}",
                    reason="only the event owner may invite, and only the target user may self-add",
                )
            )

        result = await self.backend.add_attendee(
            event_uid=request.event_uid,
            attendee_uid=request.user_uid,
            actor_uid=actor_uid,
            role=request.role,
            status=status.value,
            set_status_on_match=set_status_on_match,
        )
        if result.is_error:
            return Result.fail(result)

        if request.send_notification:
            notification_event = EventAttendeeAdded(
                event_uid=request.event_uid,
                event_title=event.title,
                attendee_uid=request.user_uid,
                added_by_uid=actor_uid,
                role=request.role,
            )
            await publish_event(self.event_bus, notification_event, self.logger)

        return Result.ok(True)

    async def remove_attendee(
        self, request: RemoveAttendeeRequest, actor_uid: UserUID
    ) -> Result[bool]:
        """
        Remove an attendee from an event — consent-aware (ADR-086).

        - actor == target: may always remove their own attendance, whatever its
          status.
        - actor == event owner (organizer): may only revoke a still-``invited``
          attendance — an accepted attendance is the attendee's to keep.
        - anyone else: refused (Forbidden).

        Args:
            request: target ``user_uid`` + ``event_uid`` + ``send_notification``.
            actor_uid: The acting user, from the auth layer.

        Returns:
            Result[bool] — True when an attendance was removed; False when
            nothing matched (absent, or the organizer's revoke met a
            non-invited attendance).
        """
        event_result = await self.core.get(request.event_uid)
        if event_result.is_error:
            return Result.fail(event_result)
        event = event_result.value
        if event is None:
            return Result.fail(Errors.not_found("event", request.event_uid))

        if actor_uid == request.user_uid:
            only_if_status: str | None = None
        elif event.user_uid == actor_uid:
            only_if_status = AttendanceStatus.INVITED.value
        else:
            return Result.fail(
                Errors.forbidden(
                    f"remove attendee from event {request.event_uid}",
                    reason=(
                        "only the target user may leave, and the event owner "
                        "may only revoke a pending invite"
                    ),
                )
            )

        result = await self.backend.remove_attendee(
            event_uid=request.event_uid,
            attendee_uid=request.user_uid,
            only_if_status=only_if_status,
        )
        if result.is_error:
            return Result.fail(result)

        if result.value and request.send_notification:
            notification_event = EventAttendeeRemoved(
                event_uid=request.event_uid,
                event_title=event.title,
                attendee_uid=request.user_uid,
                removed_by_uid=actor_uid,
            )
            await publish_event(self.event_bus, notification_event, self.logger)

        return Result.ok(result.value)

    # ========================================================================
    # CONTEXT-AWARE CREATION
    # ========================================================================

    async def create_event_with_context(
        self, event_data: EventCreateRequest, user_context: UserContext
    ) -> Result[Event]:
        """
        Create an event with full context awareness (orchestration method).

        This method orchestrates multiple checks:
        1. Sets up habit reinforcement relationships
        2. Links to learning paths if applicable
        3. Updates context after creation

        ``practices_knowledge_uids`` is a knowledge CREDIT, not an edge: each uid
        is announced as ``KnowledgePracticedInEvent`` and the substance counter
        lands on the node it names. The uids are request input, so they are
        admitted before the event is written — the same rule as an entry's
        knowledge references (``REFLECTED_KNOWLEDGE_LABELS``: a published Ku or
        PathStep). A uid the rule refuses — a draft, another user's node, another
        kind, a uid that names nothing — is dropped from the credit and logged
        like a stale uid; the event itself is the caller's own and is created
        either way.

        The event is written through the domain's create door, so the create
        rules hold here too: a span they refuse is refused, and nothing is written.
        """
        dto = EventDTO.create_event(
            user_uid=user_context.user_uid,
            title=event_data.title,
            event_date=event_data.event_date,
            start_time=event_data.start_time,
            end_time=event_data.end_time,
            event_type=event_data.event_type,
            location=event_data.location,
            is_online=event_data.is_online,
            meeting_url=event_data.meeting_url,
            tags=event_data.tags,
        )

        habit_uid = event_data.reinforces_habit_uid

        if habit_uid and habit_uid in user_context.active_habit_uids:
            dto.recurrence_pattern = RecurrencePattern.DAILY  # Default

        practised = await self._admit_practised_knowledge(
            dto.uid, user_context.user_uid, event_data.practices_knowledge_uids
        )

        # Through the domain's create door: its create rules (the span) hold, and the
        # habit link rides on the entity, so the primitive admits it, writes
        # REINFORCES_HABIT, and only then announces the event.
        create_result = await self.core.create(
            replace(
                Event.from_dto(dto), reinforces_habit_uid=habit_uid, contributes_to_goal_uids=()
            )
        )
        if create_result.is_error:
            return Result.fail(create_result)

        event = create_result.value

        if practised:
            from core.events.knowledge_substance_events import KnowledgePracticedInEvent

            for knowledge_uid in practised:
                knowledge_event = KnowledgePracticedInEvent(
                    knowledge_uid=knowledge_uid,
                    event_uid=event.uid,
                    user_uid=user_context.user_uid,
                    event_title=event.title,
                    duration_minutes=event.duration_minutes,
                )
                await publish_event(self.event_bus, knowledge_event, self.logger)

            self.logger.debug(
                f"Published {len(practised)} KnowledgePracticedInEvent events for event {event.uid}"
            )

        self.logger.info(
            "Created event %s with habit=%s, knowledge=%d",
            event.uid,
            habit_uid,
            len(practised),
        )

        return Result.ok(event)

    async def _admit_practised_knowledge(
        self, event_uid: str, owner_uid: UserUID, knowledge_uids: list[str]
    ) -> list[str]:
        """The practised uids a ``KnowledgePracticedInEvent`` may credit, in request order.

        Each candidate is the ``APPLIES_KNOWLEDGE`` edge the credit stands for (THE
        Event→knowledge edge), admitted by ``keep_permitted_link_edges``: the far
        end is a published Ku or PathStep. A repeated uid is one credit. A refused
        uid is logged by its reason and dropped; an unreadable endpoint map drops
        them all — no credit is ever announced for a node the rule did not admit.
        """
        candidates = [
            LinkEdge(
                (event_uid, uid, RelationshipName.APPLIES_KNOWLEDGE.value, None),
                other_uid=uid,
                allowed_labels=REFLECTED_KNOWLEDGE_LABELS,
            )
            for uid in dict.fromkeys(knowledge_uids)
        ]
        kept = await keep_permitted_link_edges(
            self.backend,
            candidates=candidates,
            subject_uid=event_uid,
            owner_uid=owner_uid,
            logger=self.logger,
        )
        return [edge[1] for edge in kept]
