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
- Habit gets the stamp-clear and no event.

Requires: Docker running with Neo4j testcontainer.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from core.events import CalendarEventCompleted, GoalAchieved, TaskCompleted, TaskReopened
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
    assert event.occurred_at == laptop_wall(2026, 3, 4, 0, 0)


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
    assert event.occurred_at == laptop_wall(2026, 3, 4, 0, 0)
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


@pytest.mark.asyncio
# The authored day widens to its first instant in the owner's zone (the laptop's
# case, on the default), held on the stored (UTC) clock.
@pytest.mark.usefixtures("laptop_zone")
async def test_an_event_completed_on_an_authored_day_reports_that_day(
    clean_neo4j, neo4j_driver, door, bus: _CapturingBus, tmp_path: Path
) -> None:
    """``completed_at: 2026-03-04`` is stored as the bare day it was authored as.

    The event's moment is the day's first instant in the owner's zone, and its
    completion date that day, whichever clock the stored value reads on.
    """
    path = _write(
        tmp_path, "vault-status-day", "status: completed\ncompleted_at: 2026-03-04\n", "event"
    )

    assert (await door.ingest_file(path)).is_ok

    assert await _prop(neo4j_driver, "event.vault-status-day", "completed_at") == "2026-03-04"
    (event,) = bus.completions(CalendarEventCompleted)
    assert event.occurred_at == laptop_wall(2026, 3, 4)
    assert event.completion_date == date(2026, 3, 4)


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
