"""Each writer's stamp is aware UTC, in the storage shape its property holds
============================================================================

The real writers run once in a process whose local zone is Asia/Bangkok (UTC+7), and
each property they stamp is then read raw: its stored type, its offset, and how far it is
from the moment the writers ran. In that process a writer that reads the local clock
leaves text with no offset, or a native seven hours ahead — neither is visible while the
process is pinned to UTC.

Two shapes, one per property, and a writer keeps the one it has (R5): text ending in
``+00:00``, or a native ``ZONED DATETIME``. An instant inside a JSON property is read out
of the JSON.

See: /docs/roadmap/utc-instants-arc.md § PR 8,
/docs/decisions/ADR-089-instants-utc-days-in-a-zone.md
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from core.models.choice.choice_request import ChoiceCreateRequest, ChoiceOptionRequest
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.pipeline import Pipeline
from core.models.enums.user_enums import UserRole
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.group.group import Group
from core.models.habit.habit import Habit
from core.models.relationship_names import RelationshipName
from core.models.task.task import Task
from core.models.transcription.transcription import TranscriptionCreateRequest
from core.models.type_hints import EntityUID
from core.models.user_entry.user_entry_request import UserEntryCreateRequest
from core.services.choices.choices_core_service import ChoicesCoreService
from core.services.completion_stamp import status_transition_guard
from core.services.goals.goals_progress_service import GoalsProgressService
from core.services.groups.group_service import GroupService
from core.services.habits.habits_completion_service import HabitsCompletionService
from core.services.ingestion.ingestion_history import IngestionHistoryService
from core.services.lateral_relationships.lateral_relationship_service import (
    LateralRelationshipService,
)
from core.services.lifepath.lifepath_core_service import LifePathCoreService
from core.services.report.activity_report_service import ActivityReportService
from core.services.report.review_queue_service import ReviewQueueService
from core.services.report.teacher_review_service import TeacherReviewService
from core.services.sharing.unified_sharing_service import UnifiedSharingService
from core.services.tasks.tasks_core_service import TasksCoreService
from core.services.transcription.transcription_service import TranscriptionService
from core.services.user_entry.user_entry_service import UserEntryService
from core.utils.zone_context import current_zone
from tests.helpers.forced_zone import forced_zone
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from core.utils.result_simplified import Result

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]

LEARNER = seed_user_uid("stamps_learner")
TEACHER = seed_user_uid("stamps_teacher")
EXERCISE = "ex.stamps"
TEXT = "STRING"
NATIVE = "ZONED DATETIME"


@dataclass(frozen=True)
class Written:
    """What the writers left: the moments they ran between, and the uids they wrote."""

    began: datetime
    ended: datetime
    uids: dict[str, str]


def _ok[T](result: Result[T]) -> T:
    assert result.is_ok, result.expect_error()
    return result.value


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def written(neo4j_driver: AsyncDriver) -> AsyncIterator[Written]:
    """Run each writer once, in a process on Bangkok's clock."""
    clear = "MATCH (n) WHERE n.uid IN $users OR n.user_uid IN $users OR n.owner_uid IN $users "
    users = [LEARNER, TEACHER]
    await neo4j_driver.execute_query(
        "UNWIND $users AS uid CREATE (:User {uid: uid, title: uid, "
        "created_at: datetime(), updated_at: datetime()})",
        users=users,
    )
    uids: dict[str, str] = {}
    began = datetime.now(UTC)
    with forced_zone("Asia/Bangkok"):
        await _run_the_writers(neo4j_driver, uids)
    yield Written(began=began, ended=datetime.now(UTC), uids=uids)
    await neo4j_driver.execute_query(clear + "DETACH DELETE n", users=[*users, EXERCISE])


