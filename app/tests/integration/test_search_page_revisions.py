"""`/search` finds the revised exercises a reader may read, by Type, to do and turned in
=====================================================================================

The page searches a revised exercise only when its Type names it (`SEARCH_PAGE_NAMED_ONLY`);
with nothing typed the Type lists every revision the reader may read — the ones a teacher
sent, the ones addressed to a student (`OWNER_OR_ADDRESSEE`) — newest first. Each card is
headed by the exercise the revision revises, says "from <teacher>" to its student and
"to <student>" to its teacher, and carries a badge saying whether its ADDRESSEE has turned in
against it, read in the search's own statement. The Progress control narrows to one state in
the same statement. The plain search (no Type) is unchanged.

The world is written through the app's own doors: one PathStep whose two exercises name
teachers T (EX1, "Field notes on the kestrel") and T2 (EX2, "Map the hedgerow"), synced
from a content vault; S and S2 take the step and turn in to both; through the review page's
revision door T sends R1 to S and R2 to S2, T2 sends R3 to S and R4 to S2; S turns in against
R1 and S2 against R4; T reviews S's R1 turn-in and sends R5, EX1's second revision, to S. The
control case: T, R2's owner, turns in against R2 himself (the turn-in door admits a revision's
owner) — S2 has not. X is a member who takes nothing.

Each "only the addressee's turn-in counts" pin is read with T's own turn-in against R2 in
the graph, asserted there first; each "names no turn-in" pin beside the row that carries one.
"""

from __future__ import annotations

import asyncio
import html
import re
import warnings
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from neo4j.exceptions import Neo4jError

from adapters.inbound import search_routes, teaching_api
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.persistence.neo4j.timed_driver import TimedSession
from core.models.enums.entity_enums import EntityType
from core.models.search_request import SearchRequest
from core.orchestrator.search_router import SearchRouter
from core.ports.query_types import SearchHit
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import record_statements
from tests.integration._activity_link_rig import (
    create,
    signed_in_client,
    sync_vault_exercises,
)
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import send_revision, turn_in, turn_in_as_its_sender

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzsearchrevisions"
WHO = ("T", "T2", "S", "S2", "X")
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
NAMES = {"T": "Ms Rivera", "T2": "Mr Okafor", "S": "Sam", "S2": "Lee", "X": "Kim"}
ROLES = {"T": "teacher", "T2": "teacher", "S": "member", "S2": "member", "X": "member"}
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.kestrel"
EX2 = f"ex.{MARK}.hedgerow"
EX1_TITLE = "Field notes on the kestrel"
EX2_TITLE = "Map the hedgerow"
INSTRUCTIONS = {
    "R1": "Add the date of each kestrel sighting and what the bird was doing.",
    "R2": "Your kestrel notes need a sketch of the bird hovering.",
    "R3": "Mark where the hedgerow is thickest and say why you think so.",
    "R4": "Name three plants you found in the hedgerow.",
    "R5": "Good dates. Now compare two mornings of kestrel hovering.",
}
TYPE = {"entity_type": EntityType.REVISED_EXERCISE.value}
#: Every query text the module searches, for the search events it leaves behind.
WORDS = ("kestrel", "field notes", "map the", "thickest", "hedgerow")

#: Each reader's revisions on the Type, newest first; and, per revision, whether its
#: addressee has turned in against it.
READS = {
    "T": ["R5", "R2", "R1"],
    "T2": ["R4", "R3"],
    "S": ["R5", "R3", "R1"],
    "S2": ["R4", "R2"],
    "X": [],
}
TURNED_IN = {"R1": True, "R2": False, "R3": False, "R4": True, "R5": False}

_CARD = re.compile(r'data-revision-uid="([^"]+)"(.*?)(?=data-revision-uid="|\Z)', re.DOTALL)
_HEAD = re.compile(r"<h4[^>]*>(.*?)</h4>", re.DOTALL)
_LINE = re.compile(r'<p class="text-sm text-muted-foreground mt-1">(.*?)</p>', re.DOTALL)
_STATE = re.compile(r'data-revision-state="(\w+)"[^>]*>(.*?)</span>', re.DOTALL)


