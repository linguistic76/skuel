"""The curriculum, template, designation and entry-search reads answer a model or a typed row.

Held against a real graph, through the service a caller reaches where there is one
(ADR-092 D3, D8):

- the alias search answers Kus, the foundational read PathSteps, the entry-content search
  UserEntries, each read from a node that stores a vector and carrying none of it (the
  vector is node state), and, for a type that is not user-owned, its stored
  ``visibility`` (D8.3); a node the mapper refuses fails the read as
  the backend's SYSTEM ``Result`` (D8.1, D8.4);
- the foundational read ranks PathSteps only, so a Ku with a higher hub score takes no
  place in its limit;
- the links-of-one-reading, bridge and inference reads answer their rows; a link stored
  with no confidence is read, not raised on, and ranked by the value it is read as, so a
  limit keeps the strongest; a bridge or an inference names no user's entity;
- the attached-templates read answers each template's uid and title, oldest first;
- the designation reads answer one row with each stamp as a ``datetime``, ``None`` for
  a user no node holds;
- the cross-domain connections read names each far node by uid and labels, never by its
  property map.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest

from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType
from core.models.enums import Domain
from core.models.enums.metadata_enums import Visibility
from core.models.enums.pipeline import Pipeline
from core.models.goal.goal import Goal
from core.models.ku.ku import Ku
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.relationship_names import RelationshipName
from core.models.templates.task_template import TaskTemplate
from core.models.user_entry.user_entry import UserEntry
from core.services.ku_service import KuService
from core.services.ps.ps_graph_service import PsGraphService
from core.services.ps.ps_semantic_service import PsSemanticService
from core.services.templates import TaskTemplateService
from core.utils.result_simplified import ErrorCategory
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from neo4j import AsyncDriver

    from core.models.type_hints import UserUID
    from core.utils.result_simplified import Result

pytestmark = pytest.mark.asyncio

MARK = "rowreads"
VECTOR = [0.25] * 1024
READING = SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING
LINK = RelationshipName.REQUIRES_KNOWLEDGE.value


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


async def _link(driver: AsyncDriver, source: str, target: str, **props: object) -> None:
    """A ``REQUIRES_KNOWLEDGE`` link from ``source`` to ``target`` holding ``props``."""
    await _cypher(
        driver,
        f"MATCH (s:Entity {{uid: $source}}), (t:Entity {{uid: $target}}) "
        f"CREATE (s)-[r:{LINK}]->(t) SET r = $props",
        source=source,
        target=target,
        props=props,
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


def _step(name: str, **fields: Any) -> PathStep:  # boundary: PathStep fields
    return PathStep(uid=f"ps.{MARK}.{name}", title=f"{MARK} {name}", **fields)


def _ku(name: str, **fields: Any) -> Ku:  # boundary: Ku fields
    return Ku(uid=f"ku.{MARK}.{name}", title=f"{MARK} {name}", **fields)


# ============================================================================
# The model reads
# ============================================================================


async def test_the_alias_search_answers_an_embedded_ku_with_its_visibility(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    ku_backend = production_backends["ku_backend"]
    ku = await _create(ku_backend, _ku("aliased", aliases=("probe alias",)))
    await _set(neo4j_driver, ku.uid, "embedding", VECTOR)
    await _set(neo4j_driver, ku.uid, "visibility", Visibility.PRIVATE.value)
    service = KuService(backend=ku_backend, graph_intel=MagicMock())

    found = await service.search_by_alias("PROBE")

    assert found.is_ok, found
    (read,) = found.value
    assert type(read) is Ku
    assert read.uid == ku.uid
    assert read.aliases == ("probe alias",)
    assert "embedding" not in vars(read)
    assert read.visibility is Visibility.PRIVATE


async def test_the_foundational_read_ranks_path_steps_only(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    ps_backend = production_backends["ps_backend"]
    first = await _create(ps_backend, _step("hub-five"))
    second = await _create(ps_backend, _step("hub-four"))
    ku = await _create(production_backends["ku_backend"], _ku("hub-nine"))
    for uid, score in ((first.uid, 5), (second.uid, 4), (ku.uid, 9)):
        await _set(neo4j_driver, uid, "hub_score", score)
    await _set(neo4j_driver, first.uid, "embedding", VECTOR)

    found = await PsGraphService(repo=ps_backend).get_foundational_knowledge(
        min_hub_score=3, limit=2
    )

    assert found.is_ok, found
    assert [type(step) for step in found.value] == [PathStep, PathStep]
    assert [step.uid for step in found.value] == [first.uid, second.uid]
    assert "embedding" not in vars(found.value[0])


async def test_the_entry_content_search_answers_an_embedded_entry(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_entries")
    backend = production_backends["user_entry_backend"]
    entry = await _create(
        backend,
        UserEntry(
            uid=f"ue.{MARK}.spoken",
            title=f"{MARK} spoken",
            user_uid=user,
            pipeline=Pipeline.TEACHER_REVIEW,
            processed_content="A transcript naming the Probe phrase once.",
        ),
    )
    await _set(neo4j_driver, entry.uid, "embedding", VECTOR)

    found = await backend.search_entry_content(user, "probe phrase")

    assert found.is_ok, found
    (read,) = found.value
    assert type(read) is UserEntry
    assert read.uid == entry.uid
    assert "embedding" not in vars(read)


@pytest.mark.stores_unreadable_value(
    "a ku, a path step and an entry store a status no EntityStatus names: "
    "the backend's refusal is under test"
)
async def test_a_refused_node_fails_each_model_read_as_a_result(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_refused")
    ku = await _create(production_backends["ku_backend"], _ku("stray", aliases=("stray alias",)))
    step = await _create(production_backends["ps_backend"], _step("stray"))
    entry = await _create(
        production_backends["user_entry_backend"],
        UserEntry(
            uid=f"ue.{MARK}.stray",
            title=f"{MARK} stray",
            user_uid=user,
            pipeline=Pipeline.TEACHER_REVIEW,
            processed_content="a stray transcript",
        ),
    )
    await _set(neo4j_driver, step.uid, "hub_score", 5)
    for uid in (ku.uid, step.uid, entry.uid):
        await _set(neo4j_driver, uid, "status", f"{MARK}-stray")

    _refused(
        await KuService(
            backend=production_backends["ku_backend"], graph_intel=MagicMock()
        ).search_by_alias("stray"),
        "status",
    )
    _refused(
        await PsGraphService(repo=production_backends["ps_backend"]).get_foundational_knowledge(
            min_hub_score=3
        ),
        "status",
    )
    _refused(
        await production_backends["user_entry_backend"].search_entry_content(user, "stray"),
        "status",
    )


# ============================================================================
# The link rows
# ============================================================================


async def test_the_links_of_one_reading_answer_their_rows(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    ps_backend = production_backends["ps_backend"]
    step = await _create(ps_backend, _step("reader"))
    weighed = await _create(production_backends["ku_backend"], _ku("a-weighed"))
    bare = await _create(production_backends["ku_backend"], _ku("b-bare"))
    await _link(
        neo4j_driver,
        step.uid,
        weighed.uid,
        semantic_types=[READING.value],
        confidence=0.9,
        strength=0.8,
        notes="weighed",
    )
    await _link(neo4j_driver, step.uid, bare.uid, semantic_types=[READING.value])

    found = await PsSemanticService(repo=ps_backend).get_relationships_by_type(
        step.uid, READING, "outgoing"
    )

    assert found.is_ok, found
    assert found.value == [
        {
            "subject_uid": step.uid,
            "predicate": READING.value,
            "object_uid": weighed.uid,
            "target_title": weighed.title,
            "confidence": 0.9,
            "strength": 0.8,
            "notes": "weighed",
        },
        {
            "subject_uid": step.uid,
            "predicate": READING.value,
            "object_uid": bare.uid,
            "target_title": bare.title,
            "confidence": 1.0,
            "strength": 1.0,
            "notes": None,
        },
    ]


async def test_a_bridge_whose_links_hold_no_confidence_is_read_half_transferable(
    production_backends, goals_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_bridges")
    ps_backend = production_backends["ps_backend"]
    source = await _create(ps_backend, _step("bridge-source", domain=Domain.TECH))
    weighed = await _create(ps_backend, _step("bridge-weighed", domain=Domain.BUSINESS))
    bare = await _create(ps_backend, _step("bridge-bare", domain=Domain.HEALTH))
    shared = await _create(production_backends["ku_backend"], _ku("bridge-shared"))
    unweighed = await _create(production_backends["ku_backend"], _ku("bridge-unweighed"))
    await _link(neo4j_driver, source.uid, shared.uid, confidence=0.9)
    await _link(neo4j_driver, weighed.uid, shared.uid, confidence=0.7)
    await _link(neo4j_driver, source.uid, unweighed.uid)
    await _link(neo4j_driver, bare.uid, unweighed.uid)
    private = await _create(
        goals_backend, Goal(uid=f"goal.{MARK}.private", title=f"{MARK} private", user_uid=user)
    )
    await _link(neo4j_driver, private.uid, unweighed.uid)
    await _link(neo4j_driver, private.uid, shared.uid, confidence=0.9)
    service = PsSemanticService(repo=ps_backend)

    found = await service.discover_semantic_bridges(source.uid)
    strongest = await service.discover_semantic_bridges(source.uid, max_results=1)

    assert found.is_ok, found
    by_target = {bridge["target_uid"]: bridge for bridge in found.value}
    assert set(by_target) == {weighed.uid, bare.uid}
    assert by_target[weighed.uid] == {
        "target_uid": weighed.uid,
        "target_title": weighed.title,
        "target_domain": Domain.BUSINESS.value,
        "bridge_type": LINK,
        "shared_concept": shared.uid,
        "transferability": pytest.approx(0.8),
    }
    assert by_target[bare.uid]["shared_concept"] == unweighed.uid
    assert by_target[bare.uid]["transferability"] == 0.5
    assert strongest.is_ok, strongest
    assert [bridge["target_uid"] for bridge in strongest.value] == [weighed.uid]


async def test_an_inference_whose_links_hold_no_confidence_is_not_confident(
    production_backends, goals_backend, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_inferences")
    ps_backend = production_backends["ps_backend"]
    kus = production_backends["ku_backend"]
    source = await _create(ps_backend, _step("infer-source"))
    via = await _create(kus, _ku("infer-via"))
    target = await _create(kus, _ku("infer-target"))
    bare_via = await _create(kus, _ku("infer-bare-via"))
    bare_target = await _create(kus, _ku("infer-bare-target"))
    await _link(neo4j_driver, source.uid, via.uid, confidence=0.9)
    await _link(neo4j_driver, via.uid, target.uid, confidence=0.9)
    await _link(neo4j_driver, source.uid, bare_via.uid)
    await _link(neo4j_driver, bare_via.uid, bare_target.uid)
    # A user's goals, as the node between and as the target, on links stronger than any
    # above: an unscoped read would rank both first.
    private_via, private_target = [
        await _create(
            goals_backend, Goal(uid=f"goal.{MARK}.{name}", title=f"{MARK} {name}", user_uid=user)
        )
        for name in ("private-via", "private-target")
    ]
    behind = await _create(kus, _ku("infer-behind-goal"))
    await _link(neo4j_driver, source.uid, private_via.uid, confidence=0.95)
    await _link(neo4j_driver, private_via.uid, behind.uid, confidence=0.95)
    await _link(neo4j_driver, via.uid, private_target.uid, confidence=0.95)

    service = PsSemanticService(repo=ps_backend)

    found = await service.infer_relationships(source.uid, min_confidence=0.7)
    strongest = await service.infer_relationships(source.uid, max_inferences=1, min_confidence=0.7)

    assert strongest.is_ok, strongest
    assert [inference["target_uid"] for inference in strongest.value] == [target.uid]
    assert found.is_ok, found
    (inference,) = found.value
    assert inference == {
        "target_uid": target.uid,
        "target_title": target.title,
        "inferred_type": LINK,
        "via_uid": via.uid,
        "confidence": pytest.approx(0.81),
        "reasoning": f"Transitive relationship via {via.uid}",
    }


# ============================================================================
# The template, designation and connection rows
# ============================================================================


async def test_the_attached_templates_read_answers_uid_and_title_oldest_first(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    step = await _create(production_backends["ps_backend"], _step("templated"))
    templates = production_backends["task_template_backend"]
    newer = await _create(templates, TaskTemplate(uid=f"tt.{MARK}.newer", title=f"{MARK} newer"))
    older = await _create(templates, TaskTemplate(uid=f"tt.{MARK}.older", title=f"{MARK} older"))
    await _set(neo4j_driver, newer.uid, "created_at", "2026-12-02T09:00:00+00:00")
    await _set(neo4j_driver, older.uid, "created_at", "2026-12-01T09:00:00+00:00")
    for uid in (newer.uid, older.uid):
        await _cypher(
            neo4j_driver,
            f"MATCH (ps:Entity {{uid: $ps}}), (t:Entity {{uid: $uid}}) "
            f"CREATE (ps)-[:{RelationshipName.HAS_TASK_TEMPLATE.value}]->(t)",
            ps=step.uid,
            uid=uid,
        )

    found = await TaskTemplateService(
        attachment=production_backends["template_attachment_backend"]
    ).list_for_pathstep(step.uid)

    assert found.is_ok, found
    assert found.value == [
        {"uid": older.uid, "title": older.title},
        {"uid": newer.uid, "title": newer.title},
    ]


async def test_the_designation_reads_answer_one_row_with_datetime_stamps(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    user = await _user(neo4j_driver, f"{MARK}_designation")
    path = await _create(
        production_backends["lp_backend"], LearningPath(uid=f"lp.{MARK}.path", title=f"{MARK}")
    )
    backend = production_backends["lifepath_backend"]
    captured = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)
    designated = datetime(2026, 12, 2, 9, 45, tzinfo=UTC)
    saved = await backend.save_vision(user, "Teach well", ["teaching"], captured.isoformat())
    assert saved.is_ok, saved

    written = await backend.designate_life_path(user, path.uid, designated.isoformat())
    read = await backend.get_designation(user)
    nobody = await backend.get_designation(seed_user_uid(f"{MARK}_nobody"))

    expected = {
        "vision_statement": "Teach well",
        "vision_themes": ["teaching"],
        "vision_captured_at": captured,
        "life_path_uid": path.uid,
        "designated_at": designated,
        "alignment_score": None,
    }
    assert written.is_ok, written
    assert written.value == expected
    assert read.is_ok, read
    assert read.value == expected
    assert nobody.is_ok, nobody
    assert nobody.value is None


async def test_the_cross_domain_connections_name_no_property_map(
    production_backends, neo4j_driver, clean_neo4j
) -> None:
    step = await _create(production_backends["ps_backend"], _step("connected"))
    ku = await _create(production_backends["ku_backend"], _ku("connected"))
    await _link(neo4j_driver, step.uid, ku.uid, confidence=0.9)

    found = await production_backends["cross_domain_backend"].find_cross_domain_connections(
        step.uid, ["Ku"]
    )

    assert found.is_ok, found
    ((connection,),) = (row["connections"] for row in found.value)
    assert set(connection) == {"target_uid", "target_labels", "relationship_type"}
    assert connection["target_uid"] == ku.uid
    assert connection["relationship_type"] == LINK
