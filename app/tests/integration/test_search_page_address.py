"""The ways in to a reader's revisions, and the search page's address
====================================================================

Three links open ``/search?entity_type=revised_exercise``: the GradeBook's header ("Your
revisions"), the revision page ("All your revisions →") and, for a teacher, the review
queue's Waiting view ("Every revision you sent, turned in or not →"). Each is shown to every
reader of its page, with no count, so none adds a statement to its page.

``GET /search`` reads ``entity_type``, ``revision_state`` (only with the revised-exercise
Type) and ``query`` from its address, draws them chosen and draws what their search answers;
a word outside a vocabulary is a bare 400. Every answer ``/search/results`` draws replaces the
address with the same three names.

The world is written through the app's own doors (``_revision_rig``): one PathStep whose two
exercises name teachers T (EX1, "Field notes on the kestrel") and T2 (EX2, "Map the
hedgerow"), synced from a content vault; S and S2 take the step and turn in to both; T sends
R1 to S and R2 to S2, T2 sends R3 to S and R4 to S2; S turns in against R1, S2 against R4; T
sends R5 on S's R1 turn-in. S3 turns in EX1, T sends R6, and T approves S3's entry; S4 turns
in EX1, T sends R7, and S4 turns in again against EX1 itself, not the revision: R6 is closed
by the approval and R7 turned in by the later version, and neither GradeBook line says
"Revision requested" any more. X takes nothing; T3 is a teacher who sent nothing.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio

from adapters.inbound import teaching_api
from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.inbound.teaching_ui import EVERY_REVISION_YOU_SENT_LABEL
from core.orchestrator.user_entry_orchestrator import UserEntryOrchestrator
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_recorder import record_statements
from tests.integration._activity_link_rig import create, signed_in_client, sync_vault_exercises
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._revision_rig import send_revision, turn_in
from ui.gradebook.summary import YOUR_REVISIONS_LABEL
from ui.learning_loop.revised_exercise import ALL_YOUR_REVISIONS_LABEL
from ui.search.links import REVISED_EXERCISES_SEARCH_HREF

if TYPE_CHECKING:
    from neo4j import AsyncDriver

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzsearchaddress"
WHO = ("T", "T2", "T3", "S", "S2", "S3", "S4", "X")
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
NAMES = {
    "T": "Ms Rivera",
    "T2": "Mr Okafor",
    "T3": "Ms Haddad",
    "S": "Sam",
    "S2": "Lee",
    "S3": "Ana",
    "S4": "Ravi",
    "X": "Kim",
}
TEACHERS = ("T", "T2", "T3")
STEP = f"ps.{MARK}.step"
EX1 = f"ex.{MARK}.kestrel"
EX2 = f"ex.{MARK}.hedgerow"
INSTRUCTIONS = {
    "R1": "Add the date of each kestrel sighting and what the bird was doing.",
    "R2": "Your kestrel notes need a sketch of the bird hovering.",
    "R3": "Mark where the hedgerow is thickest and say why you think so.",
    "R4": "Name three plants you found in the hedgerow.",
    "R5": "Good dates. Now compare two mornings of kestrel hovering.",
    "R6": "Say which direction the kestrel faced while it hovered.",
    "R7": "Add the weather on each morning you watched the kestrel.",
}
REVISED = "revised_exercise"
#: Every query text the module searches, for the search events it leaves behind.
WORDS = ("kestrel", "hedgerow")

#: What ``/search?entity_type=revised_exercise`` lists for each reader, newest first.
READS = {
    "S": ["R5", "R3", "R1"],
    "S2": ["R4", "R2"],
    "S3": ["R6"],
    "S4": ["R7"],
    "X": [],
    "T": ["R5", "R7", "R6", "R2", "R1"],
    "T2": ["R4", "R3"],
    "T3": [],
}

_CARD = re.compile(r'data-revision-uid="([^"]+)"')


class World:
    """The graph the doors wrote, the signed-in clients, and the reads over them."""

    def __init__(
        self,
        *,
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
        anonymous: httpx.AsyncClient,
        revisions: dict[str, str],
        entries: dict[str, str],
    ) -> None:
        self.driver = driver
        self.clients = clients
        self.anonymous = anonymous
        self.revisions = revisions
        self.entries = entries
        self.name_of = {uid: name for name, uid in revisions.items()}

    def cards(self, page: str) -> list[str]:
        """The revision cards on a page, in order, by name."""
        return [self.name_of.get(uid, uid) for uid in _CARD.findall(_results(page))]


def _results(page: str) -> str:
    """The page's results region (everything after ``id="search-results"``)."""
    _head, found, rest = page.partition('id="search-results"')
    assert found, "the page draws no results region"
    return rest


