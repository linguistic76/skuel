"""An instant's day is its day in the zone, at the doors and in the graph (UTC arc, PR 3b).

Three parts, each in a process on UTC, on America/Vancouver and on Asia/Bangkok, the
default zone being America/Vancouver — so a read that takes a stamp's digits for its
day, or a client's wall clock for the host's, is red:

- **The ingest door** reads an authored offset-less ``created_at`` on the vault
  owner's clock (the sync's ``zone_scope``) and a bare day as that day's first
  instant there; the task creation rule then dates the task on the day the
  instant falls on for the owner. A door that read a naive value as UTC would
  store ``01:00`` in Bangkok seven hours late.
- **What a file's day and time feed.** A choice's ``decision_deadline`` and
  ``decided_at`` and a habit's ``started_at`` and ``last_completed`` are read on the
  same clock, and every reader of one answers the day the author wrote, for an
  owner west of UTC and for one east of it: a deadline is not past on its day, a
  streak runs on from the day the habit was last kept.
- **The graph's reads** compare a stored instant with a day's bounds in the zone
  (``local_day_bounds``), never with the digits' own
  ``YYYY-MM-DD``: a habit completed at 20:00 in Vancouver (03:00Z the next day)
  is in that Vancouver day's window, and a Bangkok user's deadline at 05:00 on
  the 28th (22:00Z on the 27th) does not need deciding by the 27th. The deadline
  is written through the client door (``ClientDateTime``), which reads the
  user's ``datetime-local`` wall clock in their zone.

Rows come from the real writers (the ingest door, ``record_completion``,
``create_choice``), and each test reads its premise back raw.

See: /docs/roadmap/done/utc-instants-arc.md § PR 3
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
import time_machine
from fasthtml.common import to_xml

from adapters.infrastructure.event_bus import InMemoryEventBus
from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from adapters.persistence.neo4j.user_context_queries import UserContextQueryExecutor
from core.models.choice.choice import Choice
from core.models.choice.choice_request import ChoiceCreateRequest
from core.models.habit.adherence import inception_day
from core.models.habit.habit import Habit
from core.models.type_hints import UserUID
from core.models.user.user import User
from core.ports.base_protocols import CrudOperations
from core.services.choices.choices_core_service import ChoicesCoreService
from core.services.choices.choices_search_service import ChoicesSearchService
from core.services.habits.habits_completion_service import HabitsCompletionService
from core.services.habits.habits_search_service import HabitsSearchService
from core.services.user.user_context_builder import UserContextBuilder
from core.services.user_service import UserService
from core.utils.zone_context import zone_scope
from tests.helpers.forced_zone import forced_zone
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from ui.activities.choices_views import ChoiceCard, ChoiceDetailView
from ui.activities.habits_views import HabitDetailView
from ui.today.orchestrator import choice_is_on_day

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]

VANCOUVER = ZoneInfo("America/Vancouver")
BANGKOK = ZoneInfo("Asia/Bangkok")
OWNER_UID = seed_user_uid("test_integration")  # seeded by the ensure_test_users fixture

_RUN_ID = uuid.uuid4().hex[:8]


@pytest.fixture(params=["UTC", "America/Vancouver", "Asia/Bangkok"])
def host(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The process's own zone, which decides nothing; the default zone is Vancouver."""
    monkeypatch.delenv("SKUEL_TIMEZONE", raising=False)
    with forced_zone(request.param):
        yield


async def _raw(neo4j_driver, query: str, **params: object) -> list[dict[str, object]]:
    async with neo4j_driver.session() as session:
        result = await session.run(query, **params)
        return [record.data() async for record in result]


# ---------------------------------------------------------------------------
# The ingest door
# ---------------------------------------------------------------------------


@pytest.fixture
def door(neo4j_driver):
    """The real ingestion service (CORE-tier shape: no bus, nothing to publish)."""

    return build_ingestion_service(
        driver=neo4j_driver,
        ingestion_backend=build_production_backends(neo4j_driver)["ingestion_backend"],
        default_user_uid=INGESTION_TEST_OWNER,
    )


def _task_file(directory: Path, slug: str, created_at: str) -> Path:
    path = directory / f"{slug}.md"
    path.write_text(
        f"---\ntype: task\nuid: task.{slug}\ntitle: {slug}\nuser_uid: {OWNER_UID}\n"
        f"created_at: {created_at}\n---\n\nBody of {slug}.\n"
    )
    return path


