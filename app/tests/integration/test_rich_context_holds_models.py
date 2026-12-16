"""The rich context holds each node as its model, and names the ones it could not read.

One learner, seeded through the app's own doors (the create routes, the content-vault
ingest) with the edges the rich build reads, holds one of each of the nine kinds. Two
stored values are then set around the write gate, the way a stray value arrives: an
active task's priority and an in-progress step's learning level, each a value its enum
refuses. ``build_rich`` builds the context; each test reads one thing off it:

- every kind's items hold the node's model, its enums and dates read (an event's
  driver ``Time`` values among them);
- the two refused nodes are in no list and are named in ``unread_rich_nodes``;
- the tasks planner leaves the refused task out and answers the rest;
- Askesis passes over the refused step, engaged and ranked first, and names it;
- the admin activity snapshot lists both refused nodes;
- a viewed path step is no Ku item, and a viewed Ku keeps its interaction data.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.choice.choice import Choice
from core.models.enums import Domain, Priority
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.ku.ku import Ku
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.services.askesis.context_retriever import ContextRetriever
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.production_backends import build_ingestion_service
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import create, signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx

    from core.services.user.unified_user_context import RichUserContext

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.stores_unreadable_value(
        "an active task's priority and an in-progress step's learning level, each refused"
    ),
    NEEDS_THE_APP,
]

MARK = "zzzrchm"
USER = seed_user_uid(MARK)
# Curriculum uids do not carry the mark: the rig wipes every node whose uid holds it on
# entry, and the fixture removes these itself.
_CURRICULUM = "rich-context-models"
KU_MASTERED = f"ku.{_CURRICULUM}.breath"
KU_VIEWED = f"ku.{_CURRICULUM}.labels"
STEP_READ = f"ps.{_CURRICULUM}.naming"
STEP_REFUSED = f"ps.{_CURRICULUM}.noticing"
PATH = f"lp.{_CURRICULUM}.feelings"
_FILES = {
    KU_MASTERED: "type: ku\ntitle: Breath Awareness\n",
    KU_VIEWED: "type: ku\ntitle: Labelling Thoughts\n",
    STEP_READ: (
        "type: path_step\ntitle: Naming A Feeling\nlearning_level: beginner\n"
        "intent: Practise naming\npublication_state: published\n"
    ),
    STEP_REFUSED: (
        "type: path_step\ntitle: Noticing A Feeling\nlearning_level: beginner\n"
        "intent: Practise noticing\npublication_state: published\n"
    ),
    PATH: "type: learning_path\ntitle: Feelings 101\npublication_state: published\n",
}


class Env:
    def __init__(
        self,
        client: httpx.AsyncClient,
        services: Any,  # boundary: the composed Services container
        context: RichUserContext,
        uids: dict[str, str],
    ) -> None:
        self.client = client
        self.services = services
        self.context = context
        self.uids = uids


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Env]:
    services = skuel_app.state.services
    driver = services.neo4j_driver
    vault = tmp_path_factory.mktemp("rich_context_models")
    ingestion = build_ingestion_service(driver=driver, default_user_uid=INGESTION_TEST_OWNER)
    for uid, frontmatter in _FILES.items():
        path = vault / f"{uid}.md"
        path.write_text(f"---\nuid: {uid}\n{frontmatter}---\n\nA short body.\n", encoding="utf-8")
        assert (await ingestion.ingest_file(path)).is_ok, uid
    try:
        async with signed_in_client(skuel_app, USER, MARK) as http:
            today = today_in(current_zone())
            uids = {
                "goal": await create(
                    http, "goals", "Feel steadier", target_date=str(today + timedelta(days=30))
                ),
                "task_read": await create(
                    http,
                    "tasks",
                    "Sit for two minutes",
                    status="active",
                    priority="high",
                    due_date=str(today),
                ),
                "task_refused": await create(
                    http,
                    "tasks",
                    "Write one feeling down",
                    status="active",
                    due_date=str(today + timedelta(days=3)),
                ),
                # Refused too, and waits on the read task: what reads its dependency.
                "task_refused_waiting": await create(
                    http,
                    "tasks",
                    "Name the feeling",
                    status="active",
                    due_date=str(today + timedelta(days=4)),
                ),
                "habit": await create(http, "habits", "Morning breath"),
                "event": await create(
                    http,
                    "events",
                    "Breath circle",
                    event_date=str(today + timedelta(days=1)),
                    start_time="09:00",
                    end_time="09:30",
                ),
                "principle": await create(http, "principles", "Notice before acting"),
                "choice": await create(http, "choices", "Join the circle"),
            }
            statements = [
                "MATCH (u:User {uid: $user}) SET u.role = 'MEMBER' RETURN count(u) AS n",
                "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku_mastered}) MERGE (u)-[m:MASTERED]->(k) SET m.mastery_score = 0.9, m.mastered_at = datetime(), m.confidence = 0.8 RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku_viewed}) MERGE (u)-[ip:IN_PROGRESS]->(k) SET ip.progress = 0.4 RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku_viewed}) MERGE (u)-[v:VIEWED]->(k) SET v.view_count = 3, v.time_spent_seconds = 90, v.last_viewed_at = datetime() RETURN count(*) AS n",
                "MATCH (lp:LearningPath {uid: $path}), (s:PathStep {uid: $step_read}) MERGE (lp)-[:HAS_STEP {sequence: 1}]->(s) RETURN count(*) AS n",
                "MATCH (lp:LearningPath {uid: $path}), (s:PathStep {uid: $step_refused}) MERGE (lp)-[:HAS_STEP {sequence: 2}]->(s) RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (lp:LearningPath {uid: $path}) MERGE (u)-[:ENROLLED_IN]->(lp) RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (s:PathStep {uid: $step_read}) MERGE (u)-[:IN_PROGRESS]->(s) RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (s:PathStep {uid: $step_refused}) MERGE (u)-[:IN_PROGRESS]->(s) RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (s:PathStep {uid: $step_refused}) MERGE (u)-[r:ENGAGED_WITH]->(s) SET r.uid = $engagement, r.state = 'engaged', r.since = datetime() RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (s:PathStep {uid: $step_read}) MERGE (u)-[v:VIEWED]->(s) SET v.view_count = 2, v.time_spent_seconds = 60, v.last_viewed_at = datetime() RETURN count(*) AS n",
                "MATCH (later:Task {uid: $task_waiting}), (first:Task {uid: $task_read}) MERGE (later)-[:DEPENDS_ON]->(first) RETURN count(*) AS n",
                # The stray values, set around the write gate.
                "MATCH (t:Task {uid: $task_refused}) SET t.priority = 'urgent-ish' RETURN count(t) AS n",
                "MATCH (t:Task {uid: $task_waiting}) SET t.priority = 'urgent-ish' RETURN count(t) AS n",
                "MATCH (s:PathStep {uid: $step_refused}) SET s.learning_level = 'expert-ish' RETURN count(s) AS n",
            ]
            params = {
                "user": USER,
                "ku_mastered": KU_MASTERED,
                "ku_viewed": KU_VIEWED,
                "path": PATH,
                "step_read": STEP_READ,
                "step_refused": STEP_REFUSED,
                "engagement": "eng_7e57a5ce5157c0de",
                "task_refused": uids["task_refused"],
                "task_read": uids["task_read"],
                "task_waiting": uids["task_refused_waiting"],
            }
            async with driver.session() as session:
                for statement in statements:
                    record = await (await session.run(statement, **params)).single()
                    assert record is not None and record["n"] == 1, statement
            built = await services.context.context_builder.build_rich(USER)
            assert built.is_ok, built
            yield Env(http, services, built.value, uids)
    finally:
        async with driver.session() as session:
            await session.run(
                "MATCH (n:Entity) WHERE n.uid IN $uids DETACH DELETE n", uids=list(_FILES)
            )


def _models(items: list[Any], key: str) -> list[Any]:  # boundary: one kind's items
    return [item[key] for item in items]


async def test_every_kind_holds_its_model_with_its_values_read(env: Env) -> None:
    rich = env.context.entities_rich
    [task] = _models(rich.get("tasks", []), "entity")
    assert isinstance(task, Task)
    assert (task.uid, task.status, task.priority) == (
        env.uids["task_read"],
        EntityStatus.ACTIVE,
        Priority.HIGH,
    )
    assert type(task.due_date) is date

    [event] = _models(rich.get("events", []), "entity")
    assert isinstance(event, Event)
    # The driver hands the stored times as its own Time; the model holds times.
    assert (event.start_time, event.end_time) == (time(9, 0), time(9, 30))

    [goal] = _models(rich.get("goals", []), "entity")
    assert isinstance(goal, Goal) and goal.uid == env.uids["goal"]
    [habit] = _models(rich.get("habits", []), "entity")
    assert isinstance(habit, Habit) and habit.uid == env.uids["habit"]
    [principle] = _models(rich.get("principles", []), "entity")
    assert isinstance(principle, Principle) and principle.uid == env.uids["principle"]
    [choice] = _models(rich.get("choices", []), "entity")
    assert isinstance(choice, Choice) and choice.uid == env.uids["choice"]

    kus = env.context.knowledge_units_rich
    assert set(kus) == {KU_MASTERED, KU_VIEWED}
    assert all(isinstance(item["ku"], Ku) for item in kus.values())
    # A Ku with no stored domain reads as the model's default, as every Ku read does.
    assert kus[KU_MASTERED]["ku"].domain is Domain.KNOWLEDGE

    [path] = _models(env.context.enrolled_paths_rich, "path")
    assert isinstance(path, LearningPath) and path.uid == PATH
    [step] = _models(env.context.active_path_steps_rich, "step")
    assert isinstance(step, PathStep) and step.uid == STEP_READ
    # The same models again under entities_rich: each node was read once.
    assert _models(rich.get("path_steps", []), "entity") == [step]
    assert rich.get("path_steps", [])[0]["entity"] is step
    assert rich.get("learning_paths", [])[0]["entity"] is path


async def test_the_refused_nodes_are_in_no_list_and_named_once(env: Env) -> None:
    named = [(node.kind, node.uid, node.title) for node in env.context.unread_rich_nodes]
    assert sorted(named) == sorted(
        [
            (EntityType.TASK, env.uids["task_refused"], "Write one feeling down"),
            (EntityType.TASK, env.uids["task_refused_waiting"], "Name the feeling"),
            (EntityType.PATH_STEP, STEP_REFUSED, "Noticing A Feeling"),
        ]
    )
    reasons = {node.uid: node.reason for node in env.context.unread_rich_nodes}
    assert "priority='urgent-ish'" in reasons[env.uids["task_refused"]]
    assert "learning_level='expert-ish'" in reasons[STEP_REFUSED]
    assert env.uids["task_refused"] in env.context.active_task_uids
    assert STEP_REFUSED in env.context.current_ps_uids


async def test_the_tasks_planner_leaves_the_refused_task_out(env: Env) -> None:
    # The unblocked refused task: actionable if it were read.
    assert env.uids["task_refused"] not in env.context.task_dependencies
    result = await env.services.tasks.get_actionable_tasks_for_user(env.context, 10)

    assert result.is_ok, result
    assert [task.uid for task in result.value] == [env.uids["task_read"]]


async def test_askesis_passes_over_the_refused_step_and_names_it(env: Env) -> None:
    retriever = ContextRetriever(ps_engagement_service=env.services.ps_engagement)

    choice = await retriever.choose_path_step(USER, env.context)

    assert choice.chosen is not None
    assert choice.chosen.path_step.uid == STEP_READ
    assert choice.unopened_notice() == (
        "I couldn't open your step \"Noticing A Feeling\" just now, so I'm working from "
        '"Naming A Feeling".'
    )


async def test_a_refused_tasks_dependency_is_not_read_so_nothing_counts_it_blocked(
    env: Env,
) -> None:
    refused = env.uids["task_refused_waiting"]
    # The uid list still names the task; its row, and the dependency read off it, are absent.
    assert refused in env.context.active_task_uids
    assert refused not in env.context.task_dependencies
    assert refused not in env.context.get_blocked_tasks()

    dashboard = await env.client.get("/api/context/dashboard")
    assert dashboard.status_code == 200
    assert dashboard.json()["tasks"]["blocked_count"] == 0


async def test_the_admin_snapshot_lists_the_refused_nodes(env: Env) -> None:
    result = await env.services.activity_report.create_snapshot(
        env.context, "7d", admin_uid=seed_user_uid(f"{MARK}_admin")
    )

    assert result.is_ok, result
    listed = {(node["kind"], node["uid"], node["title"]) for node in result.value["unread_nodes"]}
    assert listed == {
        ("task", env.uids["task_refused"], "Write one feeling down"),
        ("task", env.uids["task_refused_waiting"], "Name the feeling"),
        ("path_step", STEP_REFUSED, "Noticing A Feeling"),
    }
    assert all("is unreadable" in node["reason"] for node in result.value["unread_nodes"])


async def test_the_window_lists_the_viewed_ku_and_not_the_viewed_step(env: Env) -> None:
    window = {str(item["entity"].uid): item for item in env.context.entities_rich.get("ku", [])}

    assert STEP_READ not in window
    assert set(window) == {KU_MASTERED, KU_VIEWED}
    viewed = window[KU_VIEWED]
    assert isinstance(viewed["entity"], Ku)
    assert viewed["graph_context"]["interaction_type"] == "viewed"
    assert viewed["graph_context"]["view_count"] == 3
    assert window[KU_MASTERED]["graph_context"]["interaction_type"] == "mastered"


async def test_a_step_with_no_stored_time_reads_the_model_default_everywhere(env: Env) -> None:
    # The vault file authors no estimated_time_minutes, so the node stores none.
    async with env.services.neo4j_driver.session() as session:
        record = await (
            await session.run(
                "MATCH (s:PathStep {uid: $uid}) RETURN s.estimated_time_minutes AS minutes",
                uid=STEP_READ,
            )
        ).single()
    assert record is not None and record["minutes"] is None

    fetched = await env.services.ps.core.backend.get(STEP_READ)
    assert fetched.is_ok and fetched.value is not None
    assert fetched.value.estimated_time_minutes == 15
    # The context reads the same default, whatever the caller's own default.
    assert env.context.estimated_minutes(STEP_READ, 30) == 15
    assert env.context.estimated_minutes(STEP_READ, 60) == 15

    # The PathStep page's hero, the fragment the page loads, shows the same minutes.
    page = await env.client.get(f"/explore/ps/{STEP_READ}/content")
    assert page.status_code == 200
    assert "Naming A Feeling" in page.text
    assert " 15 min" in page.text