class World:
    """The graph the doors wrote, the signed-in clients, and the reads over them."""

    def __init__(
        self,
        *,
        services: Any,  # boundary: the composed Services container
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
        anonymous: httpx.AsyncClient,
        revisions: dict[str, str],
        entries: dict[str, str],
    ) -> None:
        self.services = services
        self.driver = driver
        self.clients = clients
        self.anonymous = anonymous
        self.revisions = revisions
        self.entries = entries
        self.name_of = {uid: name for name, uid in revisions.items()}

    async def page(self, who: str, **params: str) -> str:
        response = await self.clients[who].get("/search/results", params=params)
        assert response.status_code == 200, response.text
        return response.text

    def cards(self, page: str) -> dict[str, dict[str, Any]]:
        """Each revision card on a page, in order: its heading, its line, its badge."""
        cards: dict[str, dict[str, Any]] = {}
        for uid, body in _CARD.findall(page):
            head, line, state = _HEAD.search(body), _LINE.search(body), _STATE.search(body)
            cards[self.name_of.get(uid, uid)] = {
                "head": html.unescape(head.group(1)) if head else None,
                "line": html.unescape(line.group(1)) if line else None,
                "state": state.group(1) if state else None,
                "badge": html.unescape(state.group(2)).strip() if state else None,
            }
        return cards

    async def listed(self, who: str, **params: str) -> list[str]:
        return list(self.cards(await self.page(who, **TYPE, **params)))


async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    from fasthtml.common import fast_app

    from scripts.dev.bootstrap import _wire_all_routes

    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    patch = pytest.MonkeyPatch()
    patch.setattr(teaching_api, "_REPORTS_DIR", tmp_path_factory.mktemp("reports"))
    container = skuel_app.state.container
    anonymous_app, rt = fast_app(pico=False, default_hdrs=False, secret_key="search-revisions-key")
    await _wire_all_routes(
        anonymous_app, rt, container.services, container.config, container.prometheus_metrics
    )
    token = mint_token()
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=anonymous_app),
            base_url="http://test",
            cookies={CSRF_COOKIE_NAME: token},
            headers={CSRF_HEADER_NAME: token},
            timeout=60,
        ) as anonymous,
        signed_in_client(skuel_app, UIDS["T"], MARKS["T"]) as t,
        signed_in_client(skuel_app, UIDS["T2"], MARKS["T2"]) as t2,
        signed_in_client(skuel_app, UIDS["S"], MARKS["S"]) as s,
        signed_in_client(skuel_app, UIDS["S2"], MARKS["S2"]) as s2,
        signed_in_client(skuel_app, UIDS["X"], MARKS["X"]) as x,
    ):
        for who in WHO:
            await _run(
                driver,
                """
                MATCH (u:User {uid: $uid})
                SET u.display_name = $name, u.email = $uid + '@example.com',
                    u.role = $role, u.created_at = datetime(), u.updated_at = datetime()
                """,
                uid=UIDS[who],
                name=NAMES[who],
                role=ROLES[who],
            )
        try:
            await sync_vault_exercises(
                driver,
                tmp_path_factory.mktemp("content_vault"),
                step_uid=STEP,
                exercises={EX1: EX1_TITLE, EX2: EX2_TITLE},
                teacher_uid=UIDS["T"],
                teacher_of={EX2: UIDS["T2"]},
            )
            for learner in (s, s2):
                started = await learner.post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text

            async def hand_in(client: httpx.AsyncClient, exercise: str, name: str) -> str:
                return await turn_in(client, exercise, name, body=f"{MARK} work {name}")

            entries = {
                "S/EX1": await hand_in(s, EX1, "s-ex1"),
                "S/EX2": await hand_in(s, EX2, "s-ex2"),
                "S2/EX1": await hand_in(s2, EX1, "s2-ex1"),
                "S2/EX2": await hand_in(s2, EX2, "s2-ex2"),
            }
            revisions = {
                "R1": await send_revision(driver, t, entries["S/EX1"], INSTRUCTIONS["R1"]),
                "R2": await send_revision(driver, t, entries["S2/EX1"], INSTRUCTIONS["R2"]),
                "R3": await send_revision(driver, t2, entries["S/EX2"], INSTRUCTIONS["R3"]),
                "R4": await send_revision(driver, t2, entries["S2/EX2"], INSTRUCTIONS["R4"]),
            }
            entries["S/R1"] = await hand_in(s, revisions["R1"], "s-r1")
            entries["S2/R4"] = await hand_in(s2, revisions["R4"], "s2-r4")
            revisions["R5"] = await send_revision(driver, t, entries["S/R1"], INSTRUCTIONS["R5"])
            # The control case: R2's owner's own turn-in against R2 stands (its exercise alone).
            entries["T/R2"] = await turn_in_as_its_sender(
                services, UIDS["T"], revisions["R2"], "t-own-r2", body=f"{MARK} teacher answer"
            )
            await create(s, "tasks", "Hedgerow walk on Saturday")
            await create(x, "tasks", "Hedgerow photos")
            yield World(
                services=services,
                driver=driver,
                clients={"T": t, "T2": t2, "S": s, "S2": s2, "X": x},
                anonymous=anonymous,
                revisions=revisions,
                entries=entries,
            )
        finally:
            patch.undo()
            await _run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $mark OR n.entity_uid CONTAINS $mark DETACH DELETE n",
                mark=MARK,
            )
            await _run(
                driver,
                "MATCH (e:SearchEvent) WHERE e.query_text IN $words DETACH DELETE e",
                words=list(WORDS),
            )