async def _ingested(neo4j_driver, uid: str) -> dict[str, object]:
    rows = await _raw(
        neo4j_driver,
        "MATCH (n:Task {uid: $uid}) RETURN n.created_at AS created_at, "
        "valueType(n.created_at) AS created_type, n.due_date AS due_date",
        uid=uid,
    )
    assert len(rows) == 1, f"{uid} is not in the graph"
    return rows[0]


@pytest.mark.usefixtures("host")
class TestTheIngestDoorReadsTheOwnersClock:
    async def test_an_offset_less_created_at_is_the_owners_wall_clock(
        self, clean_neo4j, neo4j_driver, door, tmp_path: Path
    ) -> None:
        """01:00 on the 27th in Bangkok is 18:00Z on the 26th; the task is due on
        the owner's 27th, though its UTC digits say the 26th."""
        slug = f"bangkok-small-hours-{_RUN_ID}"
        with zone_scope(BANGKOK):
            assert (await door.ingest_file(_task_file(tmp_path, slug, "2026-09-27T01:00:00"))).is_ok

        node = await _ingested(neo4j_driver, f"task.{slug}")
        assert str(node["created_type"]).startswith("STRING")
        assert node["created_at"] == "2026-09-26T18:00:00Z"
        assert node["due_date"] == "2026-09-27"

    async def test_a_bare_day_is_its_first_instant_in_the_owners_zone(
        self, clean_neo4j, neo4j_driver, door, tmp_path: Path
    ) -> None:
        slug = f"vancouver-bare-day-{_RUN_ID}"
        with zone_scope(VANCOUVER):
            assert (await door.ingest_file(_task_file(tmp_path, slug, "2026-09-27"))).is_ok

        node = await _ingested(neo4j_driver, f"task.{slug}")
        assert node["created_at"] == "2026-09-27T07:00:00Z"
        assert node["due_date"] == "2026-09-27"

    async def test_an_offset_bearing_created_at_keeps_its_instant(
        self, clean_neo4j, neo4j_driver, door, tmp_path: Path
    ) -> None:
        """20:00 on the 27th in Vancouver (03:00Z on the 28th): due on the owner's
        27th, not on the UTC day of the stored digits."""
        slug = f"vancouver-evening-{_RUN_ID}"
        with zone_scope(VANCOUVER):
            assert (
                await door.ingest_file(_task_file(tmp_path, slug, "2026-09-27T20:00:00-07:00"))
            ).is_ok

        node = await _ingested(neo4j_driver, f"task.{slug}")
        assert node["created_at"] == "2026-09-28T03:00:00Z"
        assert node["due_date"] == "2026-09-27"


# ---------------------------------------------------------------------------
# What a choice's and a habit's file dates
# ---------------------------------------------------------------------------

DAY = date(2026, 9, 28)
EVE, MORROW = DAY - timedelta(days=1), DAY + timedelta(days=1)

# The moments a choice's or a habit's file dates of its own, by the kind that holds each.
_DATED = (
    ("choice", "decision_deadline"),
    ("choice", "decided_at"),
    ("habit", "started_at"),
    ("habit", "last_completed"),
)

# What a file says, and the text stored for an owner in each zone.
_STORED = {
    VANCOUVER: {
        "2026-09-28": "2026-09-28T07:00:00Z",
        "2026-09-28 17:00": "2026-09-29T00:00:00Z",
        "2026-09-28T17:00:00": "2026-09-29T00:00:00Z",
        "2026-09-28T17:00:00-05:00": "2026-09-28T22:00:00Z",
    },
    BANGKOK: {
        "2026-09-28": "2026-09-27T17:00:00Z",
        "2026-09-28 17:00": "2026-09-28T10:00:00Z",
        "2026-09-28T17:00:00": "2026-09-28T10:00:00Z",
        "2026-09-28T17:00:00-05:00": "2026-09-28T22:00:00Z",
    },
}

IN_EACH_OWNERS_ZONE = pytest.mark.parametrize("zone", [VANCOUVER, BANGKOK], ids=str)


def _activity_file(directory: Path, kind: str, slug: str, *lines: str) -> str:
    """Write a vault file of ``kind``; returns its uid."""
    uid = f"{kind}.{slug}"
    frontmatter = (f"type: {kind}", f"uid: {uid}", f"title: {slug}", f"user_uid: {OWNER_UID}")
    (directory / f"{kind}-{slug}.md").write_text(
        "\n".join(["---", *frontmatter, *lines, "---", "", f"Body of {slug}.", ""])
    )
    return uid


