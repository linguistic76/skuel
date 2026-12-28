"""A choice that went against a principle: its door, its page, its count, and the one-link rule.

The fact is one edge, ``(Choice)-[:CONFLICTS_WITH_PRINCIPLE]->(Principle)``, between a
learner's choice and one of their own principles. The choice's page lists it under
"Went against", beside "Informed by" (``(Principle)-[:INFORMS_CHOICE]->(Choice)``), and
two doors change the lists:

    POST /api/choices/{uid}/principles          one of the caller's principles, and the
                                                list it goes in
    POST /api/choices/{uid}/principles/unlink   out of whichever list holds it

**One choice never holds both links to one principle.** The rule is held by the write:
every statement that merges either edge deletes the other in the same statement, under
both nodes' locks taken in uid order (``RelationshipName.replaces_reverse``). The
writers are the page's door, ``POST /api/choices/link-principle``,
``POST /api/principles/link``, a choice file's ``connections.informing_principles`` and
``connections.went_against``, a principle file's ``connections.informs_choice`` and an
Edge file of either type; each is walked here onto a pair that holds the other link first.
No other file key marks a choice, and a principle's file has none.

The rich build counts the learner's choices that went against one of their own
principles as ``decisions_against_principles``; the sidebar's Principles dot and the
life-path card's Principles figure read it beside the aligned count.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from structlog.testing import capture_logs

from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.persistence.neo4j.bulk_upsert_backend import (
    build_relationship_template,
    relationship_template_params,
)
from adapters.persistence.neo4j.endpoint_queries import (
    build_reverse_delete,
    build_uid_ordered_lock,
)
from adapters.persistence.neo4j.timed_driver import SENT_AGAIN
from core.models.enums import EntityStatus
from core.models.enums.entity_enums import EntityType
from core.models.relationship_names import RelationshipName
from core.models.templates.principle_template import PrincipleTemplate
from core.services.ingestion.config import generate_ingestion_relationship_config
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    create,
    edges_between,
    seed_published_learning_path,
    signed_in_client,
    sync_vault,
    touch_forward,
    under_heading,
    write_edge,
    write_edge_file,
    write_vault_file,
)
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
    from pathlib import Path

    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

# main: the pairs the doors are walked on. other: a second learner. tally: the learner
# whose counts are read. solo: a learner who records one mark and no informing link.
MARKS = {name: f"zzzagainst{name}" for name in ("main", "other", "tally", "solo")}
UIDS = {name: seed_user_uid(mark) for name, mark in MARKS.items()}
MARK = MARKS["main"]

INFORMS_CHOICE = RelationshipName.INFORMS_CHOICE.value
CONFLICTS = RelationshipName.CONFLICTS_WITH_PRINCIPLE.value
INFORMED, AGAINST = "informed_by", "went_against"

# What a pair holds, named as the page names it.
INFORMS_ONLY = [INFORMED]
AGAINST_ONLY = [AGAINST]


@dataclass(frozen=True)
class Env:
    clients: dict[str, httpx.AsyncClient]
    services: Any  # boundary: the composed Services container
    driver: AsyncDriver
    vault_root: Path

    @property
    def main(self) -> httpx.AsyncClient:
        return self.clients["main"]


@dataclass(frozen=True)
class Pair:
    principle: str
    choice: str
    principle_title: str
    choice_title: str


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Env]:
    async with (
        signed_in_client(skuel_app, UIDS["main"], MARKS["main"]) as main,
        signed_in_client(skuel_app, UIDS["other"], MARKS["other"]) as other,
        signed_in_client(skuel_app, UIDS["tally"], MARKS["tally"]) as tally,
        signed_in_client(skuel_app, UIDS["solo"], MARKS["solo"]) as solo,
    ):
        yield Env(
            clients={"main": main, "other": other, "tally": tally, "solo": solo},
            services=skuel_app.state.services,
            driver=skuel_app.state.services.neo4j_driver,
            vault_root=tmp_path_factory.mktemp("choice_against_vaults"),
        )


async def _own_pair(env: Env, name: str, user: str = "main") -> Pair:
    principle_title = f"{MARKS[user]} {name} principle"
    choice_title = f"{MARKS[user]} {name} choice"
    return Pair(
        principle=await create(env.clients[user], "principles", principle_title),
        choice=await create(env.clients[user], "choices", choice_title),
        principle_title=principle_title,
        choice_title=choice_title,
    )


async def _holds(env: Env, pair: Pair) -> list[str]:
    """The links the pair holds, as the page names them; any other edge by its own name."""
    names = {
        (INFORMS_CHOICE, pair.principle, pair.choice): INFORMED,
        (CONFLICTS, pair.choice, pair.principle): AGAINST,
    }
    return sorted(
        names.get(
            (edge.type, edge.source, edge.target), f"{edge.source}-{edge.type}->{edge.target}"
        )
        for edge in await edges_between(env.driver, pair.choice, pair.principle)
    )


async def _seed(env: Env, pair: Pair, holds: str) -> None:
    """Give the pair one link by an edge written straight to the graph."""
    if holds == INFORMED:
        await write_edge(env.driver, pair.principle, INFORMS_CHOICE, pair.choice)
    else:
        await write_edge(env.driver, pair.choice, CONFLICTS, pair.principle)
    assert await _holds(env, pair) == [holds]


async def _page_door(
    client: httpx.AsyncClient,
    choice: str,
    principle: str,
    relation: str,
    *,
    htmx: bool = False,
) -> httpx.Response:
    return await client.post(
        f"/api/choices/{choice}/principles",
        json={"principle_uid": principle, "relation": relation},
        headers={"HX-Request": "true"} if htmx else {},
    )


async def _unlink_door(
    client: httpx.AsyncClient, choice: str, principle: str, *, htmx: bool = False
) -> httpx.Response:
    return await client.post(
        f"/api/choices/{choice}/principles/unlink",
        json={"principle_uid": principle},
        headers={"HX-Request": "true"} if htmx else {},
    )


def _refusal(response: httpx.Response, uid: str) -> str:
    """A refusal as a client reads it, less the uid it was asked about and its time."""
    body = response.json()
    body.pop("timestamp", None)
    return json.dumps(body, sort_keys=True).replace(uid, "<uid>")


# --------------------------------------------------------------------------------------
# The door
# --------------------------------------------------------------------------------------


async def test_marking_writes_the_one_edge_from_the_choice_to_the_principle(env: Env) -> None:
    pair = await _own_pair(env, "mark")

    marked = await _page_door(env.main, pair.choice, pair.principle, AGAINST)

    assert marked.status_code == 200, marked.text[:300]
    assert marked.json()["uid"] == pair.choice
    edges = await edges_between(env.driver, pair.choice, pair.principle)
    assert [(e.type, e.source, e.target) for e in edges] == [
        (CONFLICTS, pair.choice, pair.principle)
    ]
    # again: the same one edge
    assert (await _page_door(env.main, pair.choice, pair.principle, AGAINST)).status_code == 200
    assert await _holds(env, pair) == AGAINST_ONLY


async def test_the_form_posts_and_the_page_comes_back_with_the_principle_in_its_list(
    env: Env,
) -> None:
    pair = await _own_pair(env, "form")

    answered = await env.main.post(
        f"/api/choices/{pair.choice}/principles",
        data={"principle_uid": pair.principle, "relation": AGAINST},
        headers={"HX-Request": "true"},
    )

    assert answered.status_code == 200, answered.text[:300]
    assert pair.principle_title in _list(answered.text, AGAINST)
    assert pair.principle_title not in _list(answered.text, INFORMED)
    assert "No principle informs this choice yet." in _list(answered.text, INFORMED)


async def test_marking_a_principle_that_informed_the_choice_moves_it_and_back(env: Env) -> None:
    pair = await _own_pair(env, "move")
    assert (await _page_door(env.main, pair.choice, pair.principle, INFORMED)).status_code == 200
    assert await _holds(env, pair) == INFORMS_ONLY

    moved = await _page_door(env.main, pair.choice, pair.principle, AGAINST, htmx=True)

    assert moved.status_code == 200, moved.text[:300]
    assert await _holds(env, pair) == AGAINST_ONLY
    assert pair.principle_title in _list(moved.text, AGAINST)
    assert pair.principle_title not in _list(moved.text, INFORMED)

    back = await _page_door(env.main, pair.choice, pair.principle, INFORMED, htmx=True)

    assert back.status_code == 200, back.text[:300]
    assert await _holds(env, pair) == INFORMS_ONLY
    assert pair.principle_title in _list(back.text, INFORMED)
    assert pair.principle_title not in _list(back.text, AGAINST)


async def test_a_mark_leaves_the_choices_other_principles_and_its_habit_alone(env: Env) -> None:
    pair = await _own_pair(env, "others")
    second = await create(env.main, "principles", f"{MARK} others second principle")
    habit = await create(env.main, "habits", f"{MARK} others habit")
    assert (await _page_door(env.main, pair.choice, second, INFORMED)).status_code == 200
    await write_edge(env.driver, habit, INFORMS_CHOICE, pair.choice)

    assert (await _page_door(env.main, pair.choice, pair.principle, AGAINST)).status_code == 200

    assert await _holds(env, pair) == AGAINST_ONLY
    assert await _holds(env, Pair(second, pair.choice, "", "")) == INFORMS_ONLY
    assert [e.type for e in await edges_between(env.driver, habit, pair.choice)] == [INFORMS_CHOICE]


@pytest.mark.parametrize("path", ["principles", "principles/unlink"])
async def test_the_doors_answer_not_found_for_a_choice_that_is_not_the_callers(
    env: Env, path: str
) -> None:
    mine = await _own_pair(env, f"mine {path[-6:]}")
    theirs = await _own_pair(env, f"theirs {path[-6:]}", "other")
    body = {"principle_uid": mine.principle, "relation": AGAINST}

    foreign = await env.main.post(f"/api/choices/{theirs.choice}/{path}", json=body)
    missing = await env.main.post(f"/api/choices/choice_0000000000000000/{path}", json=body)

    assert (foreign.status_code, missing.status_code) == (404, 404)
    assert _refusal(foreign, theirs.choice) == _refusal(missing, "choice_0000000000000000")
    assert await edges_between(env.driver, theirs.choice, mine.principle) == []


@pytest.mark.parametrize("relation", [INFORMED, AGAINST])
async def test_a_principle_that_is_not_the_callers_own_is_refused_alike_and_nothing_is_written(
    env: Env, relation: str
) -> None:
    pair = await _own_pair(env, f"refuse {relation}")
    theirs = await _own_pair(env, f"refused {relation}", "other")
    template = f"prit.{MARK}.template-{relation.replace('_', '-')}"
    backends = build_production_backends(env.driver)
    made = await backends["principle_template_backend"].create(
        PrincipleTemplate(uid=template, title="A template", status=EntityStatus.ACTIVE)
    )
    assert made.is_ok, made
    goal = await create(env.main, "goals", f"{MARK} refuse {relation} goal")
    refused = {
        "another learner's principle": theirs.principle,
        "a principle template": template,
        "the caller's own goal": goal,
        "a uid naming nothing": "principle_0000000000000000",
    }

    answers = {
        case: await _page_door(env.main, pair.choice, uid, relation)
        for case, uid in refused.items()
    }

    assert {case: answer.status_code for case, answer in answers.items()} == dict.fromkeys(
        refused, 404
    )
    bodies = {_refusal(answers[case], uid) for case, uid in refused.items()}
    assert len(bodies) == 1, bodies
    for uid in refused.values():
        assert await edges_between(env.driver, pair.choice, uid) == []


@pytest.mark.parametrize("relation", [INFORMED, AGAINST])
async def test_a_principle_nobody_owns_is_linked_by_neither_door(env: Env, relation: str) -> None:
    """A link door's service admits a published far end nobody owns (shared content). A
    principle is never shared, and one nobody owns is a node no read can read: the door
    asks whose it is before the service is called, as ``link-principle`` does, and
    answers what that read answers."""
    pair = await _own_pair(env, f"ownerless {relation}")
    ownerless = f"principle_00000000000000{'a1' if relation == INFORMED else 'a2'}"
    await env.driver.execute_query(
        "CREATE (p:Entity:Principle {uid: $uid, title: $title, entity_type: 'principle', "
        "status: 'active', created_at: datetime(), updated_at: datetime()})",
        uid=ownerless,
        title=f"{MARK} nobody owns this {relation}",
    )

    try:
        refused = await _page_door(env.main, pair.choice, ownerless, relation)
        by_the_older_door = await env.main.post(
            "/api/choices/link-principle",
            json={"choice_uid": pair.choice, "principle_uid": ownerless},
        )
        held = await edges_between(env.driver, pair.choice, ownerless)
    finally:
        # Gone before the test ends: the graph census refuses a node no read can read.
        await env.driver.execute_query(
            "MATCH (p:Principle {uid: $uid}) DETACH DELETE p", uid=ownerless
        )

    assert refused.status_code == by_the_older_door.status_code == 500, refused.text[:300]
    assert held == []


@pytest.mark.parametrize("relation", [INFORMED, AGAINST])
async def test_the_service_that_writes_the_edge_admits_the_principle_itself(
    env: Env, relation: str
) -> None:
    """Behind the door's own question, the service's write refuses a principle that is
    another learner's, and writes nothing."""
    pair = await _own_pair(env, f"service {relation}")
    theirs = await _own_pair(env, f"serviced {relation}", "other")
    choices = env.services.choices
    write = (
        choices.link_choice_to_principle
        if relation == INFORMED
        else choices.mark_choice_against_principle
    )

    refused = await write(pair.choice, theirs.principle)
    own = await write(pair.choice, pair.principle)

    assert refused.is_error, refused
    assert await edges_between(env.driver, pair.choice, theirs.principle) == []
    assert own.is_ok, own
    assert await _holds(env, pair) == [relation]