# =============================================================================
# The instrument
# =============================================================================


async def test_the_world_holds_the_control_case(world: World) -> None:
    """Who has turned in against each revision, as the graph holds it: R2's only turn-in is
    its owner's, so a mark that counts any turn-in would light R2."""
    by_uid = {uid: who for who, uid in UIDS.items()}
    expected = {"R1": ["S"], "R2": ["T"], "R3": [], "R4": ["S2"], "R5": []}
    for name, uid in world.revisions.items():
        rows = await _run(
            world.driver,
            """
            MATCH (r:Entity:RevisedExercise {uid: $uid})
            RETURN r.status AS status,
                   [(e:Entity)-[:FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE]->(r) | e.user_uid] AS by
            """,
            uid=uid,
        )
        assert rows[0]["status"] == "draft"
        assert sorted(by_uid[u] for u in rows[0]["by"]) == expected[name], name


# =============================================================================
# The list, the card, the narrowing
# =============================================================================


@pytest.mark.parametrize("who", WHO)
async def test_the_type_lists_every_revision_the_reader_may_read_newest_first(
    world: World, who: str
) -> None:
    assert await world.listed(who) == READS[who]


async def test_a_signed_out_caller_is_refused(world: World) -> None:
    response = await world.anonymous.get("/search/results", params=TYPE)

    assert response.status_code == 401


@pytest.mark.parametrize("who", ["S", "S2"])
async def test_the_student_reads_the_exercise_who_sent_it_and_to_do_or_turned_in(
    world: World, who: str
) -> None:
    teacher_of = {
        "R1": "Ms Rivera",
        "R2": "Ms Rivera",
        "R5": "Ms Rivera",
        "R3": "Mr Okafor",
        "R4": "Mr Okafor",
    }
    exercise_of = {
        "R1": EX1_TITLE,
        "R2": EX1_TITLE,
        "R5": EX1_TITLE,
        "R3": EX2_TITLE,
        "R4": EX2_TITLE,
    }
    number_of = {"R5": 2}

    cards = world.cards(await world.page(who, **TYPE))

    assert list(cards) == READS[who]
    for name, card in cards.items():
        assert card["head"] == exercise_of[name]
        assert card["line"] == f"Revision {number_of.get(name, 1)} · from {teacher_of[name]}"
        turned_in = TURNED_IN[name]
        assert card["state"] == ("turned_in" if turned_in else "to_do"), name
        assert card["badge"] == ("Turned in" if turned_in else "To do"), name


@pytest.mark.parametrize("who", ["T", "T2"])
async def test_the_teacher_reads_who_it_is_addressed_to_and_whether_they_turned_in(
    world: World, who: str
) -> None:
    student_of = {"R1": "Sam", "R5": "Sam", "R3": "Sam", "R2": "Lee", "R4": "Lee"}

    cards = world.cards(await world.page(who, **TYPE))

    assert list(cards) == READS[who]
    for name, card in cards.items():
        assert card["line"].endswith(f"· to {student_of[name]}"), card
        turned_in = TURNED_IN[name]
        assert card["badge"] == ("Turned in" if turned_in else "Not turned in"), name