async def _get[T: (Choice, Habit)](backend: CrudOperations[T], uid: str) -> T:
    """The stored entity, read through its model."""
    read = await backend.get(uid)
    assert read.is_ok and read.value is not None, read
    return read.value


@contextmanager
def _on(day: date, zone: ZoneInfo) -> Iterator[None]:
    """Ten in the morning of ``day`` on the owner's clock. The instant is handed over as a
    number, which moves the clock alone and leaves the process's zone where it is."""
    moment = datetime.combine(day, time(10), tzinfo=zone)
    with zone_scope(zone), time_machine.travel(moment.timestamp(), tick=False):
        yield


@pytest.mark.usefixtures("host", "clean_neo4j")
@IN_EACH_OWNERS_ZONE
class TestWhatAFileDatesIsReadOnTheOwnersClock:
    async def test_each_moment_is_stored_as_one_utc_text(
        self, neo4j_driver, door, tmp_path: Path, zone: ZoneInfo
    ) -> None:
        """A bare day is its first instant in the owner's zone, a time without an offset is
        the owner's wall clock, and a time with one keeps its instant. The model reads that
        moment back, and a forced re-sync writes the same text."""
        expected: dict[tuple[str, str], str] = {}
        for kind, name in _DATED:
            for n, (written, stored) in enumerate(_STORED[zone].items()):
                slug = f"{name.replace('_', '-')}-{n}"
                uid = _activity_file(tmp_path, kind, slug, f"{name}: {written}")
                expected[uid, name] = stored
        backends = build_production_backends(neo4j_driver)
        choices, habits = backends["choices_backend"], backends["habits_backend"]

        for _ in ("the first sync", "a forced one"):
            with zone_scope(zone):
                synced = await door.ingest_directory(
                    tmp_path, ingestion_mode="incremental", force=True
                )
            assert synced.is_ok and not synced.value.errors, synced
            assert synced.value.files_ingested == len(expected)
            rows = await _raw(
                neo4j_driver,
                "UNWIND $keys AS key MATCH (n:Entity {uid: key[0]}) "
                "RETURN n.uid AS uid, key[1] AS name, n[key[1]] AS stored",
                keys=[list(key) for key in expected],
            )
            assert {(row["uid"], row["name"]): row["stored"] for row in rows} == expected

        for (uid, name), stored in expected.items():
            in_a_choice = ("choice", name) in _DATED
            read = await (_get(choices, uid) if in_a_choice else _get(habits, uid))
            assert getattr(read, name) == datetime.fromisoformat(stored)

    @pytest.mark.parametrize("written", [f"{DAY}", f"{DAY} 17:00"])
    async def test_a_deadline_is_not_past_on_the_day_it_names(
        self, neo4j_driver, door, tmp_path: Path, zone: ZoneInfo, written: str
    ) -> None:
        """On its day the choice is the day's, its card prints the day and not "overdue",
        and no read counts it late. The day after, all of them do."""
        uid = _activity_file(
            tmp_path, "choice", "due", "status: draft", f"decision_deadline: {written}"
        )
        backend = build_production_backends(neo4j_driver)["choices_backend"]
        search = ChoicesSearchService(backend=backend)
        with zone_scope(zone):
            assert (await door.ingest_file(tmp_path / "choice-due.md")).is_ok
            choice = await _get(backend, uid)
            assert [d for d in (EVE, DAY, MORROW) if choice_is_on_day(choice, d)] == [DAY]
            by_the_eve = await backend.get_choices_needing_decision(OWNER_UID, EVE.isoformat())
            by_the_day = await backend.get_choices_needing_decision(OWNER_UID, DAY.isoformat())
        assert by_the_eve.is_ok and by_the_eve.value == []
        assert by_the_day.is_ok and [c.uid for c in by_the_day.value] == [uid]

        late: dict[date, tuple[bool, list[str], bool]] = {}
        for today in (DAY, MORROW):
            with _on(today, zone):
                overdue = await search.get_overdue(OWNER_UID)
                card = to_xml(ChoiceCard(choice))
                late[today] = (
                    choice.is_deadline_past(),
                    [c.uid for c in overdue.value],
                    "(overdue)" in card,
                )
            assert f"Deadline: {DAY}" in card
        assert late == {DAY: (False, [], False), MORROW: (True, [uid], True)}

    @pytest.mark.parametrize("written", [f"{DAY}", f"{DAY} 05:00", f"{DAY} 20:00"])
    async def test_the_pages_print_the_day_a_decision_or_a_start_names(
        self, neo4j_driver, door, tmp_path: Path, zone: ZoneInfo, written: str
    ) -> None:
        """A decision belongs to the day it names, and a habit began on the day its start
        names: nothing is due before it."""
        decided = _activity_file(
            tmp_path, "choice", "made", "status: active", f"decided_at: {written}"
        )
        begun = _activity_file(tmp_path, "habit", "begun", f"started_at: {written}")
        backends = build_production_backends(neo4j_driver)
        with zone_scope(zone):
            assert (await door.ingest_directory(tmp_path)).is_ok
            choice = await _get(backends["choices_backend"], decided)
            habit = await _get(backends["habits_backend"], begun)

            assert [d for d in (EVE, DAY, MORROW) if choice_is_on_day(choice, d)] == [DAY]
            assert inception_day(habit.started_at, habit.created_at, zone) == DAY
            assert f"<span>{DAY}</span>" in to_xml(ChoiceDetailView(choice, []))
            assert f"<span>{DAY}</span>" in to_xml(HabitDetailView(habit, []))

    @pytest.mark.parametrize(
        ("written", "due", "streak"),
        [
            pytest.param(f"{EVE}", True, 6, id="kept-the-day-before"),
            pytest.param(f"{EVE} 20:00", True, 6, id="kept-the-evening-before"),
            pytest.param(f"{DAY}", False, 5, id="kept-that-day"),
        ],
    )
    async def test_a_streak_runs_on_from_the_day_the_habit_was_last_kept(
        self,
        neo4j_driver,
        door,
        tmp_path: Path,
        zone: ZoneInfo,
        written: str,
        due: bool,
        streak: int,
    ) -> None:
        """A daily habit kept yesterday is due today, and keeping it makes the streak one
        longer; one kept today is not due, and keeping it again leaves the streak."""
        uid = _activity_file(
            tmp_path,
            "habit",
            "kept",
            "status: active",
            "recurrence_pattern: daily",
            "current_streak: 5",
            "best_streak: 5",
            f"last_completed: {written}",
        )
        backends = build_production_backends(neo4j_driver)
        habits = backends["habits_backend"]
        with _on(DAY, zone):
            assert (await door.ingest_file(tmp_path / "habit-kept.md")).is_ok
            due_today = await HabitsSearchService(backend=habits).get_user_due_today(OWNER_UID)
            kept = await HabitsCompletionService(
                habits, backends["habit_completions_backend"]
            ).record_completion(uid, OWNER_UID)
        assert due_today.is_ok and kept.is_ok, (due_today, kept)

        assert [h.uid for h in due_today.value] == ([uid] if due else [])
        assert (await _get(habits, uid)).current_streak == streak

    async def test_a_time_written_without_seconds_is_one_the_graph_can_read(
        self, neo4j_driver, door, tmp_path: Path, zone: ZoneInfo
    ) -> None:
        """``2026-09-28 09:00`` is text to YAML and no moment to Cypher's ``datetime()``,
        which ends the whole statement on it. One file so written leaves its owner's
        pending choices, habits and context readable."""
        _activity_file(tmp_path, "choice", "open", f"decision_deadline: {DAY} 09:00")
        decided = _activity_file(
            tmp_path,
            "choice",
            "closed",
            "status: active",
            "created_at: 2020-01-01",
            f"decided_at: {DAY} 09:00",
        )
        _activity_file(
            tmp_path, "habit", "kept", "current_streak: 2", f"last_completed: {DAY} 09:00"
        )
        backends = build_production_backends(neo4j_driver)
        with zone_scope(zone):
            assert (await door.ingest_directory(tmp_path)).is_ok
            pending = await backends["choices_backend"].get_pending_choices(OWNER_UID)
            habits = await backends["habits_backend"].get_active_habits_prioritized(OWNER_UID, [])
        context = await UserContextBuilder(
            UserContextQueryExecutor(Neo4jQueryExecutor(neo4j_driver))
        ).build_rich_user_context(
            OWNER_UID, User(uid=OWNER_UID, title="owner", email="owner@test.com")
        )

        assert pending.is_ok and [c.uid for c in pending.value] == ["choice.open"], pending
        assert habits.is_ok and [h.uid for h in habits.value] == ["habit.kept"], habits
        assert context.is_ok and decided in context.value.resolved_choice_uids, context


