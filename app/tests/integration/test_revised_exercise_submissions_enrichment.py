"""
A revision's search enrichment collects the turn-ins that answer it.

``RevisedExerciseService`` enriches faceted-search hits with their incoming
turn-ins. A turn-in against a revision reaches it by
``FULFILLS_REVISED_EXERCISE`` (its ``FULFILLS_EXERCISE`` anchors on the root
exercise), and one filed after the original was deleted reaches it by
``FULFILLS_EXERCISE`` alone; the enrichment pattern is a union of the two, so
both kinds land in the hit's ``submissions`` neighbours.
"""

import pytest
from neo4j import AsyncDriver

from core.models.search_request import SearchRequest
from core.services.revised_exercises.revised_exercise_service import RevisedExerciseService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

_TEACHER_UID = seed_user_uid("test")
_STUDENT_UID = seed_user_uid("other")
_REVISION_UID = "rex.lineage.revision"
_ROOT_UID = "ex.lineage.root"
_ANSWER_UID = "ue.lineage.answer"
_ORPHAN_ANSWER_UID = "ue.lineage.orphan-answer"


@pytest.fixture
async def answered_revision(neo4j_driver: AsyncDriver, clean_neo4j) -> None:
    """A teacher-owned revision answered once by each edge kind.

    The owner is MERGEd, not matched: sibling files wipe ``:User`` nodes, and
    a matched-but-absent owner would seed nothing and read as an empty search.
    """
    async with neo4j_driver.session() as session:
        result = await session.run(
            """
            MERGE (teacher:User {uid: $teacher_uid})
            CREATE (root:Entity:Exercise {uid: $root_uid, entity_type: 'exercise', title: 'Root', created_at: datetime(), updated_at: datetime()})
            CREATE (re:Entity:RevisedExercise {uid: $revision_uid, entity_type: 'revised_exercise',
                                               title: 'Lineage revision', user_uid: $teacher_uid,
                                               student_uid: $student_uid, created_at: '2026-09-25', updated_at: datetime()})
            CREATE (teacher)-[:OWNS]->(re)
            CREATE (re)-[:REVISES_EXERCISE]->(root)
            CREATE (answer:Entity:UserEntry {uid: $answer_uid, entity_type: 'user_entry',
                                             title: 'Answer', user_uid: $student_uid, created_at: datetime(), updated_at: datetime()})
            CREATE (answer)-[:FULFILLS_EXERCISE {revision: 2}]->(root)
            CREATE (answer)-[:FULFILLS_REVISED_EXERCISE {revision: 2}]->(re)
            CREATE (orphan:Entity:UserEntry {uid: $orphan_answer_uid, entity_type: 'user_entry',
                                             title: 'Orphan answer', user_uid: $student_uid, created_at: datetime(), updated_at: datetime()})
            CREATE (orphan)-[:FULFILLS_EXERCISE {revision: 3}]->(re)
            RETURN count(re) AS seeded
            """,
            teacher_uid=_TEACHER_UID,
            student_uid=_STUDENT_UID,
            root_uid=_ROOT_UID,
            revision_uid=_REVISION_UID,
            answer_uid=_ANSWER_UID,
            orphan_answer_uid=_ORPHAN_ANSWER_UID,
        )
        seeded = await result.single()
        assert seeded is not None and seeded["seeded"] == 1, "the revision fixture did not land"


@pytest.fixture
def revised_service(neo4j_driver: AsyncDriver) -> RevisedExerciseService:
    backend = build_production_backends(neo4j_driver)["revised_exercise_backend"]
    return RevisedExerciseService(backend=backend)


@pytest.mark.asyncio
async def test_faceted_search_collects_turn_ins_by_either_edge(
    revised_service: RevisedExerciseService, answered_revision: None
) -> None:
    request = SearchRequest(query_text="Lineage")

    result = await revised_service.graph_aware_faceted_search(request, _TEACHER_UID)

    assert result.is_ok, result.error
    hits = {hit.uid: hit for hit in result.value}
    assert set(hits) == {_REVISION_UID}
    submissions = hits[_REVISION_UID].graph_context["submissions"]
    # One turn-in by each edge: the answer by FULFILLS_REVISED_EXERCISE, the orphan by
    # FULFILLS_EXERCISE — each named by its title, the one thing a neighbour holds.
    assert sorted(item.title or "" for item in submissions) == ["Answer", "Orphan answer"]
