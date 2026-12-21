"""A stored scalar of another kind fails the mapper's read; the rich context passes over it.

One learner, seeded through the app's own doors (the create routes, the content-vault
ingest) with the edges the rich build reads, has two path steps in progress and two
active tasks. Two stored values are then set around the write gate, the way a node
written before the gate, or by a raw statement, holds one: a step's
``estimated_time_minutes`` as the text ``'30'`` and a task's ``description`` as the number
``42``. Each test reads one thing:

- each node's backend read answers SYSTEM, naming the field;
- the rich context builds, holds neither node and names both in ``unread_rich_nodes``;
- ``GET /insights/hub/learn-next`` answers, its capacity walk over the minutes it can read;
- the stored-value census names both.

The app runs bootstrapped over its own graph (``tests/integration/_activity_link_rig.py``).
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.models.enums.entity_enums import EntityType
from core.utils.result_simplified import ErrorCategory
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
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
        "a step's minutes stored as text and a task's description stored as a number, each refused"
    ),
    NEEDS_THE_APP,
]

MARK = "zzzwkread"
USER = seed_user_uid(MARK)
# Curriculum uids do not carry the mark: the rig wipes every node whose uid holds it on
# entry, and the fixture removes these itself.
_CURRICULUM = "wrong-kind-read"
KU_MASTERED = f"ku.{_CURRICULUM}.breath"
KU_LEARNING = f"ku.{_CURRICULUM}.labels"
STEP_READ = f"ps.{_CURRICULUM}.naming"
STEP_TEXT_MINUTES = f"ps.{_CURRICULUM}.noticing"
PATH = f"lp.{_CURRICULUM}.feelings"
_FILES = {
    KU_MASTERED: "type: ku\ntitle: Breath Awareness\n",
    KU_LEARNING: "type: ku\ntitle: Labelling Thoughts\n",
    STEP_READ: (
        "type: path_step\ntitle: Naming A Feeling\nlearning_level: beginner\n"
        "intent: Practise naming\npublication_state: published\n"
    ),
    STEP_TEXT_MINUTES: (
        "type: path_step\ntitle: Noticing A Feeling\nlearning_level: beginner\n"
        "intent: Practise noticing\nestimated_time_minutes: 30\npublication_state: published\n"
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
    vault = tmp_path_factory.mktemp("wrong_kind_read")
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
                    http, "tasks", "Sit for two minutes", status="active", due_date=str(today)
                ),
                "task_number_description": await create(
                    http,
                    "tasks",
                    "Write one feeling down",
                    status="active",
                    due_date=str(today + timedelta(days=3)),
                ),
            }
            statements = [
                "MATCH (u:User {uid: $user}) SET u.role = 'MEMBER' RETURN count(u) AS n",
                "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku_mastered}) MERGE (u)-[m:MASTERED]->(k) SET m.mastery_score = 0.9, m.mastered_at = datetime(), m.confidence = 0.8 RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (k:Ku {uid: $ku_learning}) MERGE (u)-[ip:IN_PROGRESS]->(k) SET ip.progress = 0.4 RETURN count(*) AS n",
                "MATCH (lp:LearningPath {uid: $path}), (s:PathStep {uid: $step_read}) MERGE (lp)-[:HAS_STEP {sequence: 1}]->(s) RETURN count(*) AS n",
                "MATCH (lp:LearningPath {uid: $path}), (s:PathStep {uid: $step_text}) MERGE (lp)-[:HAS_STEP {sequence: 2}]->(s) RETURN count(*) AS n",
                "MATCH (s:PathStep {uid: $step_text}), (k:Ku {uid: $ku_learning}) MERGE (s)-[:USES_KU]->(k) RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (lp:LearningPath {uid: $path}) MERGE (u)-[:ENROLLED_IN]->(lp) RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (s:PathStep {uid: $step_read}) MERGE (u)-[:IN_PROGRESS]->(s) RETURN count(*) AS n",
                "MATCH (u:User {uid: $user}), (s:PathStep {uid: $step_text}) MERGE (u)-[:IN_PROGRESS]->(s) RETURN count(*) AS n",
                # The stray values, set around the write gate.
                "MATCH (s:PathStep {uid: $step_text}) SET s.estimated_time_minutes = '30' RETURN count(s) AS n",
                "MATCH (t:Task {uid: $task_number}) SET t.description = 42 RETURN count(t) AS n",
            ]
            params = {
                "user": USER,
                "ku_mastered": KU_MASTERED,
                "ku_learning": KU_LEARNING,
                "path": PATH,
                "step_read": STEP_READ,
                "step_text": STEP_TEXT_MINUTES,
                "task_number": uids["task_number_description"],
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


async def test_each_backend_read_answers_system_naming_the_field(env: Env) -> None:
    step = await env.services.ps.core.backend.get(STEP_TEXT_MINUTES)
    task = await env.services.tasks.core.backend.get(env.uids["task_number_description"])

    for result, field in ((step, "estimated_time_minutes"), (task, "description")):
        assert result.is_error, result
        error = result.expect_error()
        assert error.category is ErrorCategory.SYSTEM
        assert field in error.message


async def test_the_rich_context_holds_neither_node_and_names_both(env: Env) -> None:
    named = {(node.kind, node.uid) for node in env.context.unread_rich_nodes}
    assert named == {
        (EntityType.PATH_STEP, STEP_TEXT_MINUTES),
        (EntityType.TASK, env.uids["task_number_description"]),
    }
    reasons = {node.uid: node.reason for node in env.context.unread_rich_nodes}
    assert "estimated_time_minutes='30'" in reasons[STEP_TEXT_MINUTES]
    assert "description=42" in reasons[env.uids["task_number_description"]]

    steps = [item["step"].uid for item in env.context.active_path_steps_rich]
    tasks = [item["entity"].uid for item in env.context.entities_rich.get("tasks", [])]
    assert steps == [STEP_READ]
    assert tasks == [env.uids["task_read"]]
    # The step it could not read answers the caller's default, as any unread uid does.
    assert env.context.estimated_minutes(STEP_TEXT_MINUTES, 25) == 25


async def test_learn_next_answers(env: Env) -> None:
    response = await env.client.get("/insights/hub/learn-next")

    assert response.status_code == 200, response.text


async def test_the_stored_value_census_names_both(env: Env) -> None:
    census = build_production_backends(env.services.neo4j_driver)["stored_value_census_backend"]

    found = await census.read_unreadable()

    assert found.is_ok, found
    ours = {STEP_TEXT_MINUTES, env.uids["task_number_description"]}
    assert {(r.entity_class, r.uid, r.field) for r in found.value if r.uid in ours} == {
        ("PathStep", STEP_TEXT_MINUTES, "estimated_time_minutes"),
        ("Task", env.uids["task_number_description"], "description"),
    }