# ---------------------------------------------------------------------------
# The graph's reads
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def users(neo4j_driver, clean_neo4j, user_service) -> AsyncIterator[UserService]:
    """The real UserService; removes the users the test registered."""
    yield user_service
    async with neo4j_driver.session() as session:
        await session.run(
            # A user uid is generated, so the run's users are found by username.
            "MATCH (u:User) WHERE u.title ENDS WITH $run_id DETACH DELETE u",
            run_id=_RUN_ID,
        )


async def _register(users: UserService, tag: str, zone: str | None = None) -> UserUID:
    created = await users.create_user(f"days_{tag}_{_RUN_ID}")
    assert created.is_ok, created
    uid = created.value.uid
    if zone is not None:
        chosen = await users.update_preferences(uid, {"timezone": zone})
        assert chosen.is_ok, chosen
    return uid


async def _zone_of(users: UserService, uid: UserUID) -> ZoneInfo:
    zone = await users.get_user_zone(uid)
    assert zone.is_ok, zone
    return zone.value


@pytest.mark.usefixtures("host")
class TestAnInstantsDayInTheGraph:
    async def test_a_vancouver_evening_completion_is_in_that_days_window(
        self, neo4j_driver, users
    ) -> None:
        uid = await _register(users, "habit_window")
        zone = await _zone_of(users, uid)
        assert zone == VANCOUVER
        backends = build_production_backends(neo4j_driver)
        habits = backends["habits_backend"]
        completions = HabitsCompletionService(
            habits,
            backends["habit_completions_backend"],
        )
        habit_uid = f"habit.evening-{_RUN_ID}"
        created = await habits.create(Habit(uid=habit_uid, title="Evening walk", user_uid=uid))
        assert created.is_ok, created

        # 20:00 on the 27th in Vancouver: 03:00Z on the 28th.
        moment = datetime(2026, 9, 28, 3, 0, tzinfo=UTC)
        with zone_scope(zone):
            recorded = await completions.record_completion(habit_uid, uid, completed_at=moment)
        assert recorded.is_ok, recorded
        stored = await _raw(
            neo4j_driver,
            "MATCH (c:HabitCompletion {habit_uid: $habit_uid}) RETURN c.completed_at AS at",
            habit_uid=habit_uid,
        )
        assert [row["at"] for row in stored] == ["2026-09-28T03:00:00+00:00"]

        with zone_scope(zone):
            on_the_27th = await completions.get_completions_for_habit(
                habit_uid, start_date=date(2026, 9, 27), end_date=date(2026, 9, 27)
            )
            on_the_28th = await completions.get_completions_for_habit(
                habit_uid, start_date=date(2026, 9, 28), end_date=date(2026, 9, 28)
            )
        assert on_the_27th.is_ok and on_the_28th.is_ok
        assert len(on_the_27th.value) == 1
        assert on_the_28th.value == []

    async def test_a_bangkok_deadline_is_on_the_bangkok_day(self, neo4j_driver, users) -> None:
        uid = await _register(users, "choice_deadline", zone="Asia/Bangkok")
        zone = await _zone_of(users, uid)
        assert zone == BANGKOK
        backend = build_production_backends(neo4j_driver)["choices_backend"]
        service = ChoicesCoreService(backend=backend, event_bus=InMemoryEventBus())

        # The user types 05:00 on the 28th into a datetime-local field: on their
        # clock. It is 22:00Z on the 27th, stored in UTC.
        with zone_scope(zone):
            created = await service.create_choice(
                ChoiceCreateRequest(
                    title="Which offer",
                    description="Decide by dawn",
                    decision_deadline=datetime(2026, 9, 28, 5, 0),
                ),
                uid,
            )
        assert created.is_ok, created
        stored = await _raw(
            neo4j_driver,
            "MATCH (c:Choice {uid: $uid}) RETURN c.decision_deadline AS deadline",
            uid=created.value.uid,
        )
        assert [row["deadline"] for row in stored] == ["2026-09-27T22:00:00+00:00"]

        with zone_scope(zone):
            by_the_27th = await backend.get_choices_needing_decision(uid, "2026-09-27")
            by_the_28th = await backend.get_choices_needing_decision(uid, "2026-09-28")
        assert by_the_27th.is_ok and by_the_28th.is_ok
        assert by_the_27th.value == []
        assert [choice.uid for choice in by_the_28th.value] == [created.value.uid]
