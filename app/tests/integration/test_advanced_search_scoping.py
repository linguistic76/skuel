"""
advanced_search Ownership Scoping — per-strategy cross-user negatives
======================================================================

Proves the SearchVisibility mechanism end to end against a real Neo4j
container (the #512 follow-up):

    SearchRouter.advanced_search(request with user_uid)
        → strategies 1-3 (graph traversal / tags / text)
        → backend raw methods with the visibility WHERE clause

Coverage:
- Activity (Task, OWNER_ONLY): every strategy hides other users' content,
  positive controls prove the owner still finds their own.
- No-user calls fail closed: user-owned domains contribute nothing.
- Exercise (PUBLIC — curriculum, owned by no user, ADR-091 S2): a published
  exercise is visible to every caller, signed in or not; a draft one to none
  (the publication gate), on the strategies and the faceted path alike.
- The faceted OWNER_ONLY path is cross-user scoped like the other strategies.
"""

from __future__ import annotations

import pytest

from core.models.enums import EntityStatus
from core.models.enums.entity_enums import EntityType
from core.models.relationship_names import RelationshipName
from core.models.search.filter_enums import SearchSortOrder
from core.models.search_request import SearchRequest
from core.models.task.task import Task
from core.orchestrator.search_router import SearchRouter
from core.services.exercises.exercise_service import ExerciseService
from core.utils.uid_grammar import slugify
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

OWNER = seed_user_uid("scope_owner")
STRANGER = seed_user_uid("scope_stranger")
TEACHER = seed_user_uid("scope_teacher")
GROUP_UID = "group.scope-test"


@pytest.fixture
def exercise_service(neo4j_driver) -> ExerciseService:
    backend = build_production_backends(neo4j_driver)["exercise_backend"]
    return ExerciseService(backend=backend)


@pytest.fixture
def search_router(tasks_service, exercise_service) -> SearchRouter:
    """SearchRouter wired with only tasks + exercises."""
    return SearchRouter(tasks=tasks_service, exercises=exercise_service)


async def _seed_users_and_group(neo4j_driver) -> None:
    async with neo4j_driver.session() as session:
        await session.run(
            """
            UNWIND $uids AS uid
            MERGE (u:User {uid: uid}) ON CREATE SET u.title = uid
            """,
            uids=[OWNER, STRANGER, TEACHER],
        )
        await session.run(
            """
            MERGE (g:Group {uid: $group_uid}) ON CREATE SET g.name = $group_uid
            WITH g
            MATCH (member:User {uid: $member})
            MERGE (member)-[:MEMBER_OF]->(g)
            """,
            group_uid=GROUP_UID,
            member=STRANGER,
        )


