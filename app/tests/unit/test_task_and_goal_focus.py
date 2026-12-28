"""The task a learner focuses on and the goal they hold as primary: the rule's parts.

One edge type, ``FOCUSES_ON``, from the user to a task and to a goal; one of each kind;
read only while the task is open and the goal active. The doors, the page and the
concurrent writes are walked on a real graph
(``tests/integration/routes/test_task_and_goal_focus_doors.py``); here are the parts
that need no graph: what the populator reads from the edges, what the user service
answers, what the section renders, and that no other writer can be handed the type.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import to_xml

from adapters.persistence.neo4j.batch_cypher_builder import BatchCypherBuilder
from adapters.persistence.neo4j.user_context_queries import (
    CONSOLIDATED_QUERY,
    FOCUS_KINDS,
    LEARNER_STATE_QUERY,
    RICH_CONTEXT_STATEMENTS,
    STATUS_PARAMS,
    empty_context_data,
)
from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType
from core.models.enums import EntityStatus
from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.models.relationship_names import RelationshipName
from core.models.relationship_registry import LABEL_CONFIGS, validate_relationship
from core.ports.query_types import FocusState
from core.services.ingestion.config import generate_ingestion_relationship_config
from core.services.user.unified_user_context import UserContext
from core.services.user.user_activity_service import InvalidationReason
from core.services.user.user_context_populator import UserContextPopulator
from core.services.user_service import UserService
from core.utils.result_simplified import ErrorCategory, Result
from tests.helpers.seed_uids import seed_user_uid
from ui.activities.focus_section import FocusSection, FocusSectionContent, focus_section_id

FOCUSES_ON = RelationshipName.FOCUSES_ON
TASK, GOAL = EntityType.TASK, EntityType.GOAL
USER = seed_user_uid("focusunit")
APP = Path(__file__).parents[2]


# ---------------------------------------------------------------------------
# The read: a focus is read only among the lists the context holds
# ---------------------------------------------------------------------------


def _context(tasks: list[str], goals: list[str]) -> UserContext:
    context = UserContext(user_uid=USER, username="focusunit")
    context.active_task_uids = tasks
    context.active_goal_uids = goals
    return context


@pytest.mark.parametrize(
    ("edges", "tasks", "goals", "expected"),
    [
        ([], ["t1"], ["g1"], (None, None)),
        (["t1"], ["t1", "t2"], ["g1"], ("t1", None)),
        (["g1"], ["t1"], ["g1"], (None, "g1")),
        (["g1", "t2"], ["t1", "t2"], ["g1"], ("t2", "g1")),
        (["t2", "g1"], ["t1", "t2"], ["g1"], ("t2", "g1")),
        # The edge still points at a task that is no longer open, a goal no longer active.
        (["t9"], ["t1"], ["g1"], (None, None)),
        (["t9", "g9"], ["t1"], ["g1"], (None, None)),
        (["t9", "g1"], ["t1"], ["g1"], (None, "g1")),
        (["t1"], [], [], (None, None)),
    ],
)
def test_the_populator_reads_each_focus_from_its_own_list(
    edges: list[str], tasks: list[str], goals: list[str], expected: tuple[str | None, str | None]
) -> None:
    context = _context(tasks, goals)

    UserContextPopulator().populate_focus(context, edges)

    assert (context.current_task_focus, context.primary_goal_focus) == expected


def test_both_builds_populate_the_focus_from_their_own_rows() -> None:
    populator = UserContextPopulator()

    standard = UserContext(user_uid=USER, username="focusunit")
    data = empty_context_data()
    data["tasks"]["active_uids"] = ["t1", "t2"]
    data["goals"]["active_uids"] = ["g1"]
    data["focus_uids"] = ["g1", "t2", "t9"]
    populator.populate_from_consolidated_data(standard, data)

    rich = UserContext(user_uid=USER, username="focusunit")
    populator.populate_standard_fields(
        rich,
        {
            "active_task_uids": ["t1", "t2"],
            "active_goal_uids": ["g1"],
            "habit_adherence": [],
            "focus_uids": ["g1", "t2", "t9"],
        },
    )

    for context in (standard, rich):
        assert (context.current_task_focus, context.primary_goal_focus) == ("t2", "g1")
    assert empty_context_data()["focus_uids"] == []


def test_each_build_reads_the_edges_in_one_statement_it_already_runs() -> None:
    read = f"[(user)-[:{FOCUSES_ON.value}]->(focus:Entity) | focus.uid]"

    assert CONSOLIDATED_QUERY.count(read) == 1
    assert f"{read} AS focus_uids" in CONSOLIDATED_QUERY
    reading = [name for name, statement in RICH_CONTEXT_STATEMENTS if read in statement]
    assert reading == ["learner_state"]
    assert LEARNER_STATE_QUERY.count(f"focus_uids: {read}") == 1
    for statement in (CONSOLIDATED_QUERY, LEARNER_STATE_QUERY):
        assert "__FOCUS_UIDS__" not in statement


# ---------------------------------------------------------------------------
# One definition of the statuses a focus may hold
# ---------------------------------------------------------------------------


def test_a_focus_may_hold_the_statuses_the_context_lists_and_no_other() -> None:
    assert set(FOCUS_KINDS) == {TASK, GOAL}
    assert FOCUS_KINDS[TASK].label is NeoLabel.TASK
    assert FOCUS_KINDS[GOAL].label is NeoLabel.GOAL
    assert list(FOCUS_KINDS[TASK].statuses) == STATUS_PARAMS["open_task_statuses"]
    assert list(FOCUS_KINDS[GOAL].statuses) == [STATUS_PARAMS["status_active"]]
    for kind in FOCUS_KINDS.values():
        assert not [status for status in kind.statuses if EntityStatus(status).is_terminal()]


def test_the_statements_that_list_open_tasks_and_active_goals_read_those_parameters() -> None:
    """The lists the populator reads a focus from are filled under the same parameters
    the door's statuses are taken from."""
    tasks_and_goals = dict(RICH_CONTEXT_STATEMENTS)["tasks_and_goals"]
    for statement in (CONSOLIDATED_QUERY, tasks_and_goals):
        assert (
            "collect(CASE WHEN task.status IN $open_task_statuses THEN task.uid END) "
            "as active_task_uids" in statement
        )
        assert (
            "collect(CASE WHEN goal.status = $status_active THEN goal.uid END) "
            "as active_goal_uids" in statement
        )