@pytest.mark.parametrize(
    "body",
    [
        {"principle_uid": "", "relation": AGAINST},
        {"relation": AGAINST},
        {"principle_uid": "x", "relation": "against"},
        {"principle_uid": "x", "relation": ""},
        {"principle_uid": "x"},
    ],
    ids=["blank uid", "no uid", "a word outside the two", "blank word", "no word"],
)
async def test_a_body_the_door_cannot_read_is_a_400(env: Env, body: dict[str, str]) -> None:
    pair = await _own_pair(env, "bad body")
    filled = {**body, "principle_uid": pair.principle} if body.get("principle_uid") else body

    as_json = await env.main.post(f"/api/choices/{pair.choice}/principles", json=filled)
    as_form = await env.main.post(f"/api/choices/{pair.choice}/principles", data=filled)

    assert (as_json.status_code, as_form.status_code) == (400, 400), (as_json.text, as_form.text)
    assert await _holds(env, pair) == []


async def test_the_unlink_door_needs_a_principle(env: Env) -> None:
    pair = await _own_pair(env, "unlink body")

    refused = await env.main.post(f"/api/choices/{pair.choice}/principles/unlink", json={})

    assert refused.status_code == 400, refused.text


@pytest.mark.parametrize("path", ["principles", "principles/unlink"])
async def test_the_doors_are_post_only_csrf_guarded_and_signed_in_only(
    env: Env, skuel_app: FastHTMLApp, path: str
) -> None:
    pair = await _own_pair(env, f"guard {path[-6:]}")
    url = f"/api/choices/{pair.choice}/{path}"
    body = {"principle_uid": pair.principle, "relation": AGAINST}

    assert (await env.main.get(url)).status_code == 405
    no_token = await env.main.post(url, json=body, headers={CSRF_HEADER_NAME: ""})
    assert no_token.status_code == 403, no_token.text[:200]
    token = mint_token()
    async with _signed_out_client(skuel_app, token) as signed_out:
        assert (await signed_out.post(url, json=body)).status_code == 401
    assert await _holds(env, pair) == []