async def _run_the_writers(driver: AsyncDriver, uids: dict[str, str]) -> None:
    backends = build_production_backends(driver)
    tasks, habits = backends["tasks_backend"], backends["habits_backend"]
    goals, events = backends["goals_backend"], backends["events_backend"]

    # A create, then the two patch doors: a plain update and a guarded one.
    for name in ("one", "two"):
        uids[name] = f"task.stamps-{name}"
        _ok(await tasks.create(Task(uid=uids[name], user_uid=LEARNER, title=name)))
    _ok(await tasks.update_relationship_access(LEARNER, EntityUID(uids["one"])))
    _ok(
        await LateralRelationshipService(
            backends["lateral_relationship_backend"]
        ).create_lateral_relationship(
            uids["one"],
            uids["two"],
            RelationshipName.BLOCKS,
            user_uid=LEARNER,
            domain_service=TasksCoreService(backend=tasks),
        )
    )

    # The completion moment of each type that stamps one.
    uids.update(habit="habit.stamps", event="event.stamps", closed="choice.stamps-closed")
    _ok(await habits.create(Habit(uid=uids["habit"], user_uid=LEARNER, title="Walk")))
    _ok(await events.create(Event(uid=uids["event"], user_uid=LEARNER, title="Talk")))
    choices = ChoicesCoreService(backend=backends["choices_backend"])
    options = [ChoiceOptionRequest(title="A"), ChoiceOptionRequest(title="B")]
    for name in ("choice", "closed"):
        request = ChoiceCreateRequest(title=name, description="Which way", options=options)
        choice = _ok(await choices.create_choice(request, LEARNER))
        uids[name] = choice.uid
        _ok(await choices.make_decision(choice.uid, choice.options[0].uid))
    _ok(await choices.add_review(uids["choice"], "It held up"))
    _ok(
        await HabitsCompletionService(
            habits, backends["habit_completions_backend"]
        ).record_completion(uids["habit"], LEARNER)
    )
    for entity_type, backend, name in (
        (EntityType.HABIT, habits, "habit"),
        (EntityType.EVENT, events, "event"),
        (EntityType.CHOICE, backends["choices_backend"], "closed"),
    ):
        done = {"status": EntityStatus.COMPLETED.value}
        guard = _ok(status_transition_guard(entity_type, done, zone=current_zone()))
        outcome = _ok(await backend.update_with_status_guard(uids[name], done, guard))
        assert outcome.applied, name

    uids["goal"] = "goal.stamps"
    _ok(await goals.create(Goal(uid=uids["goal"], user_uid=LEARNER, title="Run")))
    _ok(await GoalsProgressService(goals).update_goal_progress(uids["goal"], 40.0))

    # Membership, attendance, submission, shares, a teacher's report.
    uids["group"] = "group.stamps"
    groups = backends["group_backend"]
    _ok(await groups.create(Group(uid=uids["group"], name="Class", owner_uid=TEACHER)))
    await driver.execute_query(
        "MATCH (t:User {uid: $teacher}), (g:Group {uid: $group}) MERGE (t)-[:OWNS]->(g)",
        teacher=TEACHER,
        group=uids["group"],
    )
    _ok(await GroupService(groups).add_member(uids["group"], LEARNER))
    _ok(await events.add_attendee(uids["event"], TEACHER, LEARNER, "guest", "invited"))
    sharing = UnifiedSharingService(backend=backends["sharing_backend"])
    entries = UserEntryService(backend=backends["user_entry_backend"], sharing_service=sharing)
    entry, *_ = _ok(
        await entries.create_entry(
            UserEntryCreateRequest(
                title="Where I grew up",
                content="A river town.",
                pipeline=Pipeline.TEACHER_REVIEW,
                audience=f"teacher:{uids['group']}",
            ),
            LEARNER,
        )
    )
    uids["entry"] = entry.uid
    _ok(await sharing.share_with_group(entry.uid, LEARNER, uids["group"]))
    _ok(await sharing.share(entry.uid, LEARNER, TEACHER))
    # An exercise's own teacher, asked directly: its vault file names them.
    await driver.execute_query(
        "MATCH (t:User {uid: $teacher}) SET t.role = $role "
        "CREATE (:Entity:Exercise {uid: $exercise, entity_type: $kind, title: 'Where', "
        "created_at: datetime(), updated_at: datetime()})-[:REVIEWED_BY]->(t)",
        teacher=TEACHER,
        exercise=EXERCISE,
        role=UserRole.TEACHER.value,
        kind=EntityType.EXERCISE.value,
    )
    _ok(await sharing.submit_to_teacher(EntityUID(entry.uid), LEARNER, TEACHER, EXERCISE))
    review = TeacherReviewService(
        user_entry_backend=backends["user_entry_backend"],
        report_backend=backends["entry_report_backend"],
        exercise_backend=None,  # type: ignore[arg-type]
        group_backend=None,  # type: ignore[arg-type]
        ku_interaction_service=None,  # type: ignore[arg-type]
        report_mastery_service=None,  # type: ignore[arg-type]
        event_bus=None,  # type: ignore[arg-type]
    )
    uids["feedback"] = _ok(await review.submit_report(entry.uid, TEACHER, "Say more."))[
        "report_uid"
    ]

    # An activity review: asked for, written, annotated.
    queue = ReviewQueueService(backends["review_queue_backend"])
    uids["request"] = _ok(await queue.request_review(LEARNER))["uid"]
    activity = ActivityReportService(
        backend=backends["activity_report_backend"],
        context_builder=None,  # type: ignore[arg-type]
        event_bus=None,  # type: ignore[arg-type]
        sharing_service=sharing,
    )
    report = _ok(await activity.submit_report(TEACHER, LEARNER, "A steady week."))
    uids["report"] = report.uid
    _ok(await queue.answer_request(uids["request"], LEARNER, report.uid))
    _ok(await activity.annotate(report.uid, LEARNER, "additive", user_annotation="Agreed"))

    # A vision, a transcription, an ingestion run.
    vision = LifePathCoreService(backend=backends["lifepath_backend"])
    _ok(await vision.save_vision(LEARNER, "Teach by the river", ["teaching"]))
    transcriptions = TranscriptionService(backend=backends["transcription_backend"])
    uids["transcription"] = _ok(
        await transcriptions.create(TranscriptionCreateRequest(audio_file_path="/a.mp3"), LEARNER)
    ).uid
    history = IngestionHistoryService(backends["ingestion_backend"])
    uids["run"] = _ok(await history.create_entry("file", LEARNER, "/vault/a.md"))
    _ok(await history.update_entry(uids["run"], "completed", {}))


