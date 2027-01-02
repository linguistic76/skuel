"""
The vault door honours ADR-087's status contract (arc PR-3).
=============================================================

The bulk upsert ``MERGE``s rather than going through
``update_with_status_guard``, so the primitive's three jobs were all skipped at
the ingest doors: no completion event, no reopen-clear, and no way to tell a
genuine transition from a re-ingest. The node template now reads each node's
prior status between the ``MERGE`` and the property write — under the node's
write-lock, which is the point — and the post-persist step acts on it.

These tests drive the REAL doors (``ingest_file`` and ``ingest_directory``)
against a real graph, because the post-persist seam is exactly where the wiring
can be absent and still look correct from a hand-built backend call.

Pinned:

- a file that arrives ``completed`` publishes one completion event carrying its
  authored ``✅`` date as ``occurred_at``;
- re-ingesting it — including under ``--force``, which re-processes unchanged
  files — publishes ZERO. Without prior-status honesty the feature would be
  worse than the gap it closes;
- a file edited ``completed`` → ``in_progress`` has its completion stamp
  removed and publishes one ``TaskReopened`` (the user context is invalidated on it) and
  no completion — and re-ingesting the now-open file publishes nothing;
- a file authored open BESIDE a stamp loses that stamp on its FIRST ingest,
  where no prior status exists and no transition can be read — and a completed
  file in the same sync keeps its own;
- both doors behave identically;
- Habit gets the stamp-clear and no event;
- the post-write read the events are built from: what each stored shape answers
  (``docs/roadmap/done/dto-tier-retirement.md`` § Stage 8c's census), that a node the
  read refuses loses its own event and the batch's others are published, and that
  the node is read as it stands at read time.

Requires: Docker running with Neo4j testcontainer.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from structlog.testing import capture_logs

from core.events import (
    CalendarEventCompleted,
    GoalAchieved,
    GoalReopened,
    TaskCompleted,
    TaskReopened,
)
from core.models.enums.entity_enums import EntityType
from core.services.completion_stamp import COMPLETION_FIELDS
from core.utils.timestamp_helpers import as_utc
from core.utils.zone_context import zone_scope
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.laptop_clock import laptop_wall
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid

OWNER_UID = seed_user_uid("test_integration")  # seeded by the ensure_test_users fixture


class _CapturingBus:
    """Records every published event; the ingestion service only publishes.

    ``edge_probe`` lets a test observe the graph AT THE MOMENT of publication —
    the real bus awaits its subscribers inline, so what the graph holds here is
    exactly what a subscriber would see.
    """

    def __init__(self) -> None:
        self.published: list[Any] = []
        self.probes: list[Any] = []
        self.edge_probe: Any = None

    async def publish_async(self, event: Any) -> None:
        self.published.append(event)
        if self.edge_probe is not None:
            self.probes.append((type(event).__name__, await self.edge_probe()))

    def completions(self, event_class: type) -> list[Any]:
        return [e for e in self.published if isinstance(e, event_class)]


@pytest.fixture
def bus() -> _CapturingBus:
    return _CapturingBus()


@pytest.fixture
def door(neo4j_driver, bus: _CapturingBus):
    """A real ingestion service with a capturing bus (FULL-tier shape).

    The tracker is wired because the tracked ingestion modes — and ``force``,
    which only has meaning under tracking — are where the re-ingest pins live.
    """

    return build_ingestion_service(
        driver=neo4j_driver,
        event_bus=bus,
        ingestion_backend=build_production_backends(neo4j_driver)["ingestion_backend"],
        default_user_uid=INGESTION_TEST_OWNER,
    )


def _write(directory: Path, slug: str, frontmatter: str, entity_type: str = "task") -> Path:
    path = directory / f"{slug}.md"
    path.write_text(
        f"---\ntype: {entity_type}\nuid: {entity_type}.{slug}\n"
        f"title: {slug}\nuser_uid: {OWNER_UID}\n{frontmatter}---\n\nBody of {slug}.\n"
    )
    return path


async def _prop(neo4j_driver, uid: str, prop: str) -> Any:
    async with neo4j_driver.session() as session:
        result = await session.run(
            f"MATCH (n:Entity {{uid: $uid}}) RETURN n.{prop} AS value", {"uid": uid}
        )
        record = await result.single()
        return record["value"] if record else None


# ---------------------------------------------------------------------------
# the single-file door
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
# The authored ✅ day widens to its first instant in the owner's zone (the
# laptop's case, on the default), held on the stored (UTC) clock.
@pytest.mark.usefixtures("laptop_zone")
async def test_file_arriving_completed_publishes_once(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The gap this arc closes: a vault-authored completed task cascades."""
    path = _write(tmp_path, "vault-status-born", "status: completed\ncompletion_date: 2026-03-04\n")

    assert (await door.ingest_file(path)).is_ok

    (event,) = bus.completions(TaskCompleted)
    assert event.task_uid == "task.vault-status-born"
    assert event.user_uid == OWNER_UID
    # The authored ✅ date, not the ingest moment
    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 4, 0, 0))