def _signed_out_client(skuel_app: FastHTMLApp, token: str) -> httpx.AsyncClient:
    """A client with a CSRF token and no session."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=skuel_app),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


@pytest.mark.parametrize("held", [INFORMED, AGAINST])
async def test_unlinking_takes_the_principle_out_of_whichever_list_holds_it(
    env: Env, held: str
) -> None:
    pair = await _own_pair(env, f"unlink {held}")
    assert (await _page_door(env.main, pair.choice, pair.principle, held)).status_code == 200

    unlinked = await _unlink_door(env.main, pair.choice, pair.principle, htmx=True)

    assert unlinked.status_code == 200, unlinked.text[:300]
    assert await _holds(env, pair) == []
    assert pair.principle_title not in unlinked.text
    assert "No principle informs this choice yet." in unlinked.text
    assert "This choice goes against none of your principles." in unlinked.text


async def test_unlinking_a_pair_that_holds_no_link_changes_nothing(env: Env) -> None:
    pair = await _own_pair(env, "unlink nothing")
    kept = await create(env.main, "principles", f"{MARK} unlink nothing kept")
    habit = await create(env.main, "habits", f"{MARK} unlink nothing habit")
    assert (await _page_door(env.main, pair.choice, kept, AGAINST)).status_code == 200
    await write_edge(env.driver, habit, INFORMS_CHOICE, pair.choice)

    unlinked = await _unlink_door(env.main, pair.choice, pair.principle)
    # a habit that informs the choice is not a principle: the door leaves its link
    as_habit = await _unlink_door(env.main, pair.choice, habit)
    nothing = await _unlink_door(env.main, pair.choice, "principle_0000000000000000")

    assert (unlinked.status_code, as_habit.status_code, nothing.status_code) == (200, 200, 200)
    assert unlinked.json()["uid"] == pair.choice
    assert await _holds(env, Pair(kept, pair.choice, "", "")) == AGAINST_ONLY
    assert [e.type for e in await edges_between(env.driver, habit, pair.choice)] == [INFORMS_CHOICE]


# --------------------------------------------------------------------------------------
# One link per pair, at every writer
# --------------------------------------------------------------------------------------


def _vault_pair(name: str) -> Pair:
    return Pair(
        principle=f"principle.{MARK}.{name}",
        choice=f"choice.{MARK}.{name}",
        principle_title=f"{name}-principle",
        choice_title=f"{name}-choice",
    )


async def _vault_files(env: Env, name: str, **connections: dict[str, list[str]]) -> Pair:
    """The pair as two files in the vault ``name``, synced. ``connections`` is keyed by
    the file that carries it (``choice`` or ``principle``)."""
    pair = _vault_pair(name)
    vault = env.vault_root / name
    vault.mkdir(exist_ok=True)
    write_vault_file(
        vault,
        pair.principle_title,
        entity_type="principle",
        uid=pair.principle,
        owner=UIDS["main"],
        connections=connections.get("principle"),
    )
    write_vault_file(
        vault,
        pair.choice_title,
        entity_type="choice",
        uid=pair.choice,
        owner=UIDS["main"],
        connections=connections.get("choice"),
    )
    await sync_vault(env.driver, vault)
    return pair


# The key of a choice file's ``connections`` that writes each link.
CHOICE_FILE_KEYS = {INFORMED: "informing_principles", AGAINST: "went_against"}


async def _by_the_page_door(env: Env, name: str, writes: str) -> Pair:
    pair = await _own_pair(env, name)
    await _seed(env, pair, _other(writes))
    assert (await _page_door(env.main, pair.choice, pair.principle, writes)).status_code == 200
    return pair


async def _by_link_principle(env: Env, name: str, writes: str) -> Pair:
    pair = await _own_pair(env, name)
    await _seed(env, pair, _other(writes))
    linked = await env.main.post(
        "/api/choices/link-principle",
        json={"choice_uid": pair.choice, "principle_uid": pair.principle},
    )
    assert linked.status_code == 200, linked.text[:300]
    return pair


async def _by_the_principles_door(env: Env, name: str, writes: str) -> Pair:
    pair = await _own_pair(env, name)
    await _seed(env, pair, _other(writes))
    linked = await env.main.post(
        f"/api/principles/link?uid={pair.principle}",
        json={"link_type": "choice", "target_uid": pair.choice},
    )
    assert linked.status_code == 200, linked.text[:300]
    return pair


async def _by_a_choice_file(env: Env, name: str, writes: str) -> Pair:
    pair = await _vault_files(env, name)
    await _seed(env, pair, _other(writes))
    key = CHOICE_FILE_KEYS[writes]
    return await _vault_files(env, name, choice={key: [pair.principle]})


async def _by_a_principle_file(env: Env, name: str, writes: str) -> Pair:
    pair = await _vault_files(env, name)
    await _seed(env, pair, _other(writes))
    return await _vault_files(env, name, principle={"informs_choice": [pair.choice]})


async def _by_an_edge_file(env: Env, name: str, writes: str) -> Pair:
    pair = await _own_pair(env, name)
    await _seed(env, pair, _other(writes))
    vault = env.vault_root / name
    vault.mkdir()
    if writes == INFORMED:
        write_edge_file(
            vault, "edge", source=pair.principle, edge_type=INFORMS_CHOICE, target=pair.choice
        )
    else:
        write_edge_file(
            vault, "edge", source=pair.choice, edge_type=CONFLICTS, target=pair.principle
        )
    await sync_vault(env.driver, vault)
    return pair


def _as_an_edge(pair: Pair, writes: str) -> tuple[str, str, RelationshipName]:
    """The written link as the edge it is: its source, its target and its type."""
    if writes == INFORMED:
        return pair.principle, pair.choice, RelationshipName.INFORMS_CHOICE
    return pair.choice, pair.principle, RelationshipName.CONFLICTS_WITH_PRINCIPLE


async def _by_the_backends_single_write(env: Env, name: str, writes: str) -> Pair:
    """``create_relationship`` on a domain backend: the registry-checked write no door of
    these two links calls."""
    pair = await _own_pair(env, name)
    await _seed(env, pair, _other(writes))
    source, target, edge = _as_an_edge(pair, writes)
    backend = build_production_backends(env.driver)["choices_backend"]
    written = await backend.create_relationship(source, target, edge)
    assert written.is_ok, written
    return pair


async def _by_the_backends_batch_write(env: Env, name: str, writes: str) -> Pair:
    """``create_relationships_batch`` on a domain backend, likewise called by no door of
    these two links."""
    pair = await _own_pair(env, name)
    await _seed(env, pair, _other(writes))
    source, target, edge = _as_an_edge(pair, writes)
    backend = build_production_backends(env.driver)["choices_backend"]
    written = await backend.create_relationships_batch([(source, target, edge.value, None)])
    assert written.is_ok and written.value == 1, written
    return pair


async def _by_the_registry_keyed_write(env: Env, name: str, writes: str) -> Pair:
    """``create_relationship_with_properties`` on the choice's relationship service: the
    write that takes a registry key and edge properties, called by no door."""
    pair = await _own_pair(env, name)
    await _seed(env, pair, _other(writes))
    key = "informing_principles" if writes == INFORMED else "principles_gone_against"
    written = await env.services.choices.relationships.create_relationship_with_properties(
        key, pair.choice, pair.principle, {}
    )
    assert written.is_ok and written.value is True, written
    return pair


def _other(link: str) -> str:
    return AGAINST if link == INFORMED else INFORMED


@dataclass(frozen=True)
class Writer:
    label: str
    writes: str
    walk: Callable[[Env, str, str], Awaitable[Pair]]


WRITERS = [
    Writer("the choice page's door, informed by", INFORMED, _by_the_page_door),
    Writer("the choice page's door, went against", AGAINST, _by_the_page_door),
    Writer("POST /api/choices/link-principle", INFORMED, _by_link_principle),
    Writer("POST /api/principles/link", INFORMED, _by_the_principles_door),
    Writer("a choice file's informing_principles", INFORMED, _by_a_choice_file),
    Writer("a choice file's went_against", AGAINST, _by_a_choice_file),
    Writer("a principle file's informs_choice", INFORMED, _by_a_principle_file),
    Writer("an Edge file, INFORMS_CHOICE", INFORMED, _by_an_edge_file),
    Writer("an Edge file, CONFLICTS_WITH_PRINCIPLE", AGAINST, _by_an_edge_file),
    Writer("backend.create_relationship, INFORMS_CHOICE", INFORMED, _by_the_backends_single_write),
    Writer(
        "backend.create_relationship, CONFLICTS_WITH_PRINCIPLE",
        AGAINST,
        _by_the_backends_single_write,
    ),
    Writer(
        "backend.create_relationships_batch, INFORMS_CHOICE",
        INFORMED,
        _by_the_backends_batch_write,
    ),
    Writer(
        "backend.create_relationships_batch, CONFLICTS_WITH_PRINCIPLE",
        AGAINST,
        _by_the_backends_batch_write,
    ),
    Writer(
        "create_relationship_with_properties, informing_principles",
        INFORMED,
        _by_the_registry_keyed_write,
    ),
    Writer(
        "create_relationship_with_properties, principles_gone_against",
        AGAINST,
        _by_the_registry_keyed_write,
    ),
]


@pytest.mark.parametrize("writer", WRITERS, ids=[writer.label for writer in WRITERS])
async def test_a_writer_of_either_link_leaves_the_pair_the_one_it_wrote(
    env: Env, writer: Writer
) -> None:
    """The pair holds the other link first; after the write it holds the written one alone."""
    pair = await writer.walk(env, f"writer-{WRITERS.index(writer)}", writer.writes)

    assert await _holds(env, pair) == [writer.writes]


async def test_two_principles_in_tension_are_still_written_by_the_backend(env: Env) -> None:
    """The type has two kinds of source. The backend's registry check reads a principle's
    conflict as principle to principle: it writes that pair, and refuses the type from a
    principle to a choice."""
    pair = await _own_pair(env, "tension")
    other = await create(env.main, "principles", f"{MARK} tension other principle")
    backend = build_production_backends(env.driver)["principles_backend"]
    conflict = RelationshipName.CONFLICTS_WITH_PRINCIPLE

    written = await backend.create_relationship(pair.principle, other, conflict)
    reversed_ = await backend.create_relationship(pair.principle, pair.choice, conflict)

    assert written.is_ok, written
    assert reversed_.is_error
    assert reversed_.expect_error().code == "VALIDATION_FIELD_TARGET_LABEL"
    assert await _holds(env, pair) == []
    async with env.driver.session() as session:
        result = await session.run(
            "MATCH (:Entity {uid: $a})-[r:CONFLICTS_WITH_PRINCIPLE]->(:Entity {uid: $b}) "
            "RETURN count(r) AS n",
            a=pair.principle,
            b=other,
        )
        assert (await result.single())["n"] == 1


@pytest.mark.parametrize("key", ["conflicts_with_principle", "principles_gone_against"])
async def test_no_other_key_of_a_choice_file_marks_it(env: Env, key: str) -> None:
    """``went_against`` is the one key for the mark: the sync refuses a file that spells it
    another way, and the pair keeps what it held."""
    name = f"no-key-{key.replace('_', '-')}"
    pair = await _vault_files(env, name)
    await _seed(env, pair, INFORMED)
    vault = env.vault_root / name
    write_vault_file(
        vault,
        pair.choice_title,
        entity_type="choice",
        uid=pair.choice,
        owner=UIDS["main"],
        connections={key: [pair.principle]},
    )
    service = build_ingestion_service(
        driver=env.driver,
        ingestion_backend=build_production_backends(env.driver)["ingestion_backend"],
        event_bus=None,
        default_user_uid=INGESTION_TEST_OWNER,
    )

    synced = await service.ingest_directory(vault, ingestion_mode="smart")

    assert synced.is_ok, synced
    assert [error["field"] for error in synced.value.errors or []] == [f"connections.{key}"]
    assert await _holds(env, pair) == INFORMS_ONLY


async def _write_the_choice_file(env: Env, pair: Pair, **connections: list[str]) -> None:
    """The pair's choice file as it stands from now on, synced."""
    vault = env.vault_root / pair.choice.rsplit(".", 1)[1]
    write_vault_file(
        vault,
        pair.choice_title,
        entity_type="choice",
        uid=pair.choice,
        owner=UIDS["main"],
        connections=connections or None,
    )
    await sync_vault(env.driver, vault)