async def test_the_teachers_own_turn_in_never_counts(world: World) -> None:
    """R2: its owner, T, has turned in against it; its addressee, S2, has not."""
    owners = await _run(
        world.driver,
        "MATCH (e:Entity {uid: $entry})-[:FULFILLS_REVISED_EXERCISE]->(:RevisedExercise {uid: $r2}) "
        "RETURN e.user_uid AS owner",
        entry=world.entries["T/R2"],
        r2=world.revisions["R2"],
    )
    assert owners == [{"owner": UIDS["T"]}]

    assert world.cards(await world.page("S2", **TYPE))["R2"]["badge"] == "To do"
    assert world.cards(await world.page("T", **TYPE))["R2"]["badge"] == "Not turned in"
    assert "R2" in await world.listed("S2", revision_state="to_do")
    assert "R2" not in await world.listed("S2", revision_state="turned_in")
    assert "R2" in await world.listed("T", revision_state="to_do")
    assert "R2" not in await world.listed("T", revision_state="turned_in")


@pytest.mark.parametrize(
    ("who", "to_do", "turned_in"),
    [
        ("S", ["R5", "R3"], ["R1"]),
        ("S2", ["R2"], ["R4"]),
        ("T", ["R5", "R2"], ["R1"]),
        ("T2", ["R3"], ["R4"]),
        ("X", [], []),
    ],
)
async def test_progress_narrows_to_one_state(
    world: World, who: str, to_do: list[str], turned_in: list[str]
) -> None:
    assert await world.listed(who, revision_state="to_do") == to_do
    assert await world.listed(who, revision_state="turned_in") == turned_in


async def test_a_progress_word_outside_its_vocabulary_is_no_filter(world: World) -> None:
    assert await world.listed("S", revision_state="done") == READS["S"]


@pytest.mark.parametrize(
    ("who", "query", "found"),
    [
        ("S", "field notes", ["R5", "R1"]),
        ("S2", "map the", ["R4"]),
        ("T", "field notes", ["R5", "R2", "R1"]),
        ("X", "field notes", []),
        # The revision's own fields still match: R3's instructions name the hedgerow.
        ("S", "thickest", ["R3"]),
    ],
)
async def test_the_exercises_title_finds_its_revisions(
    world: World, who: str, query: str, found: list[str]
) -> None:
    assert await world.listed(who, query=query) == found


# =============================================================================
# What the page names: no turn-in, though the row carries one
# =============================================================================


async def test_the_page_names_no_turn_in_entry_the_row_carries(world: World) -> None:
    owners_entry = world.entries["T/R2"]
    titles = await _run(
        world.driver,
        "UNWIND $uids AS u MATCH (e:Entity {uid: u}) RETURN e.uid AS uid, e.title AS title",
        uids=list(world.entries.values()),
    )
    assert len(titles) == len(world.entries)
    # The control: the row the page receives carries T's entry against R2.
    answer = await world.services.search_router.faceted_search(
        SearchRequest(entity_types=[EntityType.REVISED_EXERCISE], user_uid=UIDS["S2"]),
        UIDS["S2"],
        log_event=False,
    )
    assert answer.is_ok, answer
    r2_row = next(r for r in answer.value.results if r.uid == world.revisions["R2"])
    assert isinstance(r2_row, SearchHit)
    owners_title = next(row["title"] for row in titles if row["uid"] == owners_entry)
    assert owners_title in {s.title for s in r2_row.graph_context["submissions"]}

    for who in ("S2", "T", "S"):
        page = await world.page(who, **TYPE)
        # The page draws the cards the names would sit in: an absence read where cards are.
        assert list(world.cards(page)) == READS[who], who
        for row in titles:
            assert row["uid"] not in page, (who, row)
            assert html.escape(row["title"]) not in page and row["title"] not in page, (who, row)


# =============================================================================
# The plain search, the statements, the event
# =============================================================================


async def test_the_plain_search_finds_no_revision(world: World) -> None:
    """The same words find revisions by Type (the control), and none with no Type."""
    for who, found in (("S", ["R5", "R1"]), ("T", ["R5", "R2", "R1"]), ("S2", ["R2"])):
        assert await world.listed(who, query="kestrel") == found, who
    for who in WHO:
        page = await world.page(who, query="kestrel")
        assert "/revised-exercises/detail" not in page, who
    assert "Hedgerow walk on Saturday" in await world.page("S", query="hedgerow")