# ---------------------------------------------------------------------------
# The user service
# ---------------------------------------------------------------------------


def _state(**changes: str | bool | None) -> FocusState:
    state: FocusState = {
        "uid": "task_1",
        "status": "active",
        "eligible": True,
        "is_focus": True,
        "other_uid": None,
        "other_title": None,
    }
    state.update(changes)  # type: ignore[typeddict-item]
    return state


@dataclass
class _Rig:
    service: UserService
    repo: MagicMock
    drop_cache: AsyncMock


_MOVED = _state()
_REFUSED = _state(eligible=False, is_focus=False)
_CLEARED = _state(is_focus=False)


def _service(*, moved: FocusState | None = _MOVED, cleared: FocusState | None = _CLEARED) -> _Rig:
    """A service over a repo whose two writes answer the state they left."""
    repo = MagicMock()
    repo.move_focus = AsyncMock(return_value=Result.ok(moved))
    repo.clear_focus = AsyncMock(return_value=Result.ok(cleared))
    repo.get_focus_state = AsyncMock(return_value=Result.ok(_state()))
    service = UserService(user_repo=repo)
    drop_cache = AsyncMock()
    service.activity.invalidate_context = drop_cache  # type: ignore[method-assign]
    return _Rig(service, repo, drop_cache)