async def test_a_choice_file_writes_the_mark_and_its_line_keeps_it(env: Env) -> None:
    """The file's line is the edge the page's door writes: the page lists it, a sync that
    does not read the file and one that reads it again leave it, and a line taken out
    takes it away."""
    name = "file-mark"
    principle = _vault_pair(name).principle
    pair = await _vault_files(env, name, choice={"went_against": [principle]})
    vault = env.vault_root / name

    edges = await edges_between(env.driver, pair.choice, pair.principle)
    assert [(e.type, e.source, e.target) for e in edges] == [
        (CONFLICTS, pair.choice, pair.principle)
    ]
    page = await env.main.get(f"/choices/detail/content?uid={pair.choice}")
    assert pair.principle_title in _list(page.text, AGAINST)
    assert pair.principle_title not in _list(page.text, INFORMED)

    await sync_vault(env.driver, vault)  # unchanged, so not read
    assert await _holds(env, pair) == AGAINST_ONLY
    choice_file = vault / f"{pair.choice_title}.md"
    choice_file.write_text(choice_file.read_text().replace("Body.", "Body, edited."))
    touch_forward(choice_file)
    await sync_vault(env.driver, vault)
    assert await _holds(env, pair) == AGAINST_ONLY
    await sync_vault(env.driver, vault, force=True)
    assert await _holds(env, pair) == AGAINST_ONLY

    await _write_the_choice_file(env, pair)
    assert await _holds(env, pair) == []


