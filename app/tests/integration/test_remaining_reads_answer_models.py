"""The prerequisite-chain, post-write, insight and ingestion-history reads answer models.

Held against a real graph (ADR-092 D3, D6, D8):

- the prerequisite chain answers each end as the model its stored ``entity_type``
  names, a step with its ``embedding``; the gap analysis keeps the steps and drops a
  Ku; a node the mapper refuses fails the read as the backend's SYSTEM ``Result``;
- the read the vault door's completion events are built from answers each entity as
  its model, its dates as dates; a uid with no node is absent, and a refused node
  fails the read;
- the four insight reads answer ``PersistedInsight``, its JSON fields decoded; a
  foreign uid reads as None;
- the ingestion history reads answer ``IngestionHistoryEntry``, each stamp a
  ``datetime``, each entry with its errors.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import pytest

from core.infrastructure.relationships.semantic_relationships import RelationshipMetadata
from core.ingestion.ingestion_types import IngestionHistoryEntry
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.insight.persisted_insight import (
    ActiveInsightFilter,
    InsightImpact,
    InsightType,
    PersistedInsight,
)
from core.models.ku.ku import Ku
from core.models.pathways.path_step import PathStep
from core.models.relationship_names import RelationshipName
from core.models.task.task import Task
from core.services.ingestion.ingestion_history import IngestionHistoryService
from core.services.insight.insight_store import InsightStore
from core.services.ps.ps_graph_service import PsGraphService
from core.utils.result_simplified import ErrorCategory
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from core.models.type_hints import UserUID
    from core.utils.result_simplified import Result

pytestmark = pytest.mark.asyncio

MARK = "laterreads"
VECTOR = [0.25] * 1024


async def _user(driver: AsyncDriver, name: str) -> UserUID:
    uid = seed_user_uid(name)
    async with driver.session() as session:
        await session.run(
            "MERGE (u:User {uid: $uid}) ON CREATE SET u.title = $uid, u.created_at = datetime()",
            uid=uid,
        )
    return uid


async def _set(driver: AsyncDriver, uid: str, key: str, value: object) -> None:
    """Store ``value`` under ``key`` on the node, as a raw-Cypher writer would."""
    async with driver.session() as session:
        await session.run(
            f"MATCH (n:Entity {{uid: $uid}}) SET n.{key} = $value", uid=uid, value=value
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


async def _chain(production_backends: Any) -> tuple[PathStep, PathStep, Ku]:
    """A target step requiring a step (with a vector) and a Ku, by REQUIRES_KNOWLEDGE."""
    ps_backend = production_backends["ps_backend"]
    target = await _create(ps_backend, PathStep(uid=f"ps.{MARK}.target", title="target"))
    step = await _create(ps_backend, PathStep(uid=f"ps.{MARK}.step", title="step"))
    ku = await _create(production_backends["ku_backend"], Ku(uid=f"ku.{MARK}.atom", title="atom"))
    linked = await ps_backend.create_relationships_batch(
        [
            (
                target.uid,
                end.uid,
                RelationshipName.REQUIRES_KNOWLEDGE.value,
                RelationshipMetadata().to_neo4j_properties(),
            )
            for end in (step, ku)
        ]
    )
    assert linked.is_ok, linked
    return target, step, ku


# ============================================================================
# The prerequisite chain
# ============================================================================


async def test_the_prerequisite_chain_answers_each_end_as_its_model(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    target, step, ku = await _chain(production_backends)
    await _set(neo4j_driver, step.uid, "embedding", VECTOR)
    ps_backend = production_backends["ps_backend"]

    chain = await ps_backend.find_prerequisite_chain(target.uid, depth=3, min_confidence=0.0)

    assert chain.is_ok, chain
    ends = {end.uid: end for end in chain.value}
    assert set(ends) == {step.uid, ku.uid}
    assert type(ends[step.uid]) is PathStep
    assert type(ends[ku.uid]) is Ku
    assert ends[step.uid].embedding == tuple(VECTOR)

    found = await PsGraphService(repo=ps_backend).find_prerequisites(target.uid)

    assert found.is_ok, found
    assert [end.uid for end in found.value] == [step.uid]


@pytest.mark.stores_unreadable_value(
    "a prerequisite step stores a status no EntityStatus names: the refusal is under test"
)
async def test_a_refused_chain_end_fails_the_read_as_a_result(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    target, step, _ = await _chain(production_backends)
    await _set(neo4j_driver, step.uid, "status", f"{MARK}-stray")

    _refused(
        await production_backends["ps_backend"].find_prerequisite_chain(
            target.uid, depth=3, min_confidence=0.0
        ),
        "status",
    )


# ============================================================================
# The vault door's post-write read
# ============================================================================


async def _task(production_backends: Any, user: UserUID) -> Task:
    return await _create(
        production_backends["tasks_backend"],
        Task(
            uid=f"task.{MARK}.done",
            title="done",
            user_uid=user,
            status=EntityStatus.COMPLETED,
            completion_date=date(2026, 3, 14),
            due_date=date(2026, 3, 10),
            actual_minutes=45,
        ),
    )


async def test_the_post_write_read_answers_each_entity_as_its_model(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    task = await _task(production_backends, await _user(neo4j_driver, f"{MARK}_door"))

    found = await production_backends["ingestion_write_backend"].read_entities(
        EntityType.TASK, [task.uid, f"task.{MARK}.absent"]
    )

    assert found.is_ok, found
    assert set(found.value) == {task.uid}
    read = found.value[task.uid]
    assert type(read) is Task
    assert read.user_uid == task.user_uid
    assert read.completion_date == date(2026, 3, 14)
    assert read.due_date == date(2026, 3, 10)
    assert read.actual_minutes == 45


@pytest.mark.stores_unreadable_value(
    "a task stores a status no EntityStatus names: the post-write read's refusal is under test"
)
async def test_a_refused_node_fails_the_post_write_read_as_a_result(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    task = await _task(production_backends, await _user(neo4j_driver, f"{MARK}_stray"))
    await _set(neo4j_driver, task.uid, "status", f"{MARK}-stray")

    _refused(
        await production_backends["ingestion_write_backend"].read_entities(
            EntityType.TASK, [task.uid]
        ),
        "status",
    )


# ============================================================================
# Insights
# ============================================================================


async def test_the_insight_reads_answer_persisted_insights(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    owner = await _user(neo4j_driver, f"{MARK}_insights")
    stranger = await _user(neo4j_driver, f"{MARK}_stranger")
    backend = production_backends["insight_backend"]
    store = InsightStore(backend)
    insight = PersistedInsight(
        uid=PersistedInsight.generate_uid(),
        user_uid=owner,
        insight_type=InsightType.KNOWLEDGE_GAP,
        domain="tasks",
        title="a gap",
        description="a gap in what you know",
        confidence=0.9,
        impact=InsightImpact.HIGH,
        entity_uid=f"task.{MARK}.about",
        related_entities={"goals": ["goal.laterreads.one"]},
        recommended_actions=[{"action": "Read", "rationale": "the gap"}],
    )
    created = await store.create_insight(insight)
    assert created.is_ok, created

    active = await backend.get_active_insights(owner, ActiveInsightFilter(), 10, 0)
    about = await backend.get_insights_for_entity(insight.entity_uid, owner, False)
    one = await backend.get(insight.uid, owner)
    foreign = await backend.get(insight.uid, stranger)

    for page in (active, about):
        assert page.is_ok, page
        (read,) = page.value
        assert type(read) is PersistedInsight
        assert read.uid == insight.uid
        assert read.related_entities == {"goals": ["goal.laterreads.one"]}
        assert read.recommended_actions == [{"action": "Read", "rationale": "the gap"}]
    assert one.is_ok, one
    assert type(one.value) is PersistedInsight
    assert one.value.impact is InsightImpact.HIGH
    assert foreign.is_ok, foreign
    assert foreign.value is None

    dismissed = await store.dismiss_insight(insight.uid, owner, "seen")
    assert dismissed.is_ok, dismissed
    history = await backend.get_insight_history(owner, "dismissed", 10)

    assert history.is_ok, history
    (read,) = history.value
    assert type(read) is PersistedInsight
    assert read.dismissed is True
    assert isinstance(read.dismissed_at, datetime)


# ============================================================================
# Ingestion history
# ============================================================================


async def test_the_history_reads_answer_entries_with_their_stamps_and_errors(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    service = IngestionHistoryService(production_backends["ingestion_backend"])
    started = await service.create_entry(
        "directory", await _user(neo4j_driver, f"{MARK}_admin"), "/vault/docs"
    )
    assert started.is_ok, started
    operation_id = started.value
    error = {
        "file": "/vault/bad.md",
        "error": "Missing title",
        "stage": "validation",
        "error_type": "validation",
        "entity_type": "ku",
        "suggestion": "Add title",
    }
    finished = await service.update_entry(
        operation_id, "completed", {"total_files": 2, "successful": 1, "failed": 1}, [error]
    )
    assert finished.is_ok, finished

    one = await service.get_entry(operation_id)
    page = await service.get_history(limit=10)

    assert one.is_ok, one
    assert page.is_ok, page
    assert [entry.operation_id for entry in page.value] == [operation_id]
    for entry in (one.value, page.value[0]):
        assert type(entry) is IngestionHistoryEntry
        assert isinstance(entry.started_at, datetime)
        assert isinstance(entry.completed_at, datetime)
        assert entry.status == "completed"
        assert entry.stats["failed"] == 1
        assert entry.errors == [error]
    assert (await service.get_entry("no-such-operation")).value is None