async def test_a_move_drops_the_cached_context_at_once_and_answers_the_state() -> None:
    """The answer is the state the write left: no read follows it."""
    rig = _service()

    result = await rig.service.set_focus(USER, TASK, "task_1")

    assert result.is_ok
    assert result.value == _state()
    rig.repo.get_focus_state.assert_not_awaited()
    (user, uid, kind, set_at), _ = rig.repo.move_focus.await_args
    assert (user, uid, kind) == (USER, "task_1", TASK)
    assert set_at.utcoffset() == timedelta(0)
    rig.drop_cache.assert_awaited_once_with(
        USER, reason=InvalidationReason.FOCUS_MOVED, immediate=True
    )


@pytest.mark.parametrize(
    ("kind", "resource", "refusal"),
    [
        (TASK, "Task", "Only an open task can be your focus"),
        (GOAL, "Goal", "Only an active goal can be your primary goal"),
    ],
)
async def test_a_move_that_wrote_nothing_is_an_error_and_drops_no_cache(
    kind: EntityType, resource: str, refusal: str
) -> None:
    absent = _service(moved=None)
    not_found = await absent.service.set_focus(USER, kind, "x_1")
    assert not_found.expect_error().category is ErrorCategory.NOT_FOUND
    assert resource in not_found.expect_error().message

    not_open = _service(moved=_REFUSED)
    refused = await not_open.service.set_focus(USER, kind, "x_1")
    assert refused.expect_error().category is ErrorCategory.BUSINESS
    assert refused.expect_error().message == refusal

    for rig in (absent, not_open):
        rig.drop_cache.assert_not_awaited()
        rig.repo.get_focus_state.assert_not_awaited()


async def test_a_clear_drops_the_cache_at_once_and_answers_the_state_it_left() -> None:
    elsewhere = _state(is_focus=False, other_uid="goal_2", other_title="Another goal")
    rig = _service(cleared=elsewhere)

    result = await rig.service.clear_focus(USER, GOAL, "goal_1")

    assert result.is_ok
    assert result.value == elsewhere
    rig.repo.get_focus_state.assert_not_awaited()
    rig.drop_cache.assert_awaited_once_with(
        USER, reason=InvalidationReason.FOCUS_MOVED, immediate=True
    )


async def test_nothing_owned_under_the_uid_is_not_found_and_drops_no_cache() -> None:
    rig = _service(cleared=None)
    rig.repo.get_focus_state = AsyncMock(return_value=Result.ok(None))

    for result in (
        await rig.service.get_focus_state(USER, TASK, "task_9"),
        await rig.service.clear_focus(USER, TASK, "task_9"),
    ):
        assert result.expect_error().category is ErrorCategory.NOT_FOUND
    rig.drop_cache.assert_not_awaited()


@pytest.mark.parametrize("kind", [EntityType.HABIT, EntityType.PRINCIPLE, EntityType.PATH_STEP])
async def test_a_focus_is_a_task_or_a_goal_and_nothing_else(kind: EntityType) -> None:
    rig = _service()

    for result in (
        await rig.service.set_focus(USER, kind, "x_1"),
        await rig.service.clear_focus(USER, kind, "x_1"),
        await rig.service.get_focus_state(USER, kind, "x_1"),
    ):
        assert result.expect_error().category is ErrorCategory.VALIDATION
    rig.repo.move_focus.assert_not_awaited()
    rig.repo.clear_focus.assert_not_awaited()
    rig.repo.get_focus_state.assert_not_awaited()
    rig.drop_cache.assert_not_awaited()


# ---------------------------------------------------------------------------
# The section
# ---------------------------------------------------------------------------