async def test_a_principle_moved_between_the_two_keys_moves_its_link(env: Env) -> None:
    """The line taken out of one key and put under the other: the edge the file wrote
    goes and the other comes, both ways."""
    name = "file-moves"
    principle = _vault_pair(name).principle
    pair = await _vault_files(env, name, choice={"informing_principles": [principle]})
    assert await _holds(env, pair) == INFORMS_ONLY

    await _write_the_choice_file(env, pair, went_against=[principle])
    assert await _holds(env, pair) == AGAINST_ONLY

    await _write_the_choice_file(env, pair, informing_principles=[principle])
    assert await _holds(env, pair) == INFORMS_ONLY


async def test_one_choice_file_names_one_principle_under_each_key(env: Env) -> None:
    """Two principles, one under each key: each pair holds its own link, and swapping the
    two lines swaps the two links."""
    pair = await _vault_files(env, "file-each")
    other = await _vault_files(env, "file-each-other")

    async def held() -> tuple[list[str], list[str]]:
        second = replace(pair, principle=other.principle)
        return await _holds(env, pair), await _holds(env, second)

    await _write_the_choice_file(
        env, pair, informing_principles=[pair.principle], went_against=[other.principle]
    )
    assert await held() == (INFORMS_ONLY, AGAINST_ONLY)

    await _write_the_choice_file(
        env, pair, informing_principles=[other.principle], went_against=[pair.principle]
    )
    assert await held() == (AGAINST_ONLY, INFORMS_ONLY)


async def test_a_mark_a_file_writes_is_counted_as_the_pages_is(env: Env) -> None:
    async def against() -> int:
        built = await env.services.context.context_builder.build_rich(UIDS["main"])
        assert built.is_ok, built
        return built.value.decisions_against_principles

    pair = await _vault_files(env, "file-counted")
    before = await against()

    await _write_the_choice_file(env, pair, went_against=[pair.principle])

    assert await against() == before + 1


async def test_a_file_that_still_names_the_principle_leaves_the_mark_made_since(env: Env) -> None:
    """A mark made on the page removes the informing link a file wrote. The file's line
    is older than the mark, so it is not written over it however often the file is read
    again: unchanged, edited, forced, or renamed and rewritten in one sync (whose earlier
    lines are the row's it was renamed from). A line taken out and written again is newer
    than the mark, and counts."""
    name = "flip"
    principle = _vault_pair(name).principle
    pair = await _vault_files(env, name, choice={"informing_principles": [principle]})
    assert await _holds(env, pair) == INFORMS_ONLY

    assert (await _page_door(env.main, pair.choice, pair.principle, AGAINST)).status_code == 200
    assert await _holds(env, pair) == AGAINST_ONLY

    vault = env.vault_root / name
    await sync_vault(env.driver, vault)  # the file is unchanged, so it is not read
    assert await _holds(env, pair) == AGAINST_ONLY

    choice_file = vault / f"{pair.choice_title}.md"
    choice_file.write_text(choice_file.read_text().replace("Body.", "Body, edited."))
    touch_forward(choice_file)
    await sync_vault(env.driver, vault)
    assert await _holds(env, pair) == AGAINST_ONLY
    await sync_vault(env.driver, vault, force=True)
    assert await _holds(env, pair) == AGAINST_ONLY

    renamed = choice_file.rename(vault / "renamed.md")
    renamed.write_text(renamed.read_text().replace("Body, edited.", "Nothing it said before."))
    touch_forward(renamed)
    await sync_vault(env.driver, vault)
    assert await _holds(env, pair) == AGAINST_ONLY
    renamed.rename(choice_file)

    # a file that drops its line leaves the mark; the line written again takes it back
    await _write_the_choice_file(env, pair)
    assert await _holds(env, pair) == AGAINST_ONLY
    await _write_the_choice_file(env, pair, informing_principles=[principle])
    assert await _holds(env, pair) == INFORMS_ONLY


# --------------------------------------------------------------------------------------
# Two writers at once
# --------------------------------------------------------------------------------------

# Each round the two writes meet on one pair from its two ends. Both take the pair's two
# locks in uid order before they read, so one waits for the other and deletes what it
# wrote: the pair ends with one link, whichever came second, and no statement is ended
# by a deadlock. Rounds repeat because a race is likely, not certain, in any one round.
RACE_ROUNDS = 25