async def test_the_statements_one_keystroke_sends(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plain search sends what it sends without revisions (seven kind searches and the
    event's write), for a reader with revisions and one with none; the Type with a query
    two, with nothing typed one. The control counts one more for the plain search with
    revisions in its scope."""
    statements = record_statements(monkeypatch)

    async def count(who: str, **params: str) -> int:
        response, sent = await statements.measure(
            lambda: world.clients[who].get("/search/results", params=params)
        )
        assert response.status_code == 200
        return sent

    for who in ("S", "X"):
        assert await count(who, query="hedgerow") == 8, who
    assert await count("S", **TYPE, query="kestrel") == 2
    assert await count("S", **TYPE) == 1
    assert await count("X", **TYPE) == 1

    monkeypatch.setattr(
        search_routes,
        "SEARCH_PAGE_ENTITY_TYPES",
        (*search_routes.SEARCH_PAGE_ENTITY_TYPES, EntityType.REVISED_EXERCISE),
    )
    assert await count("X", query="hedgerow") == 9


async def test_search_executed_for_a_revision_search(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    published: list[dict[str, Any]] = []
    original = SearchRouter._publish_search_event

    async def spy(self: SearchRouter, query_text: Any, **kwargs: Any) -> None:
        published.append({"query_text": query_text, **kwargs})
        await original(self, query_text, **kwargs)

    monkeypatch.setattr(SearchRouter, "_publish_search_event", spy)

    await _run(
        world.driver,
        "MATCH (e:SearchEvent) WHERE e.query_text IN $w DETACH DELETE e",
        w=list(WORDS),
    )

    await world.page("S", **TYPE, query="kestrel", revision_state="to_do")

    (event,) = published
    assert event["entry_point"] == "faceted"
    assert event["result_count"] == 1  # R5: to do, and its instructions name the kestrel
    assert event["domains"] == ("revised_exercises",)
    assert event["filters"] == {}
    stored: list[dict[str, Any]] = []
    for _ in range(20):
        stored = await _run(
            world.driver,
            "MATCH (e:SearchEvent {query_text: 'kestrel'}) "
            "RETURN e.user_uid AS user, e.domains AS domains, e.filters_json AS filters, "
            "e.result_count AS n",
        )
        if stored:
            break
        await asyncio.sleep(0.1)
    assert stored == [
        {"user": UIDS["S"], "domains": ["revised_exercises"], "filters": "{}", "n": 1}
    ]


# =============================================================================
# The empty lines and the failure
# =============================================================================


async def test_the_empty_lines(world: World) -> None:
    advice = "Try adjusting your filters or search terms"

    listed = await world.page("X", **TYPE)
    assert ">No revised exercises yet.</p>" in listed and advice not in listed

    narrowed = await world.page("X", **TYPE, revision_state="to_do")
    goals = await world.page("X", entity_type="goal")
    for page in (narrowed, goals):
        assert ">No results found</p>" in page and advice in page
        assert "None" not in page

    typed = await world.page("X", **TYPE, query="kestrel")
    assert ">No results found for 'kestrel'</p>" in typed

    # The control: a reader with revisions sees them, not the empty line.
    assert "No revised exercises yet." not in await world.page("S", **TYPE)


async def test_a_failed_revision_search_says_so(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = TimedSession.run
    refused: list[str] = []

    # boundary: neo4j's run — the query, parameters and options, forwarded verbatim
    async def run(self: TimedSession, query: Any, *args: Any, **kwargs: Any) -> Any:
        text = str(getattr(query, "text", query))
        if text.lstrip().startswith("MATCH (entity:RevisedExercise)"):
            refused.append(text)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                raise Neo4jError.hydrate(
                    code="Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration",
                    message="test: transaction terminated (timeout)",
                )
        return await original(self, query, *args, **kwargs)

    sound = await world.page("S", **TYPE)
    monkeypatch.setattr(TimedSession, "run", run)
    failed = await world.page("S", **TYPE)

    assert "data-revision-uid" in sound  # the control: the same search, nothing refused
    assert refused, "the seam refused no statement"
    assert "Search error:" in failed
    assert "data-revision-uid" not in failed and "No revised exercises yet." not in failed
