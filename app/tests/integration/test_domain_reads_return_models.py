"""The domain reads hand a service the model the mapper reads.

Held against a real graph, through the service methods the app calls, for each kind of
domain read (ADR-092 D2, D8): the activity reads, the UserEntry read, the ActivityReport
reads, the two sharing reads and the cited-resources reads.

- each read answers its stored entities as their models, carrying the node's
  ``embedding`` (D8.2) and, for a type that is not user-owned, its ``visibility`` (D8.3);
- the recurring-events read answers events only, though a habit carries a recurrence
  pattern too;
- a node the mapper refuses fails the list, and the read answers that as the backend's
  SYSTEM ``Result``, never an exception out of the service (D8.1, D8.4);
- a stored ``metadata`` reaches the reader parsed and frozen.
"""

from __future__ import annotations

from datetime import date, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest

from core.models.choice.choice import Choice
from core.models.enums import EntityStatus
from core.models.enums.metadata_enums import Visibility
from core.models.enums.pipeline import Pipeline, ReportSource
from core.models.enums.principle_enums import PrincipleCategory
from core.models.enums.scheduling_enums import RecurrencePattern
from core.models.event.event import Event
from core.models.habit.habit import Habit
from core.models.ku.ku import Ku
from core.models.pathways.path_step import PathStep
from core.models.principle.principle import Principle
from core.models.relationship_names import RelationshipName
from core.models.report.activity_report import ActivityReport
from core.models.resource.resource import Resource
from core.models.task.task import Task
from core.models.user_entry.user_entry import UserEntry
from core.services.askesis.context_retriever import ContextRetriever
from core.services.choices.choices_search_service import ChoicesSearchService
from core.services.events.events_search_service import EventsSearchService
from core.services.habits.habits_search_service import HabitsSearchService
from core.services.ku_service import KuService
from core.services.principles.principles_search_service import PrinciplesSearchService
from core.services.report.activity_report_service import ActivityReportService
from core.services.sharing import UnifiedSharingService
from core.services.tasks.tasks_search_service import TasksSearchService
from core.services.user.unified_user_context import UserContext
from core.services.user_entry.user_entry_service import UserEntryService
from core.utils.result_simplified import ErrorCategory
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from core.models.type_hints import UserUID
    from core.utils.result_simplified import Result

pytestmark = pytest.mark.asyncio

MARK = "domainreads"
VECTOR = tuple([0.5] * 1024)
METADATA = {"source": "probe", "counts": {"read": 2}, "seen": ["a", "b"]}


def _today() -> date:
    return today_in(current_zone())


async def _user(driver: AsyncDriver, name: str) -> UserUID:
    uid = seed_user_uid(name)
    async with driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = $uid, u.created_at = datetime()",
            uid=uid,
        )
    return uid


async def _cypher(driver: AsyncDriver, query: str, **params: object) -> None:
    async with driver.session() as session:
        await session.run(query, **params)


async def _set(driver: AsyncDriver, uid: str, key: str, value: object) -> None:
    """Store ``value`` under ``key`` on the node, as a raw-Cypher writer would."""
    await _cypher(
        driver, f"MATCH (n:Entity {{uid: $uid}}) SET n.{key} = $value", uid=uid, value=value
    )


async def _create(backend: Any, entity: Any) -> Any:  # boundary: any domain backend and model
    created = await backend.create(entity)
    assert created.is_ok, created
    return created.value


def _refused[T](found: Result[T], field: str) -> None:
    """The read failed as the backend's SYSTEM refusal, naming the field."""
    assert found.is_error, found
    assert found.expect_error().category is ErrorCategory.SYSTEM
    assert field in found.expect_error().message


# ============================================================================
# The activity reads and the UserEntry read
# ============================================================================