def test_the_region_is_stable_announced_and_as_high_as_its_button() -> None:
    region = to_xml(FocusSection(TASK, "task_1", EntityStatus.ACTIVE))

    assert f'id="{focus_section_id("task_1")}"' in region
    assert 'hx-get="/tasks/task_1/focus"' in region
    assert 'hx-trigger="load"' in region
    assert 'hx-swap="innerHTML"' in region
    assert 'aria-live="polite"' in region
    assert "min-h-11" in region
    assert 'hx-get="/goals/goal_1/focus"' in to_xml(
        FocusSection(GOAL, "goal_1", EntityStatus.ACTIVE)
    )


@pytest.mark.parametrize("status", sorted(EntityStatus, key=str))
def test_a_finished_thing_has_no_region(status: EntityStatus) -> None:
    assert (FocusSection(TASK, "task_1", status) == "") == status.is_terminal()


@pytest.mark.parametrize(
    "stored", [None, "completed", "pending", "ACTIVE", "no status has this name"]
)
def test_the_section_reads_no_stored_status(stored: str | None) -> None:
    """The statement decided eligibility: a status the page's own reader takes by an
    alias, or one no reader takes, is shown by that verdict and never parsed here."""
    held = to_xml(FocusSectionContent(TASK, _state(status=stored)))
    not_open = to_xml(
        FocusSectionContent(TASK, _state(status=stored, eligible=False, is_focus=False))
    )

    assert "This is your focus" in held
    assert "Only an open task can be your focus." in not_open


def test_each_button_is_44_pixels_high_on_a_phone_and_swaps_its_own_region() -> None:
    held = to_xml(FocusSectionContent(TASK, _state()))
    none = to_xml(FocusSectionContent(TASK, _state(is_focus=False)))

    for html, path in ((held, "/api/tasks/task_1/focus/clear"), (none, "/api/tasks/task_1/focus")):
        button = re.search(r"<button[^>]*>", html)
        assert button is not None
        tag = button.group(0)
        assert "min-h-11" in tag
        assert f'hx-post="{path}"' in tag
        assert 'hx-target="#focus-task_1"' in tag
        assert 'hx-swap="innerHTML"' in tag
        assert 'hx-disabled-elt="this"' in tag
        assert 'type="button"' in tag
        assert html.count("<button") == 1


def test_another_focus_is_named_with_a_link_that_wraps() -> None:
    elsewhere = to_xml(
        FocusSectionContent(
            GOAL,
            _state(uid="goal_1", is_focus=False, other_uid="goal_2", other_title="Run a marathon"),
        )
    )

    assert "Make this my primary goal" in elsewhere
    assert "Your primary goal now:" in elsewhere
    link = re.search(r"<a [^>]*>Run a marathon</a>", elsewhere)
    assert link is not None
    assert 'href="/goals/detail?uid=goal_2"' in link.group(0)
    assert "break-words" in link.group(0)


def test_a_thing_that_is_not_open_says_why_and_offers_no_button() -> None:
    task = to_xml(
        FocusSectionContent(TASK, _state(status="paused", eligible=False, is_focus=False))
    )
    goal = to_xml(FocusSectionContent(GOAL, _state(status="draft", eligible=False, is_focus=False)))

    assert "Only an open task can be your focus." in task
    assert "Only an active goal can be your primary goal." in goal
    assert "<button" not in task + goal


# ---------------------------------------------------------------------------
# No other writer can be handed the type
# ---------------------------------------------------------------------------


def test_the_focus_and_the_life_path_are_held_one_per_user_and_kind() -> None:
    held = {name for name in RelationshipName if name.is_one_per_user_and_kind()}
    assert held == {FOCUSES_ON, RelationshipName.ULTIMATE_PATH}