def _select(page: str, name: str) -> str:
    match = re.search(rf'<select[^>]*name="{name}".*?</select>', page, re.DOTALL)
    assert match is not None, name
    return match.group(0)


def _chosen(page: str, name: str) -> list[str]:
    return re.findall(r'<option value="([^"]*)" selected>', _select(page, name))


def _links_to(page: str, href: str) -> list[str]:
    """The text of each link on ``page`` that opens ``href``."""
    found = re.findall(
        rf'<a[^>]*href="{re.escape(html.escape(href))}"[^>]*>(.*?)</a>', page, re.DOTALL
    )
    return [html.unescape(re.sub(r"<[^>]+>", "", text)).strip() for text in found]


# boundary: neo4j query parameters and the rows a raw read returns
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
    anonymous_app, rt = fast_app(pico=False, default_hdrs=False, secret_key="search-address-key")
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
        signed_in_client(skuel_app, UIDS["T3"], MARKS["T3"]) as t3,
        signed_in_client(skuel_app, UIDS["S"], MARKS["S"]) as s,
        signed_in_client(skuel_app, UIDS["S2"], MARKS["S2"]) as s2,
        signed_in_client(skuel_app, UIDS["S3"], MARKS["S3"]) as s3,
        signed_in_client(skuel_app, UIDS["S4"], MARKS["S4"]) as s4,
        signed_in_client(skuel_app, UIDS["X"], MARKS["X"]) as x,
    ):
        clients = {"T": t, "T2": t2, "T3": t3, "S": s, "S2": s2, "S3": s3, "S4": s4, "X": x}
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
                role="teacher" if who in TEACHERS else "member",
            )
        try:
            await sync_vault_exercises(
                driver,
                tmp_path_factory.mktemp("content_vault"),
                step_uid=STEP,
                exercises={EX1: "Field notes on the kestrel", EX2: "Map the hedgerow"},
                teacher_uid=UIDS["T"],
                teacher_of={EX2: UIDS["T2"]},
            )
            for learner in ("S", "S2", "S3", "S4"):
                started = await clients[learner].post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text

            async def hand_in(who: str, exercise: str, name: str) -> str:
                return await turn_in(clients[who], exercise, name, body=f"{MARK} work {name}")

            entries = {
                "S/EX1": await hand_in("S", EX1, "s-ex1"),
                "S/EX2": await hand_in("S", EX2, "s-ex2"),
                "S2/EX1": await hand_in("S2", EX1, "s2-ex1"),
                "S2/EX2": await hand_in("S2", EX2, "s2-ex2"),
                "S3/EX1": await hand_in("S3", EX1, "s3-ex1"),
                "S4/EX1": await hand_in("S4", EX1, "s4-ex1"),
            }
            revisions = {
                "R1": await send_revision(driver, t, entries["S/EX1"], INSTRUCTIONS["R1"]),
                "R2": await send_revision(driver, t, entries["S2/EX1"], INSTRUCTIONS["R2"]),
                "R3": await send_revision(driver, t2, entries["S/EX2"], INSTRUCTIONS["R3"]),
                "R4": await send_revision(driver, t2, entries["S2/EX2"], INSTRUCTIONS["R4"]),
                "R6": await send_revision(driver, t, entries["S3/EX1"], INSTRUCTIONS["R6"]),
                "R7": await send_revision(driver, t, entries["S4/EX1"], INSTRUCTIONS["R7"]),
            }
            entries["S/R1"] = await hand_in("S", revisions["R1"], "s-r1")
            entries["S2/R4"] = await hand_in("S2", revisions["R4"], "s2-r4")
            revisions["R5"] = await send_revision(driver, t, entries["S/R1"], INSTRUCTIONS["R5"])
            approved = await t.post(f"/api/teaching/review/{entries['S3/EX1']}/approve")
            assert "Submission approved." in approved.text, approved.text
            entries["S4/EX1-again"] = await hand_in("S4", EX1, "s4-ex1-again")
            await create(s, "tasks", "Hedgerow walk on Saturday")
            yield World(
                driver=driver,
                clients=clients,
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


async def test_the_world_holds_the_approved_and_the_resubmitted_revision(world: World) -> None:
    """No one turned in against R6 or R7: T approved S3's entry, S4 handed in a later version."""
    rows = await _run(
        world.driver,
        """
        UNWIND $uids AS uid
        MATCH (r:Entity:RevisedExercise {uid: uid})
        RETURN r.uid AS uid,
               [(e:Entity)-[:FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE]->(r) | e.uid] AS turn_ins
        """,
        uids=[world.revisions["R6"], world.revisions["R7"]],
    )
    assert [row["turn_ins"] for row in rows] == [[], []]
    statuses = await _run(
        world.driver,
        "UNWIND $uids AS uid MATCH (e:Entity {uid: uid}) RETURN e.status AS status",
        uids=[world.entries["S3/EX1"], world.entries["S4/EX1-again"]],
    )
    assert [row["status"] for row in statuses] == ["completed", "submitted"]
    for who, line in (("S3", "Feedback received"), ("S4", "Waiting")):
        gradebook = (await world.clients[who].get("/gradebook")).text
        assert f">{line}</span>" in gradebook, who
        assert ">Revision requested</span>" not in gradebook, who


# =============================================================================
# The page, from its address
# =============================================================================


@pytest.mark.parametrize("who", list(READS))
async def test_the_type_the_address_chose_is_drawn_with_its_list(world: World, who: str) -> None:
    response = await world.clients[who].get(REVISED_EXERCISES_SEARCH_HREF)

    assert response.status_code == 200
    page = response.text
    assert _chosen(page, "entity_type") == [REVISED]
    assert 'x-model.fill="entityType"' in _select(page, "entity_type")
    assert world.cards(page) == READS[who]
    if not READS[who]:
        assert ">No revised exercises yet.</p>" in page
    assert "Enter a search query to begin" not in page


async def test_a_signed_out_caller_is_refused(world: World) -> None:
    response = await world.anonymous.get(REVISED_EXERCISES_SEARCH_HREF)

    assert response.status_code == 401


@pytest.mark.parametrize(("state", "listed"), [("to_do", ["R5", "R3"]), ("turned_in", ["R1"])])
async def test_progress_the_address_chose(world: World, state: str, listed: list[str]) -> None:
    page = (
        await world.clients["S"].get(
            "/search", params={"entity_type": REVISED, "revision_state": state}
        )
    ).text

    assert _chosen(page, "revision_state") == [state]
    assert world.cards(page) == listed


async def test_the_query_the_address_carried(world: World) -> None:
    page = (
        await world.clients["S"].get("/search", params={"entity_type": REVISED, "query": "kestrel"})
    ).text

    assert re.search(r'name="query"[^>]*value="kestrel"', page)
    assert world.cards(page) == ["R5", "R1"]


async def test_an_address_naming_a_type_and_a_nous_draws_the_type_alone(world: World) -> None:
    page = (
        await world.clients["S"].get("/search", params={"entity_type": REVISED, "nous": "body"})
    ).text

    assert _chosen(page, "entity_type") == [REVISED]
    assert _chosen(page, "nous") == []
    assert world.cards(page) == READS["S"]


async def test_an_input_alias_reads_as_its_type(world: World) -> None:
    page = (
        await world.clients["S"].get("/search", params={"entity_type": "Revised-Exercise"})
    ).text

    assert _chosen(page, "entity_type") == [REVISED]
    assert world.cards(page) == READS["S"]


async def test_progress_with_another_type_is_no_filter(world: World) -> None:
    page = (
        await world.clients["S"].get(
            "/search", params={"entity_type": "task", "revision_state": "to_do"}
        )
    ).text

    assert _chosen(page, "entity_type") == ["task"]
    assert _chosen(page, "revision_state") == []
    assert "Hedgerow walk on Saturday" in _results(page)


@pytest.mark.parametrize(
    "address",
    [
        {"entity_type": "bogus"},
        {"entity_type": "ku"},
        {"entity_type": "ps"},
        {"entity_type": REVISED, "revision_state": "done"},
    ],
)
async def test_a_word_the_page_does_not_know_is_a_bare_400(
    world: World, address: dict[str, str]
) -> None:
    response = await world.clients["S"].get("/search", params=address)

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/plain")
    assert "<html" not in response.text


# =============================================================================
# What each page sends
# =============================================================================


async def test_the_statements_the_search_page_sends(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's own reads are 10; the list the address chose adds what its search sends
    from the results region (the Type 1, a query the search event too)."""
    statements = record_statements(monkeypatch)

    async def count(path: str, **params: str) -> int:
        response, sent = await statements.measure(
            lambda: world.clients["S"].get(path, params=params)
        )
        assert response.status_code == 200
        return sent

    bare = await count("/search")
    typed = await count("/search", entity_type=REVISED)
    typed_query = await count("/search", entity_type=REVISED, query="kestrel")
    query_alone = await count("/search", query="hedgerow")

    assert (bare, typed, typed_query, query_alone) == (10, 11, 12, 18)
    assert typed - bare == await count("/search/results", entity_type=REVISED)
    assert query_alone - bare == await count("/search/results", query="hedgerow")


@pytest.mark.parametrize("who", ["S", "X", "T"])
async def test_the_gradebook_carries_your_revisions_and_reads_no_more(
    world: World, who: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    statements = record_statements(monkeypatch)

    response, sent = await statements.measure(lambda: world.clients[who].get("/gradebook"))

    assert response.status_code == 200
    assert _links_to(response.text, REVISED_EXERCISES_SEARCH_HREF) == [YOUR_REVISIONS_LABEL]
    assert sent == 2


async def test_the_recorder_counts_a_statement_the_gradebook_would_add(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control: one more read on the GradeBook's path is counted."""
    original = UserEntryOrchestrator.get_student_exchange_summaries

    # boundary: the orchestrator method's arguments and Result, forwarded verbatim
    async def summaries_and_one_more(self: UserEntryOrchestrator, *args: Any, **kwargs: Any) -> Any:
        await _run(world.driver, "RETURN 1 AS one")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(
        UserEntryOrchestrator, "get_student_exchange_summaries", summaries_and_one_more
    )
    statements = record_statements(monkeypatch)

    _response, sent = await statements.measure(lambda: world.clients["S"].get("/gradebook"))

    assert sent == 3


@pytest.mark.parametrize(("who", "lists"), [("S", READS["S"]), ("T", READS["T"])])
async def test_the_revision_page_links_every_revision_its_reader_may_read(
    world: World, who: str, lists: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """R1's student and R1's teacher each open the page (its audience read, then its
    standing read); the link lists the student's revisions to the student and the
    teacher's to the teacher."""
    statements = record_statements(monkeypatch)

    response, sent = await statements.measure(
        lambda: world.clients[who].get(
            "/revised-exercises/detail", params={"uid": world.revisions["R1"]}
        )
    )

    assert response.status_code == 200
    assert sent == 2
    assert _links_to(response.text, REVISED_EXERCISES_SEARCH_HREF) == [ALL_YOUR_REVISIONS_LABEL]
    followed = await world.clients[who].get(REVISED_EXERCISES_SEARCH_HREF)
    assert world.cards(followed.text) == lists


@pytest.mark.parametrize("who", ["T", "T3"])
async def test_the_queue_links_every_revision_sent_on_its_waiting_view_only(
    world: World, who: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    statements = record_statements(monkeypatch)

    waiting, waiting_sent = await statements.measure(
        lambda: world.clients[who].get("/teaching/queue", params={"view": "waiting"})
    )
    needs_review, needs_review_sent = await statements.measure(
        lambda: world.clients[who].get("/teaching/queue")
    )

    assert (waiting.status_code, needs_review.status_code) == (200, 200)
    assert _links_to(waiting.text, REVISED_EXERCISES_SEARCH_HREF) == [EVERY_REVISION_YOU_SENT_LABEL]
    assert _links_to(needs_review.text, REVISED_EXERCISES_SEARCH_HREF) == []
    assert (waiting_sent, needs_review_sent) == (2, 2)


async def test_the_waiting_view_lists_the_revisions_still_to_do_the_link_every_one(
    world: World,
) -> None:
    """The Waiting view lists the entries whose revision is still to do (R5's, R2's); the
    link lists every revision T sent, R6 closed by the approval and R7 turned in among them."""
    waiting = (await world.clients["T"].get("/teaching/queue", params={"view": "waiting"})).text
    reviewed = set(re.findall(r'href="/teaching/review/([^"]+)"', waiting))

    assert reviewed == {world.entries["S/R1"], world.entries["S2/EX1"]}
    followed = (await world.clients["T"].get(REVISED_EXERCISES_SEARCH_HREF)).text
    states = dict(
        re.findall(
            r'data-revision-uid="([^"]+)".*?data-revision-state="(\w+)"', followed, re.DOTALL
        )
    )
    by_name = {world.name_of[uid]: state for uid, state in states.items()}
    assert by_name == {
        "R5": "to_do", "R7": "turned_in", "R6": "closed", "R2": "to_do", "R1": "turned_in"
    }  # fmt: skip


# =============================================================================
# What each results answer writes
# =============================================================================


@pytest.mark.parametrize(
    ("sent", "written"),
    [
        (
            {"entity_type": REVISED, "revision_state": "turned_in", "sort_order": "title_asc"},
            "/search?entity_type=revised_exercise&revision_state=turned_in",
        ),
        (
            {"entity_type": REVISED, "query": "kestrel"},
            "/search?entity_type=revised_exercise&query=kestrel",
        ),
        ({}, "/search"),
        ({"entity_type": "bogus"}, "/search"),
    ],
)
async def test_each_results_answer_replaces_the_address(
    world: World, sent: dict[str, str], written: str
) -> None:
    response = await world.clients["S"].get("/search/results", params=sent)

    assert response.status_code == 200
    assert response.headers["hx-replace-url"] == written
    assert "hx-push-url" not in response.headers