#: What is read: the node, or the relationship, a uid in ``Written.uids`` names.
_NODE = "MATCH (x {uid: $uid})"
_USER = f"MATCH (x:User {{uid: '{LEARNER}'}})"


def _edge(pattern: str) -> str:
    return f"MATCH {pattern}"


#: (the writer's property, what it is read from, the uid's name, the stored shape)
STAMPS: list[tuple[str, str, str, str]] = [
    ("created_at", _edge("(:User)-[x:OWNS]->({uid: $uid})"), "one", TEXT),
    ("last_accessed", _edge("(:User)-[x:OWNS]->({uid: $uid})"), "one", TEXT),
    ("created_at", _edge("({uid: $uid})-[x:BLOCKS]->()"), "one", TEXT),
    ("updated_at", _NODE, "habit", TEXT),
    ("completed_at", _NODE, "habit", TEXT),
    ("last_completed", _NODE, "habit", TEXT),
    ("completed_at", _NODE, "event", TEXT),
    ("completed_at", _NODE, "closed", TEXT),
    ("updated_at", _NODE, "closed", TEXT),
    ("decided_at", _NODE, "choice", TEXT),
    ("completed_at", "MATCH (x:HabitCompletion {habit_uid: $uid})", "habit", TEXT),
    ("last_progress_update", _NODE, "goal", TEXT),
    ("joined_at", _edge("(:User)-[x:MEMBER_OF]->({uid: $uid})"), "group", NATIVE),
    ("joined_at", _edge("(:User)-[x:ATTENDS]->({uid: $uid})"), "event", NATIVE),
    ("submitted_at", _edge("({uid: $uid})-[x:SUBMITTED_TO_GROUP]->()"), "entry", NATIVE),
    ("submitted_at", _edge("({uid: $uid})-[x:SUBMITTED_TO_TEACHER]->()"), "entry", NATIVE),
    ("shared_at", _edge("({uid: $uid})-[x:SHARED_WITH_GROUP]->()"), "entry", NATIVE),
    ("shared_at", _edge("(:User)-[x:SHARES_WITH]->({uid: $uid})"), "entry", NATIVE),
    ("created_at", _NODE, "feedback", NATIVE),
    ("created_at", _NODE, "request", NATIVE),
    ("answered_at", _NODE, "request", NATIVE),
    ("period_end", _NODE, "report", TEXT),
    ("data_cutoff", _NODE, "report", TEXT),
    ("annotation_updated_at", _NODE, "report", NATIVE),
    ("vision_captured_at", _USER, "one", TEXT),
    ("created_at", _NODE, "transcription", TEXT),
    ("started_at", "MATCH (x:IngestionHistory {operation_id: $uid})", "run", NATIVE),
    ("completed_at", "MATCH (x:IngestionHistory {operation_id: $uid})", "run", NATIVE),
]