async def test_the_choice_reads_answer_choices_with_their_vector_and_metadata(
    choices_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_choices")
    soon = await _create(
        choices_backend,
        Choice(
            uid=f"choice.{MARK}.soon",
            title=f"{MARK} soon",
            user_uid=user,
            decision_deadline=None,
            embedding=VECTOR,
            metadata=METADATA,
        ),
    )
    await _set(
        neo4j_driver,
        soon.uid,
        "decision_deadline",
        (_today() + timedelta(days=2)).isoformat() + "T12:00:00+00:00",
    )
    search = ChoicesSearchService(backend=choices_backend)

    for found in (
        await search.get_pending(user),
        await search.get_needing_decision(user, deadline_days=7),
    ):
        assert found.is_ok, found
        (choice,) = found.value
        assert type(choice) is Choice
        assert choice.uid == soon.uid
        assert choice.embedding == VECTOR
        assert isinstance(choice.metadata, MappingProxyType)
        assert dict(choice.metadata) == METADATA


async def test_the_event_reads_answer_events_with_their_vector(
    events_backend, habits_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_events")
    today = _today()
    weekly = await _create(
        events_backend,
        Event(
            uid=f"event.{MARK}.weekly",
            title=f"{MARK} weekly",
            user_uid=user,
            event_date=today,
            recurrence_pattern=RecurrencePattern.WEEKLY,
            embedding=VECTOR,
        ),
    )
    same_day = await _create(
        events_backend,
        Event(
            uid=f"event.{MARK}.same-day",
            title=f"{MARK} same day",
            user_uid=user,
            event_date=today,
            embedding=VECTOR,
        ),
    )
    search = EventsSearchService(backend=events_backend)

    in_range = await search.get_in_range(today, today, user_uid=user)
    recurring = await search.get_recurring(user_uid=user)
    conflicting = await search.get_conflicting(weekly.uid)

    for found in (in_range, recurring, conflicting):
        assert found.is_ok, found
        assert all(type(event) is Event and event.embedding == VECTOR for event in found.value)
    assert {event.uid for event in in_range.value} == {weekly.uid, same_day.uid}
    assert [event.uid for event in recurring.value] == [weekly.uid]
    assert [event.uid for event in conflicting.value] == [same_day.uid]


async def test_the_recurring_events_read_answers_events_only(
    events_backend, habits_backend, neo4j_driver, clean_neo4j
) -> None:
    """A habit carries a recurrence pattern too; the read is of events."""
    user = await _user(neo4j_driver, f"{MARK}_recurring")
    event = await _create(
        events_backend,
        Event(
            uid=f"event.{MARK}.daily",
            title=f"{MARK} daily",
            user_uid=user,
            event_date=_today(),
            recurrence_pattern=RecurrencePattern.DAILY,
        ),
    )
    await _create(
        habits_backend,
        Habit(
            uid=f"habit.{MARK}.daily",
            title=f"{MARK} daily habit",
            user_uid=user,
            recurrence_pattern=RecurrencePattern.DAILY,
        ),
    )

    found = await EventsSearchService(backend=events_backend).get_recurring(user_uid=user)

    assert found.is_ok, found
    assert [read.uid for read in found.value] == [event.uid]


async def test_the_prioritized_habits_read_answers_habits_with_their_vector(
    habits_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_habits")
    habit = await _create(
        habits_backend,
        Habit(
            uid=f"habit.{MARK}.walk",
            title=f"{MARK} walk",
            user_uid=user,
            status=EntityStatus.ACTIVE,
            embedding=VECTOR,
        ),
    )

    found = await HabitsSearchService(backend=habits_backend).get_prioritized(
        UserContext(user_uid=user)
    )

    assert found.is_ok, found
    (read,) = found.value
    assert type(read) is Habit
    assert read.uid == habit.uid
    assert read.embedding == VECTOR


async def test_the_principle_reads_answer_principles_with_their_vector(
    principles_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_principles")
    honesty, candour, courage = [
        await _create(
            principles_backend,
            Principle(
                uid=f"principle.{MARK}.{slug}",
                title=f"{MARK} {slug}",
                user_uid=user,
                principle_category=PrincipleCategory.ETHICAL,
                embedding=VECTOR,
            ),
        )
        for slug in ("honesty", "candour", "courage")
    ]
    await _cypher(
        neo4j_driver,
        f"MATCH (a:Entity {{uid: $a}}), (b:Entity {{uid: $b}}) "
        f"CREATE (a)-[:{RelationshipName.RELATED_TO.value}]->(b)",
        a=honesty.uid,
        b=candour.uid,
    )
    search = PrinciplesSearchService(backend=principles_backend)

    upcoming = await search.get_upcoming(days_ahead=30, user_uid=user)
    needing_review = await search.get_needing_review(user_uid=user)
    by_traversal = await search.get_related_principles(honesty.uid)
    by_category = await search.get_related_principles(courage.uid)

    for found in (upcoming, needing_review, by_traversal, by_category):
        assert found.is_ok, found
        assert found.value
        assert all(
            type(principle) is Principle and principle.embedding == VECTOR
            for principle in found.value
        )
    assert {p.uid for p in upcoming.value} == {honesty.uid, candour.uid, courage.uid}
    assert {p.uid for p in needing_review.value} == {honesty.uid, candour.uid, courage.uid}
    assert [p.uid for p in by_traversal.value] == [candour.uid]
    assert {p.uid for p in by_category.value} == {honesty.uid, candour.uid}


async def test_the_related_principles_reads_answer_only_the_source_owners_principles(
    principles_backend, neo4j_driver, clean_neo4j
) -> None:
    """A RELATED_TO edge to another user's principle, or a shared category, reaches nothing of theirs."""
    mine = await _user(neo4j_driver, f"{MARK}_mine")
    theirs = await _user(neo4j_driver, f"{MARK}_theirs")

    async def _principle(owner: UserUID, slug: str) -> Principle:
        created: Principle = await _create(
            principles_backend,
            Principle(
                uid=f"principle.{MARK}.{slug}",
                title=f"{MARK} {slug}",
                user_uid=owner,
                principle_category=PrincipleCategory.ETHICAL,
            ),
        )
        return created

    linked = await _principle(mine, "linked")
    unlinked = await _principle(mine, "unlinked")
    across = await _principle(theirs, "across")
    await _principle(theirs, "same-category")
    await _cypher(
        neo4j_driver,
        f"MATCH (a:Entity {{uid: $a}}), (b:Entity {{uid: $b}}) "
        f"CREATE (a)-[:{RelationshipName.RELATED_TO.value}]->(b)",
        a=linked.uid,
        b=across.uid,
    )
    search = PrinciplesSearchService(backend=principles_backend)

    from_linked = await search.get_related_principles(linked.uid)
    from_unlinked = await search.get_related_principles(unlinked.uid)

    assert from_linked.is_ok, from_linked
    assert from_unlinked.is_ok, from_unlinked
    # The traversal reaches only another user's principle, so the category read answers.
    assert [p.uid for p in from_linked.value] == [unlinked.uid]
    assert [p.uid for p in from_unlinked.value] == [linked.uid]


async def test_the_assigned_tasks_read_answers_tasks_with_their_vector(
    tasks_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_assigned")
    task = await _create(
        tasks_backend,
        Task(
            uid=f"task.{MARK}.assigned", title=f"{MARK} assigned", user_uid=user, embedding=VECTOR
        ),
    )
    await _cypher(
        neo4j_driver,
        f"MATCH (t:Entity {{uid: $task}}), (u:User {{uid: $user}}) "
        f"CREATE (t)-[:{RelationshipName.ASSIGNED_TO.value} {{assigned_at: datetime()}}]->(u)",
        task=task.uid,
        user=user,
    )

    found = await TasksSearchService(backend=tasks_backend).get_user_assigned_tasks(user)

    assert found.is_ok, found
    (read,) = found.value
    assert type(read) is Task
    assert read.uid == task.uid
    assert read.embedding == VECTOR


async def test_the_exercise_entries_read_answers_entries_with_their_vector_and_metadata(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_entries")
    entry = await _create(
        production_backends["user_entry_backend"],
        UserEntry(
            uid=f"ue.{MARK}.turn-in",
            title=f"{MARK} turn-in",
            user_uid=user,
            pipeline=Pipeline.TEACHER_REVIEW,
            embedding=VECTOR,
            metadata=METADATA,
        ),
    )
    entries = UserEntryService(
        backend=production_backends["user_entry_backend"],
        sharing_service=UnifiedSharingService(backend=production_backends["sharing_backend"]),
    )

    found = await entries.list_exercise_entries(user)

    assert found.is_ok, found
    (read,) = found.value
    assert type(read) is UserEntry
    assert read.uid == entry.uid
    assert read.embedding == VECTOR
    assert isinstance(read.metadata, MappingProxyType)
    assert dict(read.metadata) == METADATA


@pytest.mark.stores_unreadable_value(
    "a choice and an entry store a status no EntityStatus names: the backend's refusal is under test"
)
async def test_a_refused_activity_or_entry_node_fails_its_list_as_a_result(
    choices_backend, production_backends, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_refused")
    choice = await _create(
        choices_backend, Choice(uid=f"choice.{MARK}.stray", title=f"{MARK} stray", user_uid=user)
    )
    entry = await _create(
        production_backends["user_entry_backend"],
        UserEntry(
            uid=f"ue.{MARK}.stray",
            title=f"{MARK} stray",
            user_uid=user,
            pipeline=Pipeline.TEACHER_REVIEW,
        ),
    )
    for uid in (choice.uid, entry.uid):
        await _set(neo4j_driver, uid, "status", f"{MARK}-stray")
    entries = UserEntryService(
        backend=production_backends["user_entry_backend"],
        sharing_service=UnifiedSharingService(backend=production_backends["sharing_backend"]),
    )

    _refused(await ChoicesSearchService(backend=choices_backend).get_pending(user), "status")
    _refused(await entries.list_exercise_entries(user), "status")
    # The entry read's service wraps its call as well, so the backend's own answer is held too.
    _refused(
        await production_backends["user_entry_backend"].get_exercise_entries_for_user(user, 50),
        "status",
    )


@pytest.mark.stores_unreadable_value(
    "a related principle stores a strength no PrincipleStrength names: the refusal is under test"
)
async def test_a_refused_related_principle_fails_the_read_and_is_not_replaced(
    principles_backend, neo4j_driver, clean_neo4j
) -> None:
    """The traversal's refusal is the answer; the category read never stands in for it.

    The refused principle holds another category, so a category read standing in would
    answer the readable one rather than fail.
    """
    user = await _user(neo4j_driver, f"{MARK}_related")
    source, related, same_category = [
        await _create(
            principles_backend,
            Principle(
                uid=f"principle.{MARK}.{slug}",
                title=f"{MARK} {slug}",
                user_uid=user,
                principle_category=category,
            ),
        )
        for slug, category in (
            ("source", PrincipleCategory.ETHICAL),
            ("related", PrincipleCategory.PERSONAL),
            ("same-category", PrincipleCategory.ETHICAL),
        )
    ]
    await _cypher(
        neo4j_driver,
        f"MATCH (a:Entity {{uid: $a}}), (b:Entity {{uid: $b}}) "
        f"CREATE (a)-[:{RelationshipName.RELATED_TO.value}]->(b)",
        a=source.uid,
        b=related.uid,
    )
    await _set(neo4j_driver, related.uid, "strength", f"{MARK}-stray")

    found = await PrinciplesSearchService(backend=principles_backend).get_related_principles(
        source.uid
    )

    _refused(found, "strength")
    assert same_category.uid not in found.expect_error().message


# ============================================================================
# The ActivityReport reads
# ============================================================================


def _reports(production_backends: Any) -> ActivityReportService:  # boundary: the backends map
    return ActivityReportService(
        backend=production_backends["activity_report_backend"],
        context_builder=None,  # type: ignore[arg-type]
        event_bus=None,  # type: ignore[arg-type]
        sharing_service=UnifiedSharingService(backend=production_backends["sharing_backend"]),
    )


async def test_the_activity_report_reads_answer_reports_with_their_vector_and_metadata(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_reports")
    report = await _create(
        production_backends["activity_report_backend"],
        ActivityReport(
            uid=f"ar.{MARK}.week",
            title=f"{MARK} week",
            user_uid=user,
            subject_uid=user,
            time_period="7d",
            processor_type=ReportSource.LLM,
            embedding=VECTOR,
            metadata=METADATA,
        ),
    )
    reports = _reports(production_backends)

    one = await reports.get_for_user(report.uid, user)
    latest = await reports.latest_for_period(user, user, "7d")
    history = await reports.get_history(user)

    for read in (one.value, latest.value, *history.value):
        assert type(read) is ActivityReport
        assert read.uid == report.uid
        assert read.embedding == VECTOR
        assert isinstance(read.metadata, MappingProxyType)
        assert dict(read.metadata) == METADATA


@pytest.mark.stores_unreadable_value(
    "a report stores a status no EntityStatus names: the backend's refusal is under test"
)
async def test_a_refused_report_fails_each_report_read_as_a_result(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_report_refused")
    report = await _create(
        production_backends["activity_report_backend"],
        ActivityReport(
            uid=f"ar.{MARK}.stray",
            title=f"{MARK} stray",
            user_uid=user,
            subject_uid=user,
            time_period="7d",
            processor_type=ReportSource.LLM,
        ),
    )
    await _set(neo4j_driver, report.uid, "status", f"{MARK}-stray")
    reports = _reports(production_backends)

    _refused(await reports.get_for_user(report.uid, user), "status")
    _refused(await reports.latest_for_period(user, user, "7d"), "status")
    _refused(await reports.get_history(user), "status")


# ============================================================================
# The sharing reads
# ============================================================================


async def _shared_entry(
    production_backends: Any,  # boundary: the backends map
    sharing: UnifiedSharingService,
    owner: UserUID,
    viewer: UserUID,
    slug: str,
) -> UserEntry:
    entry = await _create(
        production_backends["user_entry_backend"],
        UserEntry(
            uid=f"ue.{MARK}.{slug}",
            title=f"{MARK} {slug}",
            user_uid=owner,
            embedding=VECTOR,
            metadata=METADATA,
        ),
    )
    shared = await sharing.share(entry.uid, owner, viewer, require_co_membership=False)
    assert shared.is_ok, shared
    return entry


async def test_the_sharing_reads_answer_the_entry_as_its_model(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    owner = await _user(neo4j_driver, f"{MARK}_owner")
    viewer = await _user(neo4j_driver, f"{MARK}_viewer")
    sharing = UnifiedSharingService(backend=production_backends["sharing_backend"])
    entry = await _shared_entry(production_backends, sharing, owner, viewer, "shared")

    with_me = await sharing.get_shared_with_me(viewer)
    by_me = await sharing.get_shared_by_me(owner)

    for found in (with_me, by_me):
        assert found.is_ok, found
        (item,) = found.value
        read = item["entity"]
        assert type(read) is UserEntry
        assert read.uid == entry.uid
        assert read.embedding == VECTOR
        assert read.visibility is entry.visibility
        assert isinstance(read.metadata, MappingProxyType)
        assert dict(read.metadata) == METADATA
    assert with_me.value[0]["sharer_uid"] == owner
    assert [user["uid"] for user in by_me.value[0]["users"]] == [viewer]


@pytest.mark.stores_unreadable_value(
    "a shared entry stores a visibility no Visibility names: the backend's refusal is under test"
)
async def test_a_refused_shared_entry_fails_both_sharing_reads_as_a_result(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    owner = await _user(neo4j_driver, f"{MARK}_refused_owner")
    viewer = await _user(neo4j_driver, f"{MARK}_refused_viewer")
    sharing = UnifiedSharingService(backend=production_backends["sharing_backend"])
    await _shared_entry(production_backends, sharing, owner, viewer, "sound")
    stray = await _shared_entry(production_backends, sharing, owner, viewer, "stray")
    await _set(neo4j_driver, stray.uid, "visibility", f"{MARK}-stray")

    _refused(await sharing.get_shared_with_me(viewer), "visibility")
    _refused(await sharing.get_shared_by_me(owner), "visibility")


# ============================================================================
# The cited-resources reads
# ============================================================================


async def _cited(
    production_backends: Any,  # boundary: the backends map
    neo4j_driver: AsyncDriver,
    source_uid: str,
    slug: str,
    locator: str | int | None,
) -> Resource:
    resource = await _create(
        production_backends["resource_backend"],
        Resource(
            uid=f"resource.{MARK}.{slug}",
            title=f"{MARK} {slug}",
            author="An Author",
            publication_year=1999,
            visibility=Visibility.PRIVATE,
            embedding=VECTOR,
            metadata=METADATA,
        ),
    )
    await _cypher(
        neo4j_driver,
        f"MATCH (s:Entity {{uid: $source}}), (r:Entity {{uid: $resource}}) "
        f"CREATE (s)-[:{RelationshipName.CITES_RESOURCE.value} {{locator: $locator}}]->(r)",
        source=source_uid,
        resource=resource.uid,
        locator=locator,
    )
    return resource


async def test_the_cited_resources_reads_answer_each_resource_as_its_model_with_its_locator(
    services, production_backends, neo4j_driver, clean_neo4j
) -> None:
    step = await _create(
        production_backends["ps_backend"], PathStep(uid=f"ps.{MARK}.step", title=f"{MARK} step")
    )
    ku = await _create(
        production_backends["ku_backend"], Ku(uid=f"ku.{MARK}.ku", title=f"{MARK} ku")
    )
    chapter = await _cited(production_backends, neo4j_driver, step.uid, "chapter", "ch. 4")
    whole = await _cited(production_backends, neo4j_driver, ku.uid, "whole", None)
    ku_service = KuService(backend=production_backends["ku_backend"], graph_intel=MagicMock())

    by_step = await services.ps.get_cited_resources(step.uid)
    by_ku = await ku_service.get_cited_resources(ku.uid)
    for_askesis = await ContextRetriever(
        ps_backend=production_backends["ps_backend"]
    )._fetch_cited_resources([step.uid, ku.uid])

    assert by_step.is_ok, by_step
    assert by_ku.is_ok, by_ku
    assert [(row["resource"].uid, row["locator"]) for row in by_step.value] == [
        (chapter.uid, "ch. 4")
    ]
    assert [(row["resource"].uid, row["locator"]) for row in by_ku.value] == [(whole.uid, None)]
    assert [resource.uid for resource in for_askesis] == [chapter.uid, whole.uid]
    for read in (by_step.value[0]["resource"], by_ku.value[0]["resource"], *for_askesis):
        assert type(read) is Resource
        assert read.author == "An Author"
        assert read.publication_year == 1999
        assert read.embedding == VECTOR
        assert read.visibility is Visibility.PRIVATE
        assert isinstance(read.metadata, MappingProxyType)
        assert dict(read.metadata) == METADATA


async def test_a_locator_stored_as_a_number_reads_as_its_text(
    services, production_backends, neo4j_driver, clean_neo4j
) -> None:
    """An unquoted ``locator: 42`` in an edge file is stored as a number; the citation keeps it."""
    step = await _create(
        production_backends["ps_backend"],
        PathStep(uid=f"ps.{MARK}.numbered", title=f"{MARK} numbered"),
    )
    ku = await _create(
        production_backends["ku_backend"], Ku(uid=f"ku.{MARK}.numbered", title=f"{MARK} numbered")
    )
    page = await _cited(production_backends, neo4j_driver, step.uid, "page", 42)
    chapter = await _cited(production_backends, neo4j_driver, step.uid, "chapter", "ch. 4")
    await _cypher(
        neo4j_driver,
        f"MATCH (k:Entity {{uid: $ku}}), (r:Entity {{uid: $resource}}) "
        f"CREATE (k)-[:{RelationshipName.CITES_RESOURCE.value} {{locator: 42}}]->(r)",
        ku=ku.uid,
        resource=page.uid,
    )
    ku_service = KuService(backend=production_backends["ku_backend"], graph_intel=MagicMock())

    by_step = await services.ps.get_cited_resources(step.uid)
    by_ku = await ku_service.get_cited_resources(ku.uid)

    assert by_step.is_ok, by_step
    assert by_ku.is_ok, by_ku
    assert {(row["resource"].uid, row["locator"]) for row in by_step.value} == {
        (page.uid, "42"),
        (chapter.uid, "ch. 4"),
    }
    assert [(row["resource"].uid, row["locator"]) for row in by_ku.value] == [(page.uid, "42")]


@pytest.mark.stores_unreadable_value(
    "a cited resource stores a visibility no Visibility names: the backend's refusal is under test"
)
async def test_a_refused_cited_resource_fails_the_list_and_askesis_cites_nothing(
    services, production_backends, neo4j_driver, clean_neo4j
) -> None:
    step = await _create(
        production_backends["ps_backend"],
        PathStep(uid=f"ps.{MARK}.refused", title=f"{MARK} refused"),
    )
    ku = await _create(
        production_backends["ku_backend"], Ku(uid=f"ku.{MARK}.refused", title=f"{MARK} refused")
    )
    await _cited(production_backends, neo4j_driver, step.uid, "sound", None)
    stray = await _cited(production_backends, neo4j_driver, step.uid, "stray", None)
    await _cypher(
        neo4j_driver,
        f"MATCH (k:Entity {{uid: $ku}}), (r:Entity {{uid: $resource}}) "
        f"CREATE (k)-[:{RelationshipName.CITES_RESOURCE.value}]->(r)",
        ku=ku.uid,
        resource=stray.uid,
    )
    await _set(neo4j_driver, stray.uid, "visibility", f"{MARK}-stray")
    ku_service = KuService(backend=production_backends["ku_backend"], graph_intel=MagicMock())

    _refused(await services.ps.get_cited_resources(step.uid), "visibility")
    _refused(await ku_service.get_cited_resources(ku.uid), "visibility")
    assert (
        await ContextRetriever(ps_backend=production_backends["ps_backend"])._fetch_cited_resources(
            [step.uid]
        )
        == []
    )