def test_no_registry_config_names_the_type() -> None:
    """Every config-driven writer — a link door, a relationship key, a file's link
    field — takes its types from these configs; the generic writers validate against
    them by the source's label."""
    for label, config in LABEL_CONFIGS.items():
        assert not validate_relationship(label, FOCUSES_ON.value), label
        assert FOCUSES_ON not in {spec.relationship for spec in config.relationships}, label
    assert LABEL_CONFIGS["User"].relationships == ()

    fields = [
        (entity_type, field, info)
        for entity_type in EntityType
        for field, info in (generate_ingestion_relationship_config(entity_type) or {}).items()
    ]
    assert len(fields) > 40
    for entity_type, field, info in fields:
        assert info["rel_type"] != FOCUSES_ON.value, (entity_type, field)
    # One field of one type reaches a user: the teacher an exercise file names.
    assert [
        (entity_type, field, info["rel_type"])
        for entity_type, field, info in fields
        if info["target_label"] == NeoLabel.USER.value
    ] == [(EntityType.EXERCISE, "teacher", RelationshipName.REVIEWED_BY.value)]


@pytest.mark.parametrize("endpoint_label", ["Entity", None])
def test_the_batch_builder_refuses_the_type(endpoint_label: str | None) -> None:
    with pytest.raises(ValueError, match="FOCUSES_ON is written only by"):
        BatchCypherBuilder.build_relationship_create_query(FOCUSES_ON.value, endpoint_label)
    with pytest.raises(ValueError, match="FOCUSES_ON is written only by"):
        BatchCypherBuilder.build_relationship_create_queries(
            [("user_1", "task_1", FOCUSES_ON.value, None)], endpoint_label=endpoint_label
        )
    assert "MERGE" in BatchCypherBuilder.build_relationship_create_query(
        RelationshipName.PINNED.value, endpoint_label
    )


def test_the_user_backends_shared_edge_writer_is_handed_two_literal_types() -> None:
    """It binds a user and merges the type it is handed: its callers are in its own
    file and each names its type as a literal."""
    source = (APP / "adapters/persistence/neo4j/user_backend.py").read_text()
    handed = [
        call.args[2]
        for call in ast.walk(ast.parse(source))
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "_merge_user_edge"
    ]

    assert sorted(ast.literal_eval(arg) for arg in handed) == ["BOOKMARKED", "INTERESTED_IN"]
    others = [
        path
        for tree in ("adapters", "core", "services_bootstrap", "ui")
        for path in (APP / tree).rglob("*.py")
        if path.name != "user_backend.py" and "_merge_user_edge" in path.read_text()
    ]
    assert others == []


def test_the_type_is_no_lateral_hierarchy_or_semantic_type() -> None:
    assert not FOCUSES_ON.is_lateral_relationship()
    assert not FOCUSES_ON.is_parent_child_relationship()
    assert FOCUSES_ON.replaces_reverse() is None
    assert FOCUSES_ON.value not in {name.to_neo4j_name() for name in SemanticRelationshipType}
    persistence = "".join(
        path.read_text() for path in (APP / "adapters/persistence/neo4j").rglob("*.py")
    )
    configured = set(
        re.findall(r"(?:forward|inverse)_rel=RelationshipName\.([A-Z_]+)", persistence)
    )
    assert len(configured) >= 6
    assert FOCUSES_ON.name not in configured


def test_three_statements_name_the_type_and_one_merges_it() -> None:
    """The move, the clear and the page's read on the user backend, and the one key
    both context statements read. A new statement that names the type joins this list
    with its reason."""
    naming: dict[str, int] = {}
    for tree in ("adapters", "services_bootstrap", "ui", "scripts"):
        for path in (APP / tree).rglob("*.py"):
            count = path.read_text().count("FOCUSES_ON")
            if count:
                naming[str(path.relative_to(APP))] = count

    assert set(naming) == {
        "adapters/persistence/neo4j/user_backend.py",
        "adapters/persistence/neo4j/user_context_queries.py",
    }
    backend = (APP / "adapters/persistence/neo4j/user_backend.py").read_text()
    assert backend.count("RelationshipName.FOCUSES_ON.value") == 4
    assert backend.count("MERGE (u)-[r:{RelationshipName.FOCUSES_ON.value}]->(t)") == 1
    assert len(re.findall(r"MERGE[^\n]*FOCUSES_ON", backend)) == 1