async def _seed_tasks(neo4j_driver, tasks_service) -> dict[str, str]:
    """One distinctive tagged task per user, plus a goal connected to the
    owner's task for the graph-traversal strategy."""
    created: dict[str, str] = {}
    specs = [
        ("owner_task", OWNER, "Aurora secret plan", ["aurora"]),
        ("stranger_task", STRANGER, "Aurora other note", ["aurora"]),
    ]
    for key, user, title, tags in specs:
        task = Task(
            uid=f"task.scope-{slugify(key)}",
            user_uid=user,
            title=title,
            description="advanced_search scoping fixture",
            status=EntityStatus.ACTIVE,
            tags=tags,
        )
        result = await tasks_service.create(task)
        assert result.is_ok, result.expect_error()
        created[key] = task.uid

    # Both tasks contribute to the same goal — the graph strategy must still
    # keep each owner's slice separate.
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MERGE (g:Entity:Goal {uid: $goal_uid}) ON CREATE SET g.created_at = datetime(), g.updated_at = datetime()
            ON CREATE SET g.entity_type = 'goal', g.title = 'Scope goal', g.user_uid = $owner
            WITH g
            MATCH (t:Task) WHERE t.uid IN $task_uids
            MERGE (t)-[:CONTRIBUTES_TO_GOAL]->(g)
            """,
            goal_uid="goal.scope-hub",
            owner=OWNER,
            task_uids=list(created.values()),
        )
    created["goal"] = "goal.scope-hub"
    return created


async def _seed_exercises(neo4j_driver) -> dict[str, str]:
    """A published and a draft exercise, as the content-vault sync writes them:
    ownerless curriculum, no ``:OWNS`` edge."""
    created = {"published": "exercise.scope-published", "draft": "exercise.scope-draft"}
    async with neo4j_driver.session() as session:
        await session.run(
            """
            UNWIND $rows AS row
            CREATE (:Entity:Exercise {
                uid: row.uid, entity_type: 'exercise', scope: 'curriculum',
                title: 'Nebula ' + row.key + ' drill', status: 'active',
                instructions: 'advanced_search scoping fixture',
                publication_state: row.state, created_at: datetime(),
                updated_at: datetime()
            })
            """,
            rows=[
                {"key": "published", "uid": created["published"], "state": "published"},
                {"key": "draft", "uid": created["draft"], "state": "draft"},
            ],
        )
    return created


def _uids(result, entity_type) -> set[str]:
    items = result.value.results_by_domain.get(entity_type, [])
    return {item.uid for item in items}


# ============================================================================
# Activity domain: per-strategy cross-user negatives
# ============================================================================


@pytest.mark.asyncio
async def test_text_strategy_is_owner_scoped(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_tasks(neo4j_driver, tasks_service)

    request = SearchRequest(query_text="Aurora", entity_types=[EntityType.TASK], user_uid=STRANGER)
    result = await search_router.advanced_search(request)
    assert result.is_ok, result.expect_error()
    uids = _uids(result, EntityType.TASK)
    assert created["stranger_task"] in uids  # positive control
    assert created["owner_task"] not in uids  # the #512 follow-up leak


@pytest.mark.asyncio
async def test_tags_strategy_is_owner_scoped(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_tasks(neo4j_driver, tasks_service)

    request = SearchRequest(
        query_text="Aurora",
        entity_types=[EntityType.TASK],
        tags_contain=["aurora"],
        user_uid=STRANGER,
    )
    result = await search_router.advanced_search(request)
    assert result.is_ok, result.expect_error()
    uids = _uids(result, EntityType.TASK)
    assert created["stranger_task"] in uids
    assert created["owner_task"] not in uids


@pytest.mark.asyncio
async def test_graph_traversal_strategy_is_owner_scoped(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_tasks(neo4j_driver, tasks_service)

    request = SearchRequest(
        query_text="Aurora",
        entity_types=[EntityType.TASK],
        connected_to_uid=created["goal"],
        connected_relationship=RelationshipName.CONTRIBUTES_TO_GOAL,
        connected_direction="incoming",
        user_uid=STRANGER,
    )
    result = await search_router.advanced_search(request)
    assert result.is_ok, result.expect_error()
    uids = _uids(result, EntityType.TASK)
    assert created["stranger_task"] in uids
    assert created["owner_task"] not in uids


@pytest.mark.asyncio
async def test_no_user_fails_closed_for_user_owned_domains(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    """Without a requesting user, user-owned domains contribute nothing."""
    await _seed_users_and_group(neo4j_driver)
    await _seed_tasks(neo4j_driver, tasks_service)

    request = SearchRequest(query_text="Aurora", entity_types=[EntityType.TASK])
    result = await search_router.advanced_search(request)
    assert result.is_ok, result.expect_error()
    assert result.value.total_count == 0


@pytest.mark.asyncio
async def test_faceted_strategy_is_owner_scoped(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    """The faceted path is owner-scoped like every other strategy.

    It is the last one to get here: OWNER_ONLY used to anchor on
    ``(User)-[:OWNS]->(entity)`` in ``faceted_search_raw`` rather than compose
    ``build_search_visibility_clause``, so it was the one strategy whose answer
    could differ from the rest on a graph where property and edge disagreed.
    """
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_tasks(neo4j_driver, tasks_service)

    # Ungated control: both rows exist and match the text, so a scoped
    # assertion below can actually fail.
    async with neo4j_driver.session() as session:
        result = await session.run(
            "MATCH (t:Task) WHERE toLower(t.title) CONTAINS 'aurora' RETURN t.uid AS uid"
        )
        assert {record["uid"] async for record in result} == {
            created["owner_task"],
            created["stranger_task"],
        }

    request = SearchRequest(query_text="Aurora", entity_types=[EntityType.TASK])
    faceted = await search_router.faceted_search(request, user_uid=STRANGER)
    assert faceted.is_ok, faceted.expect_error()
    uids = {r.uid for r in faceted.value.results}
    assert created["stranger_task"] in uids  # positive control
    assert created["owner_task"] not in uids


@pytest.mark.asyncio
async def test_faceted_no_user_fails_closed_for_user_owned_domains(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    """An anonymous faceted call naming one OWNER_ONLY domain yields nothing.

    A request that names one domain takes that domain's graph-aware search alone,
    and three floors hold it; a row comes back only when all three are gone:
    ``_graph_aware_domain_search`` runs a domain for an anonymous caller only when
    it is PUBLIC, and answers any other with no rows; the domain's
    ``graph_aware_faceted_search`` refuses an OWNER_ONLY domain with no user; and
    the faceted query's ``entity.user_uid = $user_uid`` predicate is null on a
    null parameter and matches no row.

    This holds the outcome over a real graph. Each floor alone is held by a
    test of its own layer, red when that floor alone is removed:

    - ``_graph_aware_domain_search``'s gate:
      ``tests/unit/test_library_faceted_search.py::TestAnonymousGates::test_anon_owner_only_single_domain_never_reaches_its_graph_aware_search``;
    - the service's refusal:
      ``::TestAnonymousGates::test_anon_faceted_search_of_an_owner_only_domain_is_refused_before_its_backend``
      in the same file;
    - the faceted predicate:
      ``tests/unit/test_search_visibility_scoping.py::TestFacetedPathComposesTheClause::test_faceted_null_user_fails_closed``.

    The public library door refuses a ``type`` outside its catalog before it
    reaches the router (``routes/test_library_search_words.py``); this holds the
    router for any caller that does reach it. A request naming several domains
    takes the sweep instead: the next test.
    """
    await _seed_users_and_group(neo4j_driver)
    await _seed_tasks(neo4j_driver, tasks_service)

    request = SearchRequest(query_text="Aurora", entity_types=[EntityType.TASK])
    result = await search_router.faceted_search(request, user_uid=None)
    assert result.is_ok, result.expect_error()
    assert result.value.results == []
    assert result.value.domain == "tasks"  # the one domain's answer, not a sweep's


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sort_order",
    [
        pytest.param(SearchSortOrder.RELEVANCE, id="scored-text-sweep"),
        pytest.param(SearchSortOrder.CREATED_DESC, id="faceted-sweep"),
    ],
)
async def test_faceted_sweep_no_user_fails_closed_for_user_owned_domains(
    clean_neo4j, neo4j_driver, tasks_service, search_router, sort_order
) -> None:
    """An anonymous call naming two domains, one OWNER_ONLY, yields none of its rows.

    A request naming several domains takes the cross-domain sweep. A relevance-
    sorted text query takes the scored text sweep, and two floors hold it:
    ``search()`` refuses an OWNER_ONLY domain with no user, and the text query's
    ``n.user_uid = $user_uid`` predicate is null on a null parameter. An explicit
    sort takes ``_faceted_sweep``, and three floors hold it: the sweep skips every
    domain that is not PUBLIC for a caller with no user; the domain's
    ``graph_aware_faceted_search`` refuses one; and the faceted query's predicate
    is null on a null parameter. Any one alone yields nothing; this holds the
    outcome over a real graph. Each floor alone is held by a test of its own
    layer, red when that floor alone is removed:

    - ``search()``'s refusal: ``test_owner_only_text_search_refuses_without_a_user``
      below, and ``tests/unit/models/test_search_router_registry.py::TestOwnerOnlySearchScopeGate``;
    - the text predicate:
      ``tests/unit/test_search_visibility_scoping.py::TestEveryBuilderFailsClosed``;
    - the sweep's gate:
      ``tests/unit/test_library_faceted_search.py::TestAnonymousGates::test_anon_owner_only_domain_skipped_in_sweep``;
    - the service's refusal:
      ``::TestAnonymousGates::test_anon_faceted_search_of_an_owner_only_domain_is_refused_before_its_backend``
      in the same file;
    - the faceted predicate:
      ``tests/unit/test_search_visibility_scoping.py::TestFacetedPathComposesTheClause::test_faceted_null_user_fails_closed``.

    A request naming one domain never reaches the sweep: the test above.
    """
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_tasks(neo4j_driver, tasks_service)

    request = SearchRequest(
        query_text="Aurora",
        entity_types=[EntityType.TASK, EntityType.EXERCISE],
        sort_order=sort_order,
    )
    result = await search_router.faceted_search(request, user_uid=None)
    assert result.is_ok, result.expect_error()
    assert result.value.domain is None  # the sweep's answer, not one domain's
    uids = {r.uid for r in result.value.results}
    assert created["owner_task"] not in uids
    assert created["stranger_task"] not in uids


@pytest.mark.asyncio
async def test_faceted_relationship_filter_still_composes_without_the_owner_match(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    """A relationship filter and the ownership predicate coexist in one query.

    The relationship fragments (``ready_to_learn`` and friends) each open with
    their own ``MATCH (user:User {uid: $user_uid})`` inside an ``EXISTS`` block.
    While the faceted path anchored on ``(user:User)-[:OWNS]->(entity)`` those
    were re-binding a variable the outer MATCH had already introduced; now they
    bind it fresh. Same node either way — but "the Cypher still parses and still
    scopes" is worth executing rather than reasoning about, since a stray
    unbound reference would either error or quietly widen the match.
    """
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_tasks(neo4j_driver, tasks_service)

    request = SearchRequest(
        query_text="Aurora",
        entity_types=[EntityType.TASK],
        ready_to_learn=True,
    )
    result = await search_router.faceted_search(request, user_uid=STRANGER)
    assert result.is_ok, result.expect_error()

    uids = {r.uid for r in result.value.results}
    # Neither task has REQUIRES_KNOWLEDGE edges, so ready_to_learn admits both —
    # which is what makes this a scoping assertion and not a filter assertion.
    assert created["stranger_task"] in uids
    assert created["owner_task"] not in uids


@pytest.mark.asyncio
async def test_owner_only_text_search_refuses_without_a_user(
    clean_neo4j, neo4j_driver, tasks_service, search_router
) -> None:
    """``search()`` is the chokepoint: it refuses rather than returning rows.

    Asserted at the chokepoint itself because every aggregate caller treats a
    failed domain result as "contributes nothing" — a test that only checked
    the aggregate would pass against a gate that returned an empty list for
    the wrong reason.
    """
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_tasks(neo4j_driver, tasks_service)

    unscoped = await search_router.search(EntityType.TASK, "Aurora", 50)
    assert unscoped.is_error, "an unscoped OWNER_ONLY text search must be refused"

    # Positive control: the same query WITH a user returns that user's row.
    scoped = await search_router.search(EntityType.TASK, "Aurora", 50, user_uid=OWNER)
    assert scoped.is_ok, scoped.expect_error()
    assert {entity.uid for entity in scoped.value} == {created["owner_task"]}


# ============================================================================
# Exercise (PUBLIC — every exercise is curriculum, ADR-091 S2)
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("caller", [STRANGER, None])
async def test_a_published_exercise_is_everyones_and_a_draft_nobodys(
    clean_neo4j, neo4j_driver, search_router, caller
) -> None:
    """Signed in or anonymous, the caller finds the published exercise (the
    control) and never the draft one."""
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_exercises(neo4j_driver)

    request = SearchRequest(
        query_text="Nebula", entity_types=[EntityType.EXERCISE], user_uid=caller
    )
    result = await search_router.advanced_search(request)
    assert result.is_ok, result.expect_error()
    assert _uids(result, EntityType.EXERCISE) == {created["published"]}


@pytest.mark.asyncio
async def test_faceted_exercise_path_lists_the_published_exercise_only(
    clean_neo4j, neo4j_driver, search_router
) -> None:
    """The /search single-domain faceted path applies the same gate."""
    await _seed_users_and_group(neo4j_driver)
    created = await _seed_exercises(neo4j_driver)

    request = SearchRequest(query_text="Nebula", entity_types=[EntityType.EXERCISE])
    result = await search_router.faceted_search(request, user_uid=STRANGER)
    assert result.is_ok, result.expect_error()
    uids = {r.uid for r in result.value.results}
    assert uids == {created["published"]}