@pytest.mark.asyncio
async def test_reingesting_the_same_completed_file_is_silent(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """Prior status is read under the write-lock, so a repeat is not a transition."""
    path = _write(
        tmp_path, "vault-status-repeat", "status: completed\ncompletion_date: 2026-03-04\n"
    )

    assert (await door.ingest_file(path)).is_ok
    assert len(bus.completions(TaskCompleted)) == 1

    assert (await door.ingest_file(path)).is_ok
    assert len(bus.completions(TaskCompleted)) == 1, "a re-ingest must not re-announce"


@pytest.mark.asyncio
async def test_editing_a_file_out_of_completed_clears_the_stamp(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The reopen half: the stamp is non-null exactly when the entity is completed."""
    _write(tmp_path, "vault-status-reopen", "status: completed\ncompletion_date: 2026-03-04\n")
    path = tmp_path / "vault-status-reopen.md"
    assert (await door.ingest_file(path)).is_ok
    assert await _prop(neo4j_driver, "task.vault-status-reopen", "completion_date") is not None

    _write(tmp_path, "vault-status-reopen", "status: in_progress\n")
    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "task.vault-status-reopen", "completion_date") is None
    assert len(bus.completions(TaskCompleted)) == 1, "a reopen publishes no completion"
    (reopened,) = bus.completions(TaskReopened)
    assert (reopened.task_uid, reopened.user_uid) == ("task.vault-status-reopen", OWNER_UID)

    # The prior is now open, so the same open file is no transition.
    assert (await door.ingest_file(path)).is_ok
    assert len(bus.completions(TaskReopened)) == 1, "a repeat is not a reopen"


@pytest.mark.asyncio
async def test_reopen_clears_a_stamp_the_file_still_carries(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """A stale ``completion_date:`` left in the frontmatter must not survive the reopen.

    The upsert's ``n += props`` re-writes whatever the file declares, so the
    clear has to run after the property write, not instead of it.
    """
    _write(tmp_path, "vault-status-stale", "status: completed\ncompletion_date: 2026-03-04\n")
    path = tmp_path / "vault-status-stale.md"
    assert (await door.ingest_file(path)).is_ok

    _write(tmp_path, "vault-status-stale", "status: in_progress\ncompletion_date: 2026-03-04\n")
    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "task.vault-status-stale", "completion_date") is None


@pytest.mark.asyncio
async def test_a_file_that_is_not_completed_publishes_nothing(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    path = _write(tmp_path, "vault-status-open", "status: in_progress\n")

    assert (await door.ingest_file(path)).is_ok

    assert bus.completions(TaskCompleted) == []


@pytest.mark.asyncio
async def test_a_new_file_authored_open_with_a_stamp_is_cleared(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The first-ingest shape: a create has no prior, so no transition exists.

    ``status: in_progress`` beside a leftover ``completion_date:`` leaves the
    entity open, so the stamp goes — the clear is decided from the status the
    entity ends up holding, which is knowable for a create, and not from a
    transition, which a create cannot have. The file itself is ingested: the
    vault is the source of truth for user data, so the door tidies the line
    rather than rejecting the note.
    """
    path = _write(
        tmp_path, "vault-status-born-open", "status: in_progress\ncompletion_date: 2026-03-04\n"
    )

    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "task.vault-status-born-open", "status") == "active"
    assert await _prop(neo4j_driver, "task.vault-status-born-open", "completion_date") is None
    assert bus.completions(TaskCompleted) == []


@pytest.mark.asyncio
async def test_re_ingesting_that_file_clears_the_stamp_again(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The line stays in the file, so ``n += props`` re-writes the stamp every sync.

    A clear that only ran on the first ingest would leave the second one
    stranded — which is the shape a transition-gated clear produces.
    """
    path = _write(
        tmp_path, "vault-status-born-again", "status: in_progress\ncompletion_date: 2026-03-04\n"
    )
    assert (await door.ingest_file(path)).is_ok
    assert await _prop(neo4j_driver, "task.vault-status-born-again", "completion_date") is None

    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "task.vault-status-born-again", "completion_date") is None


@pytest.mark.asyncio
async def test_the_directory_door_spares_the_completed_files_in_the_same_sync(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The clear is per-entity, decided from the status each one ends up holding.

    A sync carrying both shapes must tidy only the open one — an over-wide clear
    would strip the stamp off every completed file in the vault, breaking the
    same invariant from the other side.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(vault, "vault-status-mixed-open", "status: in_progress\ncompletion_date: 2026-03-04\n")
    _write(vault, "vault-status-mixed-done", "status: completed\ncompletion_date: 2026-03-05\n")

    assert (await door.ingest_directory(vault, ingestion_mode="incremental")).is_ok

    assert await _prop(neo4j_driver, "task.vault-status-mixed-open", "completion_date") is None
    assert await _prop(neo4j_driver, "task.vault-status-mixed-done", "completion_date") is not None
    (event,) = bus.completions(TaskCompleted)
    assert event.task_uid == "task.vault-status-mixed-done"


@pytest.mark.asyncio
async def test_the_create_marker_never_reaches_the_graph(
    clean_neo4j, neo4j_driver, door, tmp_path: Path
) -> None:
    """Reading the prior status needs MERGE's create/match signal as a property.

    It is removed in the same transaction and must never be committed — a
    surviving ``_ingest_new`` would become a node property on every ingested
    entity, and the flag would then read as a constant on the next sync.
    Checked on both branches: the create (where ``SET n = props`` drops it) and
    the match (where the explicit ``REMOVE`` does).
    """
    path = _write(tmp_path, "vault-status-marker", "status: in_progress\n")

    assert (await door.ingest_file(path)).is_ok
    assert await _prop(neo4j_driver, "task.vault-status-marker", "_ingest_new") is None

    assert (await door.ingest_file(path)).is_ok
    assert await _prop(neo4j_driver, "task.vault-status-marker", "_ingest_new") is None


# ---------------------------------------------------------------------------
# the directory door — including --force
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_force_reingest_of_completed_files_publishes_zero(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The pin that matters most: ``--force`` re-processes unchanged files.

    Without a real prior status every forced sync would re-announce the entire
    vault's completion history to PS engagement auto-complete and the productivity
    stamps.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    for index in range(3):
        _write(
            vault,
            f"vault-status-force-{index}",
            f"status: completed\ncompletion_date: 2026-03-0{index + 1}\n",
        )

    assert (await door.ingest_directory(vault, ingestion_mode="incremental")).is_ok
    assert len(bus.completions(TaskCompleted)) == 3

    forced = await door.ingest_directory(vault, ingestion_mode="incremental", force=True)
    assert forced.is_ok
    assert len(bus.completions(TaskCompleted)) == 3, "--force must not re-announce completions"


@pytest.mark.asyncio
# The authored ✅ day widens to its first instant in the owner's zone (the
# laptop's case, on the default), held on the stored (UTC) clock.
@pytest.mark.usefixtures("laptop_zone")
async def test_directory_door_publishes_a_goal_achievement(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """Goal is the second of the three domains with an entity-completion event."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault,
        "vault-status-goal",
        "status: completed\nachieved_date: 2026-03-04\ncreated_at: '2026-01-01T00:00:00'\n",
        entity_type="goal",
    )

    assert (await door.ingest_directory(vault)).is_ok

    (event,) = bus.completions(GoalAchieved)
    assert event.goal_uid == "goal.vault-status-goal"
    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 4, 0, 0))
    assert event.actual_duration_days == 62