async def _raw(
    driver: AsyncDriver, match: str, uid: str, key: str
) -> tuple[Any, str]:  # boundary: a raw stored value
    rows = (
        await driver.execute_query(
            f"{match} RETURN DISTINCT x[$key] AS value, valueType(x[$key]) AS type",
            uid=uid,
            key=key,
        )
    ).records
    assert len(rows) == 1, (match, uid, [dict(row) for row in rows])
    return rows[0]["value"], rows[0]["type"]


@pytest.mark.parametrize(
    ("key", "match", "name", "shape"),
    STAMPS,
    ids=[f"{key}-{match.removeprefix('MATCH ')}-{name}" for key, match, name, _ in STAMPS],
)
async def test_the_stamp_is_the_moment_it_was_written_in_utc(
    neo4j_driver: AsyncDriver, written: Written, key: str, match: str, name: str, shape: str
) -> None:
    value, stored_type = await _raw(neo4j_driver, match, written.uids[name], key)

    assert stored_type.startswith(shape), (stored_type, value)
    stamp = datetime.fromisoformat(value) if shape == TEXT else value.to_native()
    assert stamp.utcoffset() == timedelta(0), value
    assert written.began <= stamp <= written.ended, value


@pytest.mark.parametrize(
    ("name", "key", "field"),
    [("goal", "progress_history", "date"), ("choice", "reviews", "reviewed_at")],
)
async def test_a_stamp_inside_a_json_list_names_its_offset(
    neo4j_driver: AsyncDriver, written: Written, name: str, key: str, field: str
) -> None:
    value, _ = await _raw(neo4j_driver, _NODE, written.uids[name], key)

    stamp = datetime.fromisoformat(json.loads(value)[-1][field])
    assert stamp.utcoffset() == timedelta(0), value
    assert written.began <= stamp <= written.ended, value


async def test_a_trailing_reports_start_is_its_window_before_its_end(
    neo4j_driver: AsyncDriver, written: Written
) -> None:
    start, _ = await _raw(neo4j_driver, _NODE, written.uids["report"], "period_start")
    end, _ = await _raw(neo4j_driver, _NODE, written.uids["report"], "period_end")

    assert start.endswith("+00:00"), start
    assert datetime.fromisoformat(end) - datetime.fromisoformat(start) == timedelta(days=7)