@contextmanager
def _statements_a_deadlock_ended() -> Iterator[list[str]]:
    """What the drivers sent again while the block ran: an auto-commit statement the
    app's driver resent (``SENT_AGAIN``), and a managed transaction the Neo4j driver
    retried."""
    seen: list[str] = []

    class Retries(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if "will be retried" in record.getMessage():
                seen.append(record.getMessage())

    handler = Retries(level=logging.WARNING)
    neo4j_log = logging.getLogger("neo4j")
    neo4j_log.addHandler(handler)
    try:
        with capture_logs() as logs:
            yield seen
        seen.extend(str(line.get("statement")) for line in logs if line.get("event") == SENT_AGAIN)
    finally:
        neo4j_log.removeHandler(handler)


async def test_the_principles_door_and_the_choices_door_at_once_leave_one_link(env: Env) -> None:
    pair = await _own_pair(env, "race")
    ended: dict[str, int] = {INFORMED: 0, AGAINST: 0}

    with _statements_a_deadlock_ended() as resent:
        for round_number in range(RACE_ROUNDS):
            informed, against = await asyncio.gather(
                env.main.post(
                    f"/api/principles/link?uid={pair.principle}",
                    json={"link_type": "choice", "target_uid": pair.choice},
                ),
                _page_door(env.main, pair.choice, pair.principle, AGAINST),
            )
            assert (informed.status_code, against.status_code) == (200, 200), (
                round_number,
                informed.text[:300],
                against.text[:300],
            )
            held = await _holds(env, pair)
            assert held in (INFORMS_ONLY, AGAINST_ONLY), (round_number, held)
            ended[held[0]] += 1

    assert resent == [], (ended, resent)


async def _write_as_a_vault_file(
    env: Env,
    entity_type: EntityType,
    uid: str,
    targets: list[str],
    *,
    already_named: bool = False,
    unlocked: bool = False,
) -> None:
    """Run the statement a ``entity_type`` file's links are written by, for one file
    that names ``targets`` in its informing field, in an explicit transaction: the
    vault's own kind, which no driver sends again, so a deadlock is this call's error.
    ``already_named`` is a file that held the same line at its last sync; ``unlocked``
    takes the statement's lock out, as a control."""
    config = generate_ingestion_relationship_config(entity_type)
    assert config is not None
    field = {
        EntityType.CHOICE: "connections.informing_principles",
        EntityType.PRINCIPLE: "connections.informs_choice",
    }[entity_type]
    assert RelationshipName(config[field]["rel_type"]) is RelationshipName.INFORMS_CHOICE
    label = {EntityType.CHOICE: "Choice", EntityType.PRINCIPLE: "Principle"}[entity_type]
    statement = build_relationship_template(label, "Entity", config).template
    if unlocked:
        statement = statement[statement.index("UNWIND $items AS item") :]
    item = {"uid": uid, field: targets, "already_named": {field: targets} if already_named else {}}
    async with env.driver.session() as session:
        tx = await session.begin_transaction()
        try:
            result = await tx.run(
                statement, {"items": [item], **relationship_template_params(config)}
            )
            await result.consume()
            await tx.commit()
        except BaseException:
            await tx.rollback()
            raise


VAULT_FILES = pytest.mark.parametrize(
    "file", [EntityType.CHOICE, EntityType.PRINCIPLE], ids=["choice", "principle"]
)


def _ends(pair: Pair, file: EntityType) -> tuple[str, str]:
    """The uid of the file's own entity, and of the one its informing line names."""
    if file is EntityType.CHOICE:
        return pair.choice, pair.principle
    return pair.principle, pair.choice


@VAULT_FILES
async def test_a_vault_files_statement_and_the_choices_door_at_once_leave_one_link(
    env: Env, file: EntityType
) -> None:
    """The statement only: a whole sync also upserts the file's node, in a statement of
    its own that this rule does not order."""
    pair = await _own_pair(env, f"vault race {file.value}")
    uid, target = _ends(pair, file)

    with _statements_a_deadlock_ended() as resent:
        for round_number in range(RACE_ROUNDS):
            _, against = await asyncio.gather(
                _write_as_a_vault_file(env, file, uid, [target]),
                _page_door(env.main, pair.choice, pair.principle, AGAINST),
            )
            assert against.status_code == 200, (round_number, against.text[:300])
            held = await _holds(env, pair)
            assert held in (INFORMS_ONLY, AGAINST_ONLY), (round_number, held)

    assert resent == [], resent


@VAULT_FILES
async def test_a_file_read_again_as_the_mark_is_made_never_undoes_it(
    env: Env, file: EntityType
) -> None:
    """The file held its informing line at its last sync. Its statement starts a little
    later each round, from before the page's request to after it: whichever of the two
    writes lands first, the mark is what is left."""
    pair = await _own_pair(env, f"old line race {file.value}")
    uid, target = _ends(pair, file)

    async def read_again(after: float) -> None:
        await asyncio.sleep(after)
        await _write_as_a_vault_file(env, file, uid, [target], already_named=True)

    with _statements_a_deadlock_ended() as resent:
        for round_number in range(RACE_ROUNDS):
            informed = await _page_door(env.main, pair.choice, pair.principle, INFORMED)
            assert informed.status_code == 200, (round_number, informed.text[:300])
            _, against = await asyncio.gather(
                read_again(round_number * 0.002),
                _page_door(env.main, pair.choice, pair.principle, AGAINST),
            )
            assert against.status_code == 200, (round_number, against.text[:300])
            assert await _holds(env, pair) == AGAINST_ONLY, round_number

    assert resent == [], resent


async def _once_a_transaction_waits(env: Env) -> None:
    """Return when the server reports a transaction waiting for a lock."""
    async with env.driver.session() as session:
        for _ in range(500):
            result = await session.run(
                "SHOW TRANSACTIONS YIELD status WHERE status STARTS WITH 'Blocked' "
                "RETURN count(*) AS n"
            )
            if (await result.single(strict=True))["n"]:
                return
            await asyncio.sleep(0.01)
    raise AssertionError("no transaction waited for a lock")


@VAULT_FILES
@pytest.mark.parametrize("unlocked", [False, True], ids=["as-written", "control-without-the-lock"])
async def test_the_older_line_waits_for_a_mark_being_made(
    env: Env, file: EntityType, unlocked: bool
) -> None:
    """The pair's link was removed on the page, and the choice is being marked as its file
    is read: the mark's transaction is held open while the file's statement starts. The
    file waits for the pair's locks, then reads the mark and leaves it. The control, the
    same statement without its lock, reads the pair before the mark lands and undoes it."""
    pair = await _own_pair(env, f"held open {file.value} {unlocked}")
    uid, target = _ends(pair, file)

    async with env.driver.session() as session:
        mark = await session.begin_transaction()
        await mark.run(
            f"{build_uid_ordered_lock('$uids')} "
            f"MATCH (c {{uid: $choice}}), (p {{uid: $principle}}) "
            f"MERGE (c)-[:{CONFLICTS}]->(p) "
            f"{build_reverse_delete(RelationshipName.CONFLICTS_WITH_PRINCIPLE, 'c', 'p')}",
            uids=[pair.choice, pair.principle],
            choice=pair.choice,
            principle=pair.principle,
        )
        reading = asyncio.create_task(
            _write_as_a_vault_file(env, file, uid, [target], already_named=True, unlocked=unlocked)
        )
        await _once_a_transaction_waits(env)
        await mark.commit()
    await reading

    assert (await _holds(env, pair) == AGAINST_ONLY) is not unlocked


# --------------------------------------------------------------------------------------
# The pages
# --------------------------------------------------------------------------------------


def _list(html: str, relation: str) -> str:
    """One of the choice page's two principle lists."""
    start = html.index(f'data-choice-principles="{relation}"')
    end = html.find("data-choice-principles=", start + 1)
    return html[start : end if end != -1 else html.index("data-choice-add-principle")]


async def test_the_choice_page_lists_each_principle_once_with_its_controls(env: Env) -> None:
    pair = await _own_pair(env, "page")
    informing = await create(env.main, "principles", f"{MARK} page informing")
    assert (await _page_door(env.main, pair.choice, pair.principle, AGAINST)).status_code == 200
    assert (await _page_door(env.main, pair.choice, informing, INFORMED)).status_code == 200

    page = await env.main.get(f"/choices/detail/content?uid={pair.choice}")

    assert page.status_code == 200, page.text[:300]
    assert pair.principle_title in _list(page.text, AGAINST)
    assert f"{MARK} page informing" in _list(page.text, INFORMED)
    assert f'aria-label="Remove principle {pair.principle_title} from Went against"' in page.text
    assert f'aria-label="Remove principle {MARK} page informing from Informed by"' in page.text
    assert f'hx-post="/api/choices/{pair.choice}/principles"' in page.text
    # the section lists them; the read-only Connections block does not list them again
    for heading in ("Principles that inform this choice", "Principles this choice went against"):
        assert page.text.count(heading) == 1  # the list's accessible name, and nowhere else
    assert page.text.count(f">{pair.principle_title}<") == 1


async def test_a_choice_with_no_principle_shows_both_empty_lists_and_the_form(env: Env) -> None:
    choice = await create(env.main, "choices", f"{MARK} empty choice")

    page = await env.main.get(f"/choices/detail/content?uid={choice}")

    assert "No principle informs this choice yet." in _list(page.text, INFORMED)
    assert "This choice goes against none of your principles." in _list(page.text, AGAINST)
    assert "data-choice-add-principle" in page.text


async def test_another_learners_principle_is_listed_nowhere_and_its_link_can_be_removed(
    env: Env,
) -> None:
    """The page shows a far end that is the choice owner's own. No door links a choice to
    another learner's principle; an edge written past the doors is shown in neither list
    and not in the Connections block, and the unlink door still removes it."""
    choice = await create(env.main, "choices", f"{MARK} foreign choice")
    theirs = await create(env.clients["other"], "principles", f"{MARKS['other']} informing")
    theirs_too = await create(env.clients["other"], "principles", f"{MARKS['other']} against")
    await write_edge(env.driver, theirs, INFORMS_CHOICE, choice)
    await write_edge(env.driver, choice, CONFLICTS, theirs_too)

    page = await env.main.get(f"/choices/detail/content?uid={choice}")

    assert MARKS["other"] not in page.text
    assert "No principle informs this choice yet." in _list(page.text, INFORMED)
    assert "This choice goes against none of your principles." in _list(page.text, AGAINST)

    for uid in (theirs, theirs_too):
        assert (await _unlink_door(env.main, choice, uid)).status_code == 200
        assert await edges_between(env.driver, choice, uid) == []


async def test_each_list_on_the_principles_page_holds_only_its_own(env: Env) -> None:
    """One principle with a choice against it, a choice it informs and a principle in
    tension with it: three views of two edge types, kept apart by the far end's kind."""
    principle = await create(env.main, "principles", f"{MARK} three principle")
    went_against = await create(env.main, "choices", f"{MARK} three went against")
    informed = await create(env.main, "choices", f"{MARK} three informed")
    tension = await create(env.main, "principles", f"{MARK} three in tension")
    assert (await _page_door(env.main, went_against, principle, AGAINST)).status_code == 200
    assert (await _page_door(env.main, informed, principle, INFORMED)).status_code == 200
    await write_edge(env.driver, tension, CONFLICTS, principle)

    page = await env.main.get(f"/principles/detail/content?uid={principle}")

    assert page.status_code == 200, page.text[:300]
    against_list = under_heading(page.text, "Choices that went against this principle")
    informs_list = under_heading(page.text, "Choices this principle informs")
    assert f"{MARK} three went against" in against_list
    assert f"{MARK} three informed" not in against_list
    assert f"{MARK} three informed" in informs_list
    assert f"{MARK} three went against" not in informs_list
    # a principle in tension has no list on the page, and is in neither choice list
    assert f"{MARK} three in tension" not in page.text
    # the page shows the lists and no control for them
    assert "data-choice-principle-remove" not in page.text
    assert "data-choice-add-principle" not in page.text

    async def related(key: str) -> list[str]:
        read = await env.services.principles.relationships.get_related_uids(key, principle)
        assert read.is_ok, read
        return list(read.value)

    assert await related("choices_gone_against") == [went_against]
    assert await related("informed_choices") == [informed]
    assert await related("conflicting_principles") == [tension]
    read = await env.services.choices.relationships.get_related_uids(
        "principles_gone_against", went_against
    )
    assert read.is_ok and list(read.value) == [principle], read


# --------------------------------------------------------------------------------------
# The count and its readers
# --------------------------------------------------------------------------------------


def _badge(html: str, slug: str) -> tuple[str, str]:
    row = html.split(f'id="sidebar-badge-{slug}"', 1)[1].split('id="sidebar-badge-', 1)[0]
    count = re.search(r">\s*(\d+(?:/\d+)?)\s*<", row)
    dot = re.search(r"bg-(success|warning|error)", row)
    assert count is not None and dot is not None, row
    return count.group(1), dot.group(1)


async def _principles_dot(env: Env, user: str) -> str:
    await env.services.user.activity.invalidate_context(UIDS[user], immediate=True)
    badges = await env.clients[user].get("/api/sidebar/badges")
    assert badges.status_code == 200, badges.text[:300]
    return _badge(badges.text, "principles")[1]


async def _principles_figure(env: Env, user: str) -> str:
    await env.services.user.activity.invalidate_context(UIDS[user], immediate=True)
    card = await env.clients[user].get("/insights/hub/alignment")
    assert card.status_code == 200, card.text[:300]
    figure = re.search(r"Principles\s*(?:<[^>]+>\s*)*(\d+%)", card.text)
    assert figure is not None, card.text[:1500]
    return figure.group(1)


async def _life_path(env: Env, user: str) -> None:
    uid = f"lp.{MARKS[user]}.live-well"
    await seed_published_learning_path(env.driver, uid, "Live well")
    designated = await env.services.lifepath.core.designate_life_path(UIDS[user], uid)
    assert designated.is_ok, designated


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def tally(env: Env) -> dict[str, str]:
    """One learner's choices in each state the count reads, marked at the page's door.

    plain                    no principle
    informed                 p1 informs it
    against                  went against p1
    against_decided          went against p1, and decided
    against_two              went against p1 and p2
    informed_and_against     p1 informs it, and it went against p2
    against_archived         went against a principle archived since
    against_anothers         an edge no door writes: to another learner's principle
    """
    client = env.clients["tally"]
    uids = {
        name: await create(client, "principles", f"{MARKS['tally']} {name}")
        for name in ("p1", "p2", "p_archived")
    }
    for name in (
        "plain",
        "informed",
        "against",
        "against_decided",
        "against_two",
        "informed_and_against",
        "against_archived",
        "against_anothers",
    ):
        uids[name] = await create(client, "choices", f"{MARKS['tally']} {name}")
    links = [
        ("informed", "p1", INFORMED),
        ("against", "p1", AGAINST),
        ("against_decided", "p1", AGAINST),
        ("against_two", "p1", AGAINST),
        ("against_two", "p2", AGAINST),
        ("informed_and_against", "p1", INFORMED),
        ("informed_and_against", "p2", AGAINST),
        ("against_archived", "p_archived", AGAINST),
    ]
    for choice, principle, relation in links:
        answered = await _page_door(client, uids[choice], uids[principle], relation)
        assert answered.status_code == 200, (choice, principle, answered.text[:300])
    options = [
        await client.post(f"/api/choices/{uids['against_decided']}/options", json={"title": title})
        for title in ("one way", "the other")
    ]
    assert [option.status_code for option in options] == [200, 200]
    decided = await client.post(
        f"/api/choices/{uids['against_decided']}/decide",
        json={"selected_option_uid": options[-1].json()["options"][0]["uid"]},
    )
    assert decided.status_code == 200, decided.text[:300]
    archived = await client.post(
        f"/api/principles/{uids['p_archived']}/status", data={"status": "archived"}
    )
    assert archived.status_code == 200, archived.text[:300]
    anothers = await create(env.clients["other"], "principles", f"{MARKS['other']} tally principle")
    await write_edge(env.driver, uids["against_anothers"], CONFLICTS, anothers)
    await _life_path(env, "tally")
    return uids


AGAINST_AN_OWN_PRINCIPLE = {
    "against",
    "against_decided",
    "against_two",
    "informed_and_against",
    "against_archived",
}
INFORMED_BY_AN_OWN_PRINCIPLE = {"informed", "informed_and_against"}
CHOICES_OWNED = 8


async def test_the_rich_build_counts_the_choices_that_went_against_an_own_principle(
    env: Env, tally: dict[str, str]
) -> None:
    built = await env.services.context.context_builder.build_rich(UIDS["tally"])
    assert built.is_ok, built
    context = built.value

    # decided or not, whatever the principle's status; one choice against two principles
    # counts once; an edge to another learner's principle is not counted
    assert context.decisions_against_principles == len(AGAINST_AN_OWN_PRINCIPLE) == 5
    # the choice both informed and against is in both counts
    assert context.decisions_aligned_with_principles == len(INFORMED_BY_AN_OWN_PRINCIPLE) == 2
    assert context.principle_integration_score == pytest.approx(2 / CHOICES_OWNED)

    standard = await env.services.context.context_builder.build(UIDS["tally"])
    assert standard.is_ok, standard
    assert standard.value.decisions_against_principles == 0


async def test_the_choice_signals_conflict_count_reads_a_wider_set(
    env: Env, tally: dict[str, str]
) -> None:
    """The conflict count is of the last thirty days' choices that went against any
    principle, another learner's included: one more than the context's count here."""
    signals = await env.services.choices.intelligence.get_zpd_behavioral_signals(UIDS["tally"])

    assert signals.is_ok, signals
    assert signals.value["active_conflict_count"] == len(AGAINST_AN_OWN_PRINCIPLE) + 1


async def test_the_sidebar_dot_and_the_life_path_card_read_both_counts(
    env: Env, tally: dict[str, str]
) -> None:
    # five against and two aligned: more against than aligned is the red dot
    assert await _principles_dot(env, "tally") == "error"

    rich = await env.services.context.context_builder.build_rich(UIDS["tally"])
    hub = env.services.context_intelligence.create(rich.value)
    alignment = await hub.calculate_life_path_alignment()
    assert alignment.is_ok, alignment
    # 0.40 of aligned over aligned and against, the 0.15 a learner with no per-domain
    # figure gets, and 0.30 of the integration score
    expected = 0.40 * 2 / (2 + 5) + 0.15 + 0.30 * 2 / CHOICES_OWNED
    assert alignment.value.principle_score == pytest.approx(expected)
    assert await _principles_figure(env, "tally") == f"{round(expected * 100)}%" == "34%"


async def test_a_mark_moves_both_counts_when_it_removes_the_informing_link(env: Env) -> None:
    client = env.clients["solo"]
    await _life_path(env, "solo")
    principle = await create(client, "principles", f"{MARKS['solo']} principle")
    choice = await create(client, "choices", f"{MARKS['solo']} choice")

    async def counts() -> tuple[int, int]:
        built = await env.services.context.context_builder.build_rich(UIDS["solo"])
        assert built.is_ok, built
        return (
            built.value.decisions_aligned_with_principles,
            built.value.decisions_against_principles,
        )

    # a learner with one principle and one choice, and no link between them
    assert await counts() == (0, 0)
    assert (await _principles_dot(env, "solo"), await _principles_figure(env, "solo")) == (
        "success",
        "35%",
    )

    # the first mark, with no informing link anywhere: the dot turns red, the figure falls
    assert (await _page_door(client, choice, principle, AGAINST)).status_code == 200
    assert await counts() == (0, 1)
    assert (await _principles_dot(env, "solo"), await _principles_figure(env, "solo")) == (
        "error",
        "15%",
    )

    # moved to "Informed by": the against count gives the choice back to the aligned one
    assert (await _page_door(client, choice, principle, INFORMED)).status_code == 200
    assert await counts() == (1, 0)
    assert await _principles_dot(env, "solo") == "success"

    # and marked again: the informing link it removes leaves the aligned count
    assert (await _page_door(client, choice, principle, AGAINST)).status_code == 200
    assert await counts() == (0, 1)