@pytest.mark.asyncio
async def test_completion_publishes_only_after_the_entity_edges_exist(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The ordering rule: a completion event is published AFTER every edge this
    sync writes (Codex #1290 P1).

    The bus awaits its subscribers inline, and those subscribers traverse the
    entity's edges — ``PsPracticeService.handle_event_completed`` follows
    ``APPLIES_KNOWLEDGE`` to count KU practice. The directory door writes nodes
    in phase 1 and edges in phase 2, so publishing inside phase 1 would hand
    every subscriber an entity with no edges, they would find nothing and skip,
    and nothing would repair it: the next sync reads the node as already
    completed and publishes no event at all.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "vault-status-ku.md").write_text(
        "---\ntype: ku\nuid: ku.vault-status-edge\ntitle: Edge KU\n---\n\nBody.\n"
    )
    _write(
        vault,
        "vault-status-edges",
        "status: completed\ncompleted_at: '2026-03-04T09:00:00'\n"
        "connections:\n  applies_knowledge:\n    - ku.vault-status-edge\n",
        entity_type="event",
    )

    async def probe_edges() -> int:
        async with neo4j_driver.session() as session:
            result = await session.run(
                "MATCH (:Entity {uid: 'event.vault-status-edges'})"
                "-[r:APPLIES_KNOWLEDGE]->(:Entity {uid: 'ku.vault-status-edge'}) "
                "RETURN count(r) AS edges"
            )
            record = await result.single()
            return int(record["edges"]) if record else 0

    bus.edge_probe = probe_edges
    assert (await door.ingest_directory(vault)).is_ok

    (event,) = bus.completions(CalendarEventCompleted)
    assert event.event_uid == "event.vault-status-edges"
    completion_probes = [edges for name, edges in bus.probes if name == "CalendarEventCompleted"]
    assert completion_probes == [1], (
        "the APPLIES_KNOWLEDGE edge must already exist when the completion "
        f"event publishes, got {completion_probes}"
    )


# What a file says, and the text stored for an owner in each zone.
_AUTHORED_MOMENTS = {
    "America/Vancouver": {
        "2026-03-04": "2026-03-04T08:00:00Z",
        "2026-03-04 09:00:00": "2026-03-04T17:00:00Z",
        "2026-03-04 09:00:00 -05:00": "2026-03-04T14:00:00Z",
    },
    "Asia/Bangkok": {
        "2026-03-04": "2026-03-03T17:00:00Z",
        "2026-03-04 09:00:00": "2026-03-04T02:00:00Z",
        "2026-03-04 09:00:00 -05:00": "2026-03-04T14:00:00Z",
    },
}


@pytest.mark.asyncio
@pytest.mark.parametrize("through", ["file", "directory"])
@pytest.mark.parametrize("zone", list(_AUTHORED_MOMENTS))
async def test_an_authored_completion_moment_is_read_on_the_owners_clock(
    clean_neo4j,
    neo4j_driver,
    door,
    bus: _CapturingBus,
    tmp_path: Path,
    zone: str,
    through: str,
) -> None:
    """``completed_at`` on an event, a choice and a habit, through both doors: a bare
    day is its first instant in the owner's zone, a time without an offset is the
    owner's wall clock, and a time with one keeps its instant. The stored text, the
    model read back and an event's ``occurred_at`` are that one moment, and a forced
    re-sync writes the same text and announces nothing."""
    vault = tmp_path / "vault"
    vault.mkdir()
    backends = build_production_backends(neo4j_driver)
    readers: dict[str, Any] = {  # boundary: the backends of three models
        "event": backends["events_backend"],
        "choice": backends["choices_backend"],
        "habit": backends["habits_backend"],
    }
    expected: dict[str, str] = {}
    for kind in readers:
        for number, (authored, stored) in enumerate(_AUTHORED_MOMENTS[zone].items()):
            slug = f"vault-owner-clock-{number}"
            _write(vault, f"{kind}-{slug}", f"status: completed\ncompleted_at: {authored}\n", kind)
            expected[f"{kind}.{kind}-{slug}"] = stored

    async def sync() -> None:
        with zone_scope(ZoneInfo(zone)):
            if through == "directory":
                synced = await door.ingest_directory(
                    vault, ingestion_mode="incremental", force=True
                )
                assert synced.is_ok and not synced.value.errors
                return
            for path in sorted(vault.iterdir()):
                assert (await door.ingest_file(path)).is_ok

    async def stored_texts() -> dict[str, str]:
        return {uid: await _prop(neo4j_driver, uid, "completed_at") for uid in expected}

    await sync()

    assert await stored_texts() == expected
    for uid, stored in expected.items():
        read = await readers[uid.split(".")[0]].get(uid)
        assert read.value.completed_at == datetime.fromisoformat(stored)
    announced = {e.event_uid: e for e in bus.completions(CalendarEventCompleted)}
    assert {uid: e.occurred_at for uid, e in announced.items()} == {
        uid: datetime.fromisoformat(stored)
        for uid, stored in expected.items()
        if uid.startswith("event.")
    }
    assert {e.completion_date for e in announced.values()} == {date(2026, 3, 4)}

    await sync()

    assert await stored_texts() == expected
    assert len(bus.completions(CalendarEventCompleted)) == len(announced)


@pytest.mark.asyncio
async def test_single_file_door_publishes_after_its_edges_too(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """Same rule at the other door, which writes edges inside its own upsert call."""
    (tmp_path / "vault-status-ku-single.md").write_text(
        "---\ntype: ku\nuid: ku.vault-status-edge-single\ntitle: Edge KU\n---\n\nBody.\n"
    )
    assert (await door.ingest_file(tmp_path / "vault-status-ku-single.md")).is_ok

    path = _write(
        tmp_path,
        "vault-status-edges-single",
        "status: completed\ncompleted_at: '2026-03-04T09:00:00'\n"
        "connections:\n  applies_knowledge:\n    - ku.vault-status-edge-single\n",
        entity_type="event",
    )

    async def probe_edges() -> int:
        async with neo4j_driver.session() as session:
            result = await session.run(
                "MATCH (:Entity {uid: 'event.vault-status-edges-single'})"
                "-[r:APPLIES_KNOWLEDGE]->(:Entity {uid: 'ku.vault-status-edge-single'}) "
                "RETURN count(r) AS edges"
            )
            record = await result.single()
            return int(record["edges"]) if record else 0

    bus.edge_probe = probe_edges
    assert (await door.ingest_file(path)).is_ok

    completion_probes = [edges for name, edges in bus.probes if name == "CalendarEventCompleted"]
    assert completion_probes == [1]


@pytest.mark.asyncio
async def test_an_emptied_status_line_is_a_reopen(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """``status:`` with no value ERASES the stored status (Codex #1290 P2).

    The ingest validator admits an empty ``status:`` as absence, and the
    upsert's ``SET n += props`` deletes a property whose new value is null. The
    entity is then definitively not completed, so its stamp must go — an absent
    ``status`` KEY (which writes nothing) is the case that must stay silent, and
    the two are distinguished by key presence, not by value.
    """
    _write(tmp_path, "vault-status-erased", "status: completed\ncompletion_date: 2026-03-04\n")
    path = tmp_path / "vault-status-erased.md"
    assert (await door.ingest_file(path)).is_ok
    assert await _prop(neo4j_driver, "task.vault-status-erased", "completion_date") is not None

    _write(tmp_path, "vault-status-erased", "status:\n")
    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "task.vault-status-erased", "status") is None, (
        "precondition: a null status property is removed by `n += props`"
    )
    assert await _prop(neo4j_driver, "task.vault-status-erased", "completion_date") is None
    assert len(bus.completions(TaskCompleted)) == 1


@pytest.mark.asyncio
async def test_a_file_that_declares_no_status_leaves_the_stamp_alone(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The other side of the presence test: no ``status`` key writes no status.

    The stored ``completed`` survives untouched, so there is no reopen and the
    stamp must stay — clearing it here would break the same invariant from the
    opposite direction.
    """
    _write(tmp_path, "vault-status-silent", "status: completed\ncompletion_date: 2026-03-04\n")
    path = tmp_path / "vault-status-silent.md"
    assert (await door.ingest_file(path)).is_ok

    _write(tmp_path, "vault-status-silent", "description: no status line here\n")
    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "task.vault-status-silent", "status") == "completed"
    assert await _prop(neo4j_driver, "task.vault-status-silent", "completion_date") is not None


@pytest.mark.asyncio
async def test_the_event_reads_state_the_completing_file_never_declared(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The event describes the PERSISTED entity, not the file fragment (Codex #1290).

    The upsert MERGES, so a file edited down to just its status leaves the stored
    ``due_date`` and ``actual_minutes`` standing on the node. Built from the file
    payload alone, the event would report a task that is neither overdue nor
    timed while the persisted task carries both — and ``was_overdue`` APPENDS a
    PersistedInsight.
    """
    _write(
        tmp_path,
        "vault-status-merged",
        "status: in_progress\ndue_date: 2026-03-10\nactual_minutes: 45\n",
    )
    path = tmp_path / "vault-status-merged.md"
    assert (await door.ingest_file(path)).is_ok

    # The completing edit drops both fields; `n += props` keeps them on the node.
    _write(tmp_path, "vault-status-merged", "status: completed\ncompletion_date: 2026-03-14\n")
    assert (await door.ingest_file(path)).is_ok

    (event,) = bus.completions(TaskCompleted)
    assert event.was_overdue is True, "due_date survives on the node and must be read"
    assert event.completion_time_seconds == 45 * 60


@pytest.mark.asyncio
async def test_the_clear_spares_an_entity_an_app_writer_re_completed(
    clean_neo4j, neo4j_driver, door, tmp_path: Path
) -> None:
    """The stamp-clear is conditional on the entity still being uncompleted
    (Codex #1290).

    The verdict comes from a prior status read during the upsert; the clear
    lands later — at end-of-sync for the directory door, a wide window. If an
    app writer completes the entity in between (through the guarded write, which
    stamps it), an unconditional REMOVE would delete that FRESH stamp and leave a
    completed entity with none — the exact state the contract exists to prevent.

    Driven at the backend, because the race is by definition not reachable
    through a single-threaded pass over the door.
    """

    _write(tmp_path, "vault-status-raced", "status: completed\ncompletion_date: 2026-03-04\n")
    assert (await door.ingest_file(tmp_path / "vault-status-raced.md")).is_ok

    # The entity is currently completed with a stamp — the shape an app writer
    # would leave behind after re-completing it mid-sync.
    backend = build_production_backends(neo4j_driver)["ingestion_write_backend"]
    cleared = await backend.clear_completion_stamps("completion_date", ["task.vault-status-raced"])

    assert cleared == 0
    assert await _prop(neo4j_driver, "task.vault-status-raced", "completion_date") is not None


@pytest.mark.asyncio
async def test_the_clear_still_reaches_an_entity_with_no_status_at_all(
    clean_neo4j, neo4j_driver, door, tmp_path: Path
) -> None:
    """The condition must not skip the status-erased reopen shape.

    A bare ``n.status <> 'completed'`` evaluates to null on a node whose status
    property was deleted — filtering out exactly the row that most needs
    clearing. The guard coalesces for that reason.
    """

    _write(tmp_path, "vault-status-nostatus", "status: completed\ncompletion_date: 2026-03-04\n")
    path = tmp_path / "vault-status-nostatus.md"
    assert (await door.ingest_file(path)).is_ok

    async with neo4j_driver.session() as session:
        await session.run("MATCH (n:Entity {uid: 'task.vault-status-nostatus'}) REMOVE n.status")

    backend = build_production_backends(neo4j_driver)["ingestion_write_backend"]
    cleared = await backend.clear_completion_stamps(
        "completion_date", ["task.vault-status-nostatus"]
    )

    assert cleared == 1
    assert await _prop(neo4j_driver, "task.vault-status-nostatus", "completion_date") is None


@pytest.mark.asyncio
async def test_habit_reopen_clears_without_an_event(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """Habit has a completion field but no entity-completion event (see the case file)."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault,
        "vault-status-habit",
        "status: completed\ncompleted_at: '2026-03-04T09:00:00'\n",
        entity_type="habit",
    )
    assert (await door.ingest_directory(vault, ingestion_mode="incremental")).is_ok
    assert await _prop(neo4j_driver, "habit.vault-status-habit", "completed_at") is not None
    published_before = list(bus.published)

    _write(vault, "vault-status-habit", "status: active\n", entity_type="habit")
    assert (await door.ingest_directory(vault, ingestion_mode="incremental")).is_ok

    assert await _prop(neo4j_driver, "habit.vault-status-habit", "completed_at") is None
    after = [type(e).__name__ for e in bus.published[len(published_before) :]]
    assert after == ["HabitEmbeddingRequested", "GoalHabitsChanged"], (
        "the embedding request and the re-synced habit's goal recount — a habit reopen "
        "announces no completion event"
    )


# ---------------------------------------------------------------------------
# the post-write read: what each stored shape answers
# ---------------------------------------------------------------------------

_COMPLETION_EVENT = {"task": TaskCompleted, "goal": GoalAchieved, "event": CalendarEventCompleted}
_REOPEN_EVENT = {"task": TaskReopened, "goal": GoalReopened}
# A first ingest that leaves the entity open, and the edit that completes it.
_OPEN = {"task": "status: active\n", "goal": "status: active\n", "event": "status: scheduled\n"}
_DONE = {
    "task": "status: completed\ncompletion_date: 2026-03-04\n",
    "goal": "status: completed\nachieved_date: 2026-03-04\n",
    "event": "status: completed\ncompleted_at: '2026-03-04T18:30:00'\n",
}


async def _run(neo4j_driver, uid: str, cypher: str) -> None:
    """Run ``cypher`` over the node ``n`` holding ``uid``."""
    async with neo4j_driver.session() as session:
        result = await session.run(f"MATCH (n:Entity {{uid: $uid}}) {cypher}", {"uid": uid})
        await result.consume()


def _before_the_read(door, monkeypatch, neo4j_driver, uid: str, cypher: str) -> None:
    """Land another writer's ``cypher`` after the upsert and before the post-write pass.

    The directory door runs that pass at end-of-sync, so the window is real; a
    single-threaded test reaches it by wrapping the pass.
    """
    original = door._apply_primitive_parity

    async def hooked(*args: Any, **kwargs: Any) -> Any:  # boundary: the wrapped method's own
        await _run(neo4j_driver, uid, cypher)
        return await original(*args, **kwargs)

    monkeypatch.setattr(door, "_apply_primitive_parity", hooked)


def _after_the_clear(door, monkeypatch, neo4j_driver, uid: str, cypher: str) -> None:
    """Land another writer's ``cypher`` between the stamp clear and the reopen read."""
    original = door._clear_stamps

    async def hooked(*args: Any, **kwargs: Any) -> Any:  # boundary: the wrapped method's own
        outcome = await original(*args, **kwargs)
        await _run(neo4j_driver, uid, cypher)
        return outcome

    monkeypatch.setattr(door, "_clear_stamps", hooked)


def _errors(logs: list[Any]) -> list[Any]:  # boundary: structlog event dicts
    return [line for line in logs if line["log_level"] == "error"]


def _refusals(logs: list[Any]) -> list[tuple[str, str]]:  # boundary: structlog event dicts
    """``(uid, field)`` of each value the mapper refused, as its ERROR line names it."""
    return [
        (line["uid"], line["field"])
        for line in _errors(logs)
        if line["event"] == "Unreadable stored value"
    ]


async def _complete_over(
    door, neo4j_driver, tmp_path: Path, kind: str, slug: str, stored: str, done: str | None = None
) -> str:
    """Ingest ``slug`` open, store ``stored`` on its node, then ingest the completing edit."""
    path = _write(tmp_path, slug, _OPEN[kind], kind)
    assert (await door.ingest_file(path)).is_ok
    uid = f"{kind}.{slug}"
    await _run(neo4j_driver, uid, stored)
    _write(tmp_path, slug, _DONE[kind] if done is None else done, kind)
    assert (await door.ingest_file(path)).is_ok
    return uid


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
@pytest.mark.parametrize(
    ("authored", "occurred_at", "completion_date"),
    [
        pytest.param(
            "'2026-03-04T18:30:00-08:00'",
            datetime(2026, 3, 5, 2, 30, tzinfo=UTC),
            date(2026, 3, 4),
            id="offset",
        ),
        pytest.param(
            "'2026-03-04T18:30:00Z'",
            datetime(2026, 3, 4, 18, 30, tzinfo=UTC),
            date(2026, 3, 4),
            id="z",
        ),
        pytest.param(
            "'2026-03-04T18:30:00'",
            datetime(2026, 3, 5, 2, 30, tzinfo=UTC),
            date(2026, 3, 4),
            id="naive",
        ),
        pytest.param(
            "2026-03-04 02:00:00",
            datetime(2026, 3, 4, 10, 0, tzinfo=UTC),
            date(2026, 3, 4),
            id="naive-early",
        ),
        pytest.param(
            "'20260304'", datetime(2026, 3, 4, 8, 0, tzinfo=UTC), date(2026, 3, 4), id="compact-day"
        ),
        pytest.param(
            "'2026-W10-3'", datetime(2026, 3, 4, 8, 0, tzinfo=UTC), date(2026, 3, 4), id="week-date"
        ),
        pytest.param(
            "2026W10T10",
            datetime(2026, 3, 2, 18, 0, tzinfo=UTC),
            date(2026, 3, 2),
            id="week-and-hour",
        ),
    ],
)
async def test_an_authored_completion_moment_is_announced_as_stored(
    clean_neo4j,
    neo4j_driver,
    door,
    bus: _CapturingBus,
    tmp_path: Path,
    authored: str,
    occurred_at: datetime,
    completion_date: date,
) -> None:
    """Every spelling a file may hold is one moment: what the node stores, and what the
    event carries as aware UTC. The completion date is that moment's day in the owner's
    zone. A spelling that names a day and no time is the day's start there."""
    path = _write(
        tmp_path, "vault-read-moment", f"status: completed\ncompleted_at: {authored}\n", "event"
    )

    assert (await door.ingest_file(path)).is_ok

    stored = await _prop(neo4j_driver, "event.vault-read-moment", "completed_at")
    assert stored == occurred_at.isoformat().replace("+00:00", "Z")
    (event,) = bus.completions(CalendarEventCompleted)
    assert event.occurred_at == occurred_at
    assert event.occurred_at.utcoffset() == timedelta(0)
    assert event.completion_date == completion_date


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
async def test_an_authored_event_date_is_the_completion_date(
    clean_neo4j, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    path = _write(
        tmp_path,
        "vault-read-event-date",
        "status: completed\ncompleted_at: '2026-03-04T18:30:00'\nevent_date: 2026-03-01\n",
        "event",
    )

    assert (await door.ingest_file(path)).is_ok

    (event,) = bus.completions(CalendarEventCompleted)
    assert event.completion_date == date(2026, 3, 1)


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
async def test_a_task_day_authored_as_a_moment_is_its_digits_day(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """A day field authored with a time and an offset is stored as the day its
    digits name — 23:30 at -08:00 stays March 4, not the UTC day after."""
    path = _write(
        tmp_path,
        "vault-read-day",
        "status: completed\ncompletion_date: '2026-03-04T23:30:00-08:00'\n"
        "due_date: 2026-03-03\nactual_minutes: 0\n",
    )

    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "task.vault-read-day", "completion_date") == "2026-03-04"
    (event,) = bus.completions(TaskCompleted)
    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 4))
    assert event.was_overdue is True
    assert event.completion_time_seconds == 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
async def test_overdue_reads_the_due_date_the_creation_rule_wrote(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The keep-a-day rule dates an undated task before the completion read.

    Born completed, the task is due on its completion day and is not overdue. A
    task created earlier whose completing edit leaves it undated is due on the day
    it was created, and completing it later is overdue.
    """
    born = _write(tmp_path, "vault-read-born", "status: completed\ncompletion_date: 2026-03-04\n")
    assert (await door.ingest_file(born)).is_ok

    assert await _prop(neo4j_driver, "task.vault-read-born", "due_date") == "2026-03-04"
    (event,) = bus.completions(TaskCompleted)
    assert event.was_overdue is False

    bus.published.clear()
    await _complete_over(
        door,
        neo4j_driver,
        tmp_path,
        "task",
        "vault-read-undated",
        "SET n.created_at = '2026-11-01T12:00:00Z' REMOVE n.due_date",
        done="status: completed\ncompletion_date: 2026-11-20\n",
    )

    assert await _prop(neo4j_driver, "task.vault-read-undated", "due_date") == "2026-11-01"
    (event,) = bus.completions(TaskCompleted)
    assert event.was_overdue is True


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
async def test_a_goals_duration_counts_from_its_authored_creation_day(
    clean_neo4j, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    path = _write(
        tmp_path,
        "vault-read-span",
        "status: completed\ncreated_at: 2026-01-01\nachieved_date: 2026-03-04\n",
        "goal",
    )

    assert (await door.ingest_file(path)).is_ok

    (event,) = bus.completions(GoalAchieved)
    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 4))
    assert event.actual_duration_days == 62


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
@pytest.mark.parametrize(
    ("kind", "stored", "done", "expected"),
    [
        pytest.param(
            "event",
            "SET n.completed_at = datetime('2026-03-04T18:30:00-08:00')",
            "status: completed\n",
            {
                "occurred_at": datetime(2026, 3, 5, 2, 30, tzinfo=UTC),
                "completion_date": date(2026, 3, 4),
            },
            id="event-native-zoned-moment",
        ),
        pytest.param(
            "event",
            "SET n.completed_at = localdatetime('2026-03-04T18:30:00')",
            "status: completed\n",
            {
                "occurred_at": datetime(2026, 3, 4, 18, 30, tzinfo=UTC),
                "completion_date": date(2026, 3, 4),
            },
            id="event-native-local-moment",
        ),
        pytest.param(
            "event",
            "SET n.event_date = date('2026-03-01')",
            None,
            {"completion_date": date(2026, 3, 1)},
            id="event-native-event-date",
        ),
        pytest.param(
            "task",
            "SET n.due_date = date('2026-03-01')",
            None,
            {"was_overdue": True},
            id="task-native-due-date",
        ),
        pytest.param(
            "task",
            "SET n.due_date = '2026-03-01T09:00:00'",
            None,
            {"was_overdue": True},
            id="task-due-date-moment-string",
        ),
        pytest.param(
            "task",
            "SET n.completion_date = date('2026-03-04')",
            "status: completed\n",
            {"occurred_at": datetime(2026, 3, 4, 8, 0, tzinfo=UTC), "was_overdue": False},
            id="task-native-completion-date",
        ),
        pytest.param(
            "task",
            "SET n.completion_date = '20260304'",
            "status: completed\n",
            {"occurred_at": datetime(2026, 3, 4, 8, 0, tzinfo=UTC)},
            id="task-compact-completion-date",
        ),
        pytest.param(
            "task",
            "SET n.completion_date = '2026-03-01T24:00:00'",
            "status: completed\n",
            {"occurred_at": datetime(2026, 3, 1, 8, 0, tzinfo=UTC)},
            id="task-completion-date-midnight-ending-the-day",
        ),
        pytest.param(
            # The mapper reads this as December 31, a day whose end is past the
            # calendar; the row holds December 30.
            "task",
            "SET n.completion_date = '9999-12-30T24:00:00'",
            "status: completed\n",
            {"occurred_at": datetime(9999, 12, 30, 7, 0, tzinfo=UTC)},
            id="task-completion-date-midnight-ending-the-last-day-but-one",
        ),
        pytest.param(
            "task",
            "SET n.completion_date = '2026-02-01'",
            "status: completed\n",
            {"occurred_at": datetime(2026, 2, 1, 8, 0, tzinfo=UTC)},
            id="task-stamp-already-on-the-node",
        ),
        pytest.param(
            "task",
            "SET n.actual_minutes = -5",
            None,
            {"completion_time_seconds": -300},
            id="task-negative-minutes",
        ),
        pytest.param(
            "goal",
            "SET n.created_at = datetime('2026-01-01T08:00:00Z')",
            None,
            {"actual_duration_days": 62},
            id="goal-native-created-at",
        ),
        pytest.param(
            "goal",
            "REMOVE n.created_at",
            None,
            {"actual_duration_days": None},
            id="goal-no-created-at",
            marks=pytest.mark.stores_unreadable_value(
                "a goal without the created_at its model requires; the row reads none"
            ),
        ),
    ],
)
async def test_a_stored_shape_the_mapper_reads_is_announced(
    clean_neo4j,
    neo4j_driver,
    door,
    bus: _CapturingBus,
    tmp_path: Path,
    kind: str,
    stored: str,
    done: str | None,
    expected: dict[str, Any],  # boundary: an event attribute and the value it carries
) -> None:
    """Shapes only another writer stores (a native temporal, an older string form):
    each is read by its field's rule and the event carries what it says. A goal
    whose node holds no ``created_at`` reports no duration — never one counted from
    the moment of the read."""
    await _complete_over(door, neo4j_driver, tmp_path, kind, "vault-read-shape", stored, done)

    (event,) = bus.completions(_COMPLETION_EVENT[kind])
    assert {name: getattr(event, name) for name in expected} == expected


@pytest.mark.asyncio
@pytest.mark.stores_unreadable_value("the stored value the post-write read refuses")
@pytest.mark.parametrize(
    ("kind", "field", "stored"),
    [
        pytest.param("event", "completed_at", "date('2026-03-04')", id="event-native-date-stamp"),
        pytest.param("event", "completed_at", "'garbage'", id="event-word-stamp"),
        pytest.param("event", "completed_at", "''", id="event-empty-stamp"),
        pytest.param("event", "completed_at", "20260304", id="event-whole-number-stamp"),
        pytest.param("event", "completed_at", "20260304.0", id="event-number-stamp"),
        pytest.param("event", "completed_at", "true", id="event-flag-stamp"),
        pytest.param("event", "completed_at", "['2026-03-04']", id="event-list-stamp"),
        pytest.param("event", "event_date", "'garbage'", id="event-word-event-date"),
        pytest.param("event", "event_date", "'2026-03-01 09:00:00'", id="event-spaced-event-date"),
        pytest.param("task", "actual_minutes", "45.7", id="task-fractional-minutes"),
        pytest.param("task", "actual_minutes", "'45'", id="task-text-minutes"),
        pytest.param("task", "actual_minutes", "true", id="task-flag-minutes"),
        pytest.param("task", "actual_minutes", "'x'", id="task-word-minutes"),
        pytest.param("task", "actual_minutes", "toFloat('Infinity')", id="task-infinite-minutes"),
        pytest.param("task", "actual_minutes", "toFloat('NaN')", id="task-nan-minutes"),
        pytest.param("task", "due_date", "'garbage'", id="task-word-due-date"),
        pytest.param("task", "due_date", "''", id="task-empty-due-date"),
        pytest.param("task", "due_date", "'2026-03-01 09:00:00'", id="task-spaced-due-date"),
        pytest.param("task", "due_date", "'2026-03-01junk'", id="task-due-date-then-junk"),
        pytest.param(
            "task", "due_date", "datetime('2026-03-01T09:00:00Z')", id="task-native-moment-due"
        ),
        pytest.param(
            "task", "due_date", "date('+12345-01-01')", id="task-due-date-the-driver-cannot-decode"
        ),
        pytest.param("goal", "created_at", "date('2026-01-01')", id="goal-native-date-created"),
        pytest.param("goal", "created_at", "'garbage'", id="goal-word-created"),
        pytest.param("task", "completion_date", "'garbage'", id="task-word-completion-date"),
        pytest.param("goal", "achieved_date", "'garbage'", id="goal-word-achieved-date"),
    ],
)
async def test_a_stored_value_the_read_refuses_costs_that_entity_its_event(
    clean_neo4j,
    neo4j_driver,
    door,
    bus: _CapturingBus,
    tmp_path: Path,
    kind: str,
    field: str,
    stored: str,
) -> None:
    """The completion is stored; its event is not published, and the loss is logged
    at ERROR — the mapper's line names the field, the door's names the entity."""
    path = _write(tmp_path, "vault-read-refused", _OPEN[kind], kind)
    assert (await door.ingest_file(path)).is_ok
    uid = f"{kind}.vault-read-refused"
    await _run(neo4j_driver, uid, f"SET n.{field} = {stored}")
    # A completing edit that authors the stamp would overwrite the one under test.
    is_the_stamp = field == COMPLETION_FIELDS[EntityType(kind)]
    _write(
        tmp_path, "vault-read-refused", "status: completed\n" if is_the_stamp else _DONE[kind], kind
    )

    with capture_logs() as logs:
        assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, uid, "status") == "completed"
    assert bus.completions(_COMPLETION_EVENT[kind]) == []
    assert _refusals(logs) == [(uid, field)]
    (lost,) = [line for line in _errors(logs) if "not published" in line["event"]]
    assert uid in lost["event"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
@pytest.mark.stores_unreadable_value("a priority no Task reads, beside the fields the event reads")
async def test_a_value_refused_in_a_field_the_event_does_not_read_costs_nothing(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """The row reads only the fields the event uses, so another field's stray value
    does not stop the announcement."""
    with capture_logs() as logs:
        await _complete_over(
            door, neo4j_driver, tmp_path, "task", "vault-read-stray", "SET n.priority = 7"
        )

    (event,) = bus.completions(TaskCompleted)
    assert event.occurred_at == datetime(2026, 3, 4, 8, 0, tzinfo=UTC)
    assert _errors(logs) == []


# ---------------------------------------------------------------------------
# the post-write read: the node as it stands at read time
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
async def test_the_event_carries_what_the_node_holds_at_read_time(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path, monkeypatch
) -> None:
    """A stamp and a due date another writer changed after the upsert are the ones
    announced: the event is built from the read, never from the file's fragment."""
    path = _write(tmp_path, "vault-read-redated", _DONE["task"])
    _before_the_read(
        door,
        monkeypatch,
        neo4j_driver,
        "task.vault-read-redated",
        "SET n.completion_date = '2026-03-09', n.due_date = '2026-03-08', n.actual_minutes = 7",
    )

    assert (await door.ingest_file(path)).is_ok

    (event,) = bus.completions(TaskCompleted)
    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 9))
    assert event.was_overdue is True
    assert event.completion_time_seconds == 7 * 60


@pytest.mark.asyncio
async def test_a_node_gone_at_read_time_is_announced_by_nobody(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path, monkeypatch
) -> None:
    path = _write(tmp_path, "vault-read-gone", _DONE["task"])
    _before_the_read(door, monkeypatch, neo4j_driver, "task.vault-read-gone", "DETACH DELETE n")

    with capture_logs() as logs:
        assert (await door.ingest_file(path)).is_ok

    assert bus.completions(TaskCompleted) == []
    assert [line for line in logs if line["log_level"] in ("warning", "error", "critical")] == []


@pytest.mark.asyncio
async def test_a_task_reopened_before_the_read_is_still_announced_completed(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path, monkeypatch
) -> None:
    """The completion read does not read ``status``: the file's transition is the
    verdict, and with the stamp gone the completion is announced as of now."""
    path = _write(tmp_path, "vault-read-uncompleted", _DONE["task"])
    _before_the_read(
        door,
        monkeypatch,
        neo4j_driver,
        "task.vault-read-uncompleted",
        "SET n.status = 'active' REMOVE n.completion_date",
    )
    before = datetime.now(UTC)

    assert (await door.ingest_file(path)).is_ok

    (event,) = bus.completions(TaskCompleted)
    assert before <= event.occurred_at <= datetime.now(UTC)


@pytest.mark.asyncio
@pytest.mark.stores_unreadable_value("a node left with no owner, or one that is not text")
@pytest.mark.parametrize(
    ("kind", "disown"),
    [
        ("task", "REMOVE n.user_uid"),
        ("goal", "REMOVE n.user_uid"),
        ("event", "REMOVE n.user_uid"),
        ("task", "SET n.user_uid = 7"),
    ],
)
async def test_a_completed_node_with_no_owner_is_not_announced(
    clean_neo4j,
    neo4j_driver,
    door,
    bus: _CapturingBus,
    tmp_path: Path,
    monkeypatch,
    kind: str,
    disown: str,
) -> None:
    """An event with no owner serves nobody: it is not published, and the node is
    named at ERROR as any refused value is."""
    uid = f"{kind}.vault-read-ownerless"
    path = _write(tmp_path, "vault-read-ownerless", _DONE[kind], kind)
    _before_the_read(door, monkeypatch, neo4j_driver, uid, disown)

    with capture_logs() as logs:
        assert (await door.ingest_file(path)).is_ok

    assert bus.completions(_COMPLETION_EVENT[kind]) == []
    assert _refusals(logs) == [(uid, "user_uid")]


@pytest.mark.asyncio
@pytest.mark.stores_unreadable_value("a reopened node left with no owner")
@pytest.mark.parametrize("kind", ["task", "goal"])
async def test_a_reopened_node_with_no_owner_is_not_announced(
    clean_neo4j,
    neo4j_driver,
    door,
    bus: _CapturingBus,
    tmp_path: Path,
    monkeypatch,
    kind: str,
) -> None:
    uid = f"{kind}.vault-read-reopen-ownerless"
    path = _write(tmp_path, "vault-read-reopen-ownerless", _DONE[kind], kind)
    assert (await door.ingest_file(path)).is_ok
    _write(tmp_path, "vault-read-reopen-ownerless", "status: active\n", kind)
    _after_the_clear(door, monkeypatch, neo4j_driver, uid, "REMOVE n.user_uid")

    with capture_logs() as logs:
        assert (await door.ingest_file(path)).is_ok

    assert bus.completions(_REOPEN_EVENT[kind]) == []
    assert _refusals(logs) == [(uid, "user_uid")]


async def _reopen_goal_over(
    door, neo4j_driver, bus: _CapturingBus, tmp_path: Path, monkeypatch, slug: str, between: str
) -> list[Any]:  # boundary: the bus's captured events
    """Reopen a completed goal from its file, with ``between`` landing after the
    stamp clear; answer the ``GoalReopened`` events and the ERROR lines of that ingest."""
    path = _write(tmp_path, slug, _DONE["goal"], "goal")
    assert (await door.ingest_file(path)).is_ok
    _write(tmp_path, slug, "status: active\n", "goal")
    if between:
        _after_the_clear(door, monkeypatch, neo4j_driver, f"goal.{slug}", between)
    with capture_logs() as logs:
        assert (await door.ingest_file(path)).is_ok
    return [bus.completions(GoalReopened), _refusals(logs)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("between", "announced"),
    [
        pytest.param("", True, id="still-active"),
        pytest.param("SET n.status = 'paused'", True, id="another-working-status"),
        pytest.param("SET n.status = 'ACTIVE'", True, id="a-working-status-in-capitals"),
        pytest.param("REMOVE n.status", False, id="status-erased"),
        pytest.param("SET n.status = 'archived'", False, id="archived"),
        pytest.param(
            "SET n.status = 'completed', n.achieved_date = '2026-03-05'", False, id="re-completed"
        ),
    ],
)
async def test_a_goal_is_reopened_only_onto_a_working_status_it_holds_at_read_time(
    clean_neo4j,
    neo4j_driver,
    door,
    bus: _CapturingBus,
    tmp_path: Path,
    monkeypatch,
    between: str,
    announced: bool,
) -> None:
    """Goal progress rewrites a reopened goal's figure on ``GoalReopened``, so the
    event waits on where the goal is when it is read: a terminal status keeps the
    figure, and a node that holds no status has nowhere to have gone — it is not
    read as its type's default, a draft. A status is read as every read of the goal
    reads it, whatever its casing."""
    reopened, refusals = await _reopen_goal_over(
        door, neo4j_driver, bus, tmp_path, monkeypatch, "vault-read-goal-reopen", between
    )

    assert len(reopened) == (1 if announced else 0)
    assert refusals == []


@pytest.mark.asyncio
@pytest.mark.stores_unreadable_value("a goal status no EntityStatus names")
async def test_a_goal_whose_status_no_member_names_is_not_reopened(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path, monkeypatch
) -> None:
    reopened, refusals = await _reopen_goal_over(
        door,
        neo4j_driver,
        bus,
        tmp_path,
        monkeypatch,
        "vault-read-goal-bogus",
        "SET n.status = 'bogus'",
    )

    assert reopened == []
    assert refusals == [("goal.vault-read-goal-bogus", "status")]


@pytest.mark.asyncio
async def test_a_task_re_completed_before_the_reopen_read_is_still_announced_reopened(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path, monkeypatch
) -> None:
    """The task reopen row reads no status: ``TaskReopened`` invalidates the owner's
    context, which is right whichever way the task went next."""
    path = _write(tmp_path, "vault-read-task-reopen", _DONE["task"])
    assert (await door.ingest_file(path)).is_ok
    _write(tmp_path, "vault-read-task-reopen", "status: active\n")
    _after_the_clear(
        door,
        monkeypatch,
        neo4j_driver,
        "task.vault-read-task-reopen",
        "SET n.status = 'completed', n.completion_date = '2026-03-05'",
    )

    assert (await door.ingest_file(path)).is_ok

    (event,) = bus.completions(TaskReopened)
    assert event.task_uid == "task.vault-read-task-reopen"


# ---------------------------------------------------------------------------
# the post-write read: refusal is per entity, not per batch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.stores_unreadable_value("one task of the batch holds minutes stored as a word")
async def test_one_refused_node_does_not_cost_the_batch_its_events(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path, monkeypatch
) -> None:
    """Three tasks completed in one sync, one of them holding a value the read
    refuses: the other two are announced, and the third is named at ERROR."""
    vault = tmp_path / "vault"
    vault.mkdir()
    for slug in ("vault-read-batch-a", "vault-read-batch-bad", "vault-read-batch-c"):
        _write(vault, slug, _DONE["task"])
    _before_the_read(
        door,
        monkeypatch,
        neo4j_driver,
        "task.vault-read-batch-bad",
        "SET n.actual_minutes = 'soon'",
    )

    with capture_logs() as logs:
        assert (await door.ingest_directory(vault, ingestion_mode="incremental")).is_ok

    assert sorted(e.task_uid for e in bus.completions(TaskCompleted)) == [
        "task.vault-read-batch-a",
        "task.vault-read-batch-c",
    ]
    assert _refusals(logs) == [("task.vault-read-batch-bad", "actual_minutes")]
    (lost,) = [line for line in _errors(logs) if "not published" in line["event"]]
    assert "task.vault-read-batch-bad" in lost["event"]
    assert "task.vault-read-batch-a" not in lost["event"]


# ---------------------------------------------------------------------------
# a completion day at the calendar's edge: per entity, not per batch
# ---------------------------------------------------------------------------

# The completing edit whose day has no end the calendar can hold, or whose moment falls
# before its first day west of UTC.
_DONE_AT_THE_EDGE = {
    "task": "status: completed\ncompletion_date: 9999-12-31\n",
    "goal": "status: completed\nachieved_date: 9999-12-31\n",
    "event": "status: completed\ncompleted_at: '0001-01-01T00:00:00Z'\n",
}


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
@pytest.mark.parametrize("kind", ["task", "goal", "event"])
async def test_a_completion_day_at_the_calendars_edge_is_stored_and_not_announced(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path, kind: str
) -> None:
    """The file is valid and the door stores it. The day or moment its event would carry
    is outside the calendar, so the ingest answers ok, announces nothing for it and
    names it at ERROR."""
    slug = f"vault-edge-{kind}"
    path = _write(tmp_path, slug, _OPEN[kind], kind)
    assert (await door.ingest_file(path)).is_ok
    _write(tmp_path, slug, _DONE_AT_THE_EDGE[kind], kind)

    with capture_logs() as logs:
        assert (await door.ingest_file(path)).is_ok

    uid = f"{kind}.{slug}"
    assert await _prop(neo4j_driver, uid, "status") == "completed"
    assert bus.completions(_COMPLETION_EVENT[kind]) == []
    (lost,) = _errors(logs)
    assert uid in lost["event"]
    assert "calendar's edge" in lost["event"]
    assert "not published" in lost["event"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
async def test_one_completion_at_the_calendars_edge_does_not_cost_the_sync_its_events(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """Three tasks completed and one goal reopened in one sync, one task on the
    calendar's last day: the other two tasks are announced, the goal's batch still
    runs its post-write pass, and the third task is named at ERROR."""
    vault = tmp_path / "vault"
    vault.mkdir()
    goal = _write(
        vault, "vault-edge-sync-goal", "status: completed\nachieved_date: 2026-03-04\n", "goal"
    )
    assert (await door.ingest_file(goal)).is_ok
    bus.published.clear()
    _write(vault, "vault-edge-sync-goal", "status: active\n", "goal")
    _write(vault, "vault-edge-sync-a", _DONE["task"])
    _write(vault, "vault-edge-sync-edge", _DONE_AT_THE_EDGE["task"])
    _write(vault, "vault-edge-sync-c", _DONE["task"])

    with capture_logs() as logs:
        assert (await door.ingest_directory(vault, ingestion_mode="incremental")).is_ok

    assert sorted(e.task_uid for e in bus.completions(TaskCompleted)) == [
        "task.vault-edge-sync-a",
        "task.vault-edge-sync-c",
    ]
    assert [e.goal_uid for e in bus.completions(GoalReopened)] == ["goal.vault-edge-sync-goal"]
    assert await _prop(neo4j_driver, "goal.vault-edge-sync-goal", "achieved_date") is None
    (lost,) = _errors(logs)
    assert "task.vault-edge-sync-edge" in lost["event"]
    assert "task.vault-edge-sync-a" not in lost["event"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("laptop_zone")
async def test_two_files_naming_one_event_announce_what_the_node_ends_up_holding(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """One file completes the event and another dates it: the node is read once,
    after both have landed, and the one announcement carries the date. The node
    holds what both files author, and the stamp a create writes."""
    vault = tmp_path / "vault"
    vault.mkdir()
    for name, frontmatter in (
        ("vault-read-two-a", "status: completed\n"),
        ("vault-read-two-b", "completed_at: 2026-03-04\n"),
    ):
        (vault / f"{name}.md").write_text(
            "---\ntype: event\nuid: event.vault-read-two\ntitle: two\n"
            f"user_uid: {OWNER_UID}\n{frontmatter}---\n\nBody.\n"
        )

    assert (await door.ingest_directory(vault, ingestion_mode="incremental")).is_ok

    (event,) = bus.completions(CalendarEventCompleted)
    assert event.occurred_at == as_utc(laptop_wall(2026, 3, 4))
    assert event.completion_date == date(2026, 3, 4)
    assert await _prop(neo4j_driver, "event.vault-read-two", "status") == "completed"
    assert await _prop(neo4j_driver, "event.vault-read-two", "created_at") is not None
