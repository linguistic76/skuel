"""The turn-in door against a revision admits exactly the turn-in the revision's page offers.

The revision page offers the student a revision is addressed to "Submit Revision" while it is to
do and "Turn in again" once it is turned in (``student_turn_in``); it offers none once the
exercise it revises is removed, once a newer revision was sent on the turn-in its state rests
on, or once it is closed (the entry it answers approved). The turn-in door decides the same
rule under the root exercise's turn-in lock and refuses the rest with the student's words, at
422 (``TurnInRefusal``). The teacher who sent a revision does not answer it: the reference
claim check refuses her (403), and the Submit page tells her so instead of drawing a form.

One PathStep; EX1 and EX3 name T, EX2 names T2. Every state is written through the app's own
doors. One learner per case, so each case meets the revision as its label says:

====  ======  ==============================================================  ==================
case  actor   the revision and the turn-in                                    door
====  ======  ==============================================================  ==================
c1    ada     open; from the revision page's own link                         upload
c2    ben     open; from the report page box's own link                       upload
c3    dot     open; asking no one                                             upload
c4    eli     no revision; against the exercise itself                        upload
c5    fay     open; a vault note flipped to ``status: submitted``             vault copy
c6    gwen    open, T2's revision                                             upload
c7    ivy     turned in, awaiting review, nothing newer ("Turn in again")     upload
c8    jon     turned in asking no one; again asking review                    upload
c9    kai     turned in by a later version of the exercise                    upload
c10   rex     turned in, the response reviewed (a report, no revision)        upload
c11   ray     open; the JSON door                                             JSON
c12   sue     open; the structured form door                                  form
k1    hal     turned in; T sent a newer revision on that turn-in              upload
k2    hav     turned in; a newer revision sent                                vault copy
k3    lou     closed; asking review                                           upload
k4    mo      closed; asking no one                                           upload
k5    quin    closed; a vault note flipped                                    vault copy
k6    ria     closed; the JSON door                                           JSON
k7    sam     closed; the structured form door                                form
k8    T       Ned's revision, the teacher's own; asking review                upload
k9    T       Ned's revision, the teacher's own; asking no one                upload
k10   T2      Ned's revision, another teacher                                 upload
k11   X       Ned's revision, a stranger                                      upload
c13   ned     open; his own first turn-in, after the four tries above         upload
k12   ola     EX3 removed; asking review                                      upload
k13   ola     EX3 removed; asking no one                                      upload
k14   pia     EX3 removed; a vault note flipped                               vault copy
====  ======  ==============================================================  ==================

For each case: the door's status, code and words; for the student it is addressed to, the
revision page and the Submit page agree with the door (an offer and a form exactly when it
admits, the door's own words in the Submit page's banner when it refuses); and a refused case
changes no surface any reader reads. Then the orders, one at a time and at once, the claim
check's reach onto the two paths that are not turn-ins, and a step that lists a revision, which
is no claim on it.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import re
from contextlib import AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio

from adapters.inbound import teaching_api
from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from core.models.exercises.revision_turn_in import (
    EXERCISE_REMOVED_FOR_STUDENT,
    REVISION_CLOSED_FOR_STUDENT,
    SENT_BY_YOU,
    newer_revision_sent,
)
from core.models.type_hints import UserUID
from core.services.ingestion.config import build_sync_allowlist
from core.services.ingestion.user_entry_ingestion import ingest_user_entry
from core.services.vault.vault_descriptor import VaultDescriptor, VaultKind, VaultRegistry
from core.services.vault.vault_reconciler import VaultReconciler
from core.utils.result_simplified import Result
from core.utils.uid_generator import UIDGenerator
from core.utils.zone_context import default_zone
from tests.helpers.production_backends import build_ingestion_service, build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.helpers.statement_cost import statements_sent_by
from tests.integration._activity_link_rig import (
    create,
    signed_in_client,
    sync_vault,
    sync_vault_exercises,
    touch_forward,
)
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import pill_rows
from tests.integration._revision_rig import send_revision

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzturnindoor"
TEACHERS = ("T", "T2")
LEARNERS = (
    "ada", "ben", "dot", "eli", "fay", "gwen", "ivy", "jon", "kai", "rex", "ray", "sue", "hal",
    "hav", "lou", "mo", "quin", "ria", "sam", "ned", "ola", "pia", "oa", "ob", "oc", "r1a",
    "r1b", "r2a", "r2b", "r2c", "sc",
)  # fmt: skip
WHO = (*TEACHERS, *LEARNERS, "X")
MARKS = {who: f"{MARK}{who.lower()}" for who in WHO}
UIDS = {who: seed_user_uid(MARKS[who]) for who in WHO}
STEP = f"ps.{MARK}.step"
EX1, EX2, EX3 = f"ex.{MARK}.kestrel", f"ex.{MARK}.hedgerow", f"ex.{MARK}.swallows"
EX_TITLE = {EX1: "Field notes on the kestrel", EX2: "Map the hedgerow", EX3: "Count the swallows"}
EX_OF = {who: EX1 for who in LEARNERS} | {"gwen": EX2, "ola": EX3, "pia": EX3}
TEACHER_OF = {who: ("T2" if EX_OF[who] == EX2 else "T") for who in LEARNERS}
NO_REVISION = ("eli",)
TURNED_IN_NEWER = ("hal", "hav")
TURNED_IN = ("ivy", "rex")
CLOSED = ("lou", "mo", "quin", "ria", "sam")
DRAFTS = ("fay", "quin", "pia", "hav")
TURN_IN_LABELS = ("Submit Revision", "Turn in again")
CLAIM_REFUSED = "FORBIDDEN_SUBMIT_FOR_EXERCISE"


class World:
    """The graph the doors wrote, the signed-in clients, and the entries and revisions by name."""

    def __init__(
        self,
        services: Any,  # boundary: the composed app's Services container
        driver: AsyncDriver,
        clients: dict[str, httpx.AsyncClient],
    ) -> None:
        self.services = services
        self.driver = driver
        self.clients = clients
        self.revisions: dict[str, str] = {}
        self.entries: dict[str, str] = {}
        self.drafts: dict[str, str] = {}
        self.reports: dict[str, str] = {}
        self.vault: Path = Path()


# boundary: neo4j query parameters and the rows a raw read returns
async def _run(driver: AsyncDriver, cypher: str, **params: Any) -> list[dict[str, Any]]:
    async with driver.session() as session:
        return await (await session.run(cypher, **params)).data()


def _plain(text: str) -> str:
    body = re.sub(r"<(script|style|head|nav|aside)[^>]*>.*?</\1>", " ", text, flags=re.DOTALL)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(body))).strip()


async def _upload(
    w: World, who: str, target: str, name: str, *, review: bool = True
) -> httpx.Response:
    """The upload door, with the fields the Submit page's form posts."""
    data = {"fulfills_exercise_uid": target}
    if review:
        data |= {"pipeline": "teacher_review", "audience": "teachers"}
    return await w.clients[who].post(
        "/api/user-entries/upload",
        files={
            "file": (f"{name.replace('/', '-')}.md", f"{MARK} {name}".encode(), "text/markdown")
        },
        data=data,
    )


async def _hand_in(w: World, who: str, target: str, name: str, *, review: bool = True) -> str:
    sent = await _upload(w, who, target, name, review=review)
    assert sent.status_code == 201, (name, sent.text)
    w.entries[name] = str(sent.json()["user_entry"]["uid"])
    return w.entries[name]


# boundary: the vault door's result payload
async def _draft(w: World, who: str, target: str, *, status: str = "in process") -> dict[str, Any]:
    """A personal-vault note naming ``target`` — the vault door, as a sync calls it."""
    result = await ingest_user_entry(
        data={"pipeline": "knowledge", "title": f"{who} note", "fulfills_exercise_uid": target,
              "status": status, "content": f"{MARK} {who} note"},
        file_path=Path(f"/vault/{MARKS[who]}/{who}-note.md"),
        user_uid=UserUID(UIDS[who]),
        user_entry_service=w.services.user_entry,
        prior_uid=w.drafts.get(who),
    )  # fmt: skip
    assert result.is_ok, result
    value = dict(result.value)
    w.drafts[who] = str(value["uid"])
    return value


async def _approve(w: World, entry: str) -> httpx.Response:
    return await w.clients["T"].post(f"/api/teaching/review/{w.entries[entry]}/approve")


def _write_step(vault: Path, exercises: tuple[str, ...]) -> None:
    step_file = vault / f"{STEP}.md"
    step_file.write_text(
        "---\n"
        f"type: ps\nuid: {STEP}\ntitle: {STEP}\n"
        "exercise_uids:\n" + "".join(f"  - {uid}\n" for uid in exercises) + "---\nA lesson.\n"
    )
    touch_forward(step_file)


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    services = skuel_app.state.services
    driver: AsyncDriver = services.neo4j_driver
    patch = pytest.MonkeyPatch()
    patch.setattr(teaching_api, "_REPORTS_DIR", tmp_path_factory.mktemp("reports"))
    async with AsyncExitStack() as stack:
        c = {
            who: await stack.enter_async_context(signed_in_client(skuel_app, UIDS[who], MARKS[who]))
            for who in WHO
        }
        w = World(services, driver, c)
        try:
            for who in WHO:
                await _run(
                    driver,
                    "MATCH (u:User {uid: $uid}) SET u.display_name = $name, "
                    "u.email = $uid + '@example.com', u.role = $role, "
                    "u.created_at = datetime(), u.updated_at = datetime()",
                    uid=UIDS[who], name=who.capitalize(),
                    role="teacher" if who in TEACHERS else "member",
                )  # fmt: skip
            vault = w.vault = tmp_path_factory.mktemp("content_vault")
            await sync_vault_exercises(
                driver, vault, step_uid=STEP, exercises=EX_TITLE, teacher_uid=UIDS["T"],
                teacher_of={EX2: UIDS["T2"]},
            )  # fmt: skip
            # each learner in their teacher's classroom (the student page reads a teacher's own)
            for teacher in TEACHERS:
                made = await c[teacher].post(
                    "/api/groups/create", json={"name": f"{MARK} {teacher}"}
                )
                assert made.status_code == 201, made.text
                group = str(made.json()["uid"])
                for learner in (x for x in LEARNERS if TEACHER_OF[x] == teacher):
                    added = await c[teacher].post(
                        f"/api/groups/{group}/members/add", json={"user_uid": UIDS[learner]}
                    )
                    assert added.status_code == 200, added.text
            for learner in LEARNERS:
                started = await c[learner].post(
                    f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
                )
                assert started.status_code == 200, started.text[:300]
            for learner in LEARNERS:
                if learner in NO_REVISION:
                    continue
                await _hand_in(w, learner, EX_OF[learner], f"{learner}/v1")
                w.revisions[learner] = await send_revision(
                    driver,
                    c[TEACHER_OF[learner]],
                    w.entries[f"{learner}/v1"],
                    f"{MARK} R {learner}",
                )
            for learner in TURNED_IN_NEWER:
                await _hand_in(w, learner, w.revisions[learner], f"{learner}/R")
                w.revisions[f"{learner}2"] = await send_revision(
                    driver, c["T"], w.entries[f"{learner}/R"], f"{MARK} R {learner} 2"
                )
            for learner in TURNED_IN:
                await _hand_in(w, learner, w.revisions[learner], f"{learner}/R")
            # the response reviewed: T's report on Rex's turn-in, no revision with it
            reported = await c["T"].post(
                f"/api/teaching/review/{w.entries['rex/R']}/report",
                files={
                    "feedback_file": ("fb.md", f"{MARK} well revised".encode(), "text/markdown")
                },
            )
            assert "Feedback submitted successfully." in reported.text, reported.text[:300]
            await _hand_in(w, "jon", w.revisions["jon"], "jon/R", review=False)
            await _hand_in(w, "kai", EX1, "kai/v2")
            for learner in CLOSED:
                approved = await _approve(w, f"{learner}/v1")
                assert "Submission approved." in approved.text, approved.text[:300]
            for learner in DRAFTS:
                await _draft(w, learner, w.revisions[learner])
            # EX3 removed from the content vault (the one curriculum door)
            (vault / f"{EX3}.md").unlink()
            _write_step(vault, (EX1, EX2))
            await sync_vault(driver, vault)
            assert (await _run(driver, "MATCH (e:Entity {uid: $u}) RETURN count(e) AS n", u=EX3))[
                0
            ]["n"] == 0
            for key, rev in w.revisions.items():
                rows = await _run(
                    driver,
                    "MATCH (:Entity {uid: $r})-[:RESPONDS_TO_REPORT]->(rep) RETURN rep.uid AS u",
                    r=rev,
                )
                if rows:
                    w.reports[key] = str(rows[0]["u"])
            yield w
        finally:
            patch.undo()
            await _run(
                driver,
                "MATCH (n) WHERE n.uid CONTAINS $m OR n.entity_uid CONTAINS $m "
                "OR n.user_uid IN $uids DETACH DELETE n",
                m=MARK,
                uids=list(UIDS.values()),
            )
            # the classrooms: a generated uid, the teacher on ``owner_uid``, the mark in the name
            await _run(driver, "MATCH (g:Group) WHERE g.name CONTAINS $m DETACH DELETE g", m=MARK)


# ============================================================================
# The surfaces a turn-in against a revision can change, read by their readers
# ============================================================================

_CARD = re.compile(r'data-revision-uid="([^"]+)"(.*?)(?=data-revision-uid="|\Z)', re.DOTALL)
_STATE = re.compile(r'data-revision-state="(\w+)"[^>]*>(.*?)</span>', re.DOTALL)
_ANCHOR = re.compile(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.DOTALL)
_TURN = re.compile(
    r'<div[^>]*data-entry-uid="([^"]+)"[^>]*data-exercise-uid="([^"]+)"[^>]*>(.*?)'
    r'(?=<div[^>]*data-entry-uid="|<p[^>]*data-more-turn-ins="|\Z)', re.DOTALL)  # fmt: skip


def _cards(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for uid, body in _CARD.findall(text):
        state = _STATE.search(body)
        out[uid] = f"{state.group(1)}:{_plain(state.group(2))}" if state else "-"
    return out


def _thread(text: str) -> list[str]:
    items = []
    for chunk in re.split(r'class="border-l-4 ', text)[1:]:
        kind = re.search(r'<span class="font-medium text-sm">(.*?)</span>', chunk, re.DOTALL)
        items.append(_plain(kind.group(1)) if kind else "?")
    return items


def _gradebook(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for href, body in re.findall(
        r'<a[^>]*href="(/exchange\?exercise=[^"]+)"[^>]*>(.*?)</a>', text, re.DOTALL
    ):
        status = re.findall(r">(Waiting|Feedback received|Revision requested)</span>", body)
        out[html_lib.unescape(href).split("exercise=")[1].split("&")[0]] = (
            status[-1] if status else "?"
        )
    return out


class Offer(TypedDict):
    """What a revision's region draws: its state badge, the turn-ins it offers, removed or not."""

    state: str | None
    turn_in: list[str]
    removed: bool


def _offer(region: str) -> Offer:
    """A revision's state badge, the turn-ins it offers, and whether its exercise is removed."""
    state = _STATE.search(region)
    labels = [_plain(t) for _h, t in _ANCHOR.findall(region) if _plain(t) in TURN_IN_LABELS]
    return {
        "state": f"{state.group(1)}:{_plain(state.group(2))}" if state else None,
        "turn_in": labels,
        "removed": "data-exercise-removed" in region,
    }


def _revision_page(text: str) -> Offer:
    at = text.find('data-revision-heading="1"')
    assert at >= 0, _plain(text)[:200]
    return _offer(text[at : text.find("</main>", at)])


def _report_box(text: str) -> Offer | None:
    at = text.find("data-revision-box=")
    if at < 0:
        return None
    start = text.rfind("<div", 0, at)
    end = text.find('href="/gradebook"', start)
    return _offer(text[start : end if end > 0 else len(text)])


async def _pending(w: World, who: str) -> list[str]:
    uid = UserUID(UIDS[who])
    await w.services.user.activity.invalidate_context(uid, immediate=True)
    ctx = await w.services.user.get_rich_unified_context(uid)
    assert ctx.is_ok, ctx
    return sorted(str(r.get("uid")) for r in ctx.value.pending_revised_exercises)


# boundary: each reader's view, compared before and after a turn-in
async def surfaces(w: World, student: str, rev_keys: tuple[str, ...]) -> dict[str, Any]:
    """Everything a turn-in against the student's revisions can change, read by their readers."""
    c = w.clients
    teacher, ex = TEACHER_OF[student], EX_OF[student]
    revs = [w.revisions[k] for k in rev_keys]
    out: dict[str, Any] = {}
    search = {"entity_type": "revised_exercise", "limit": "100"}
    s_cards = _cards((await c[student].get("/search/results", params=search)).text)
    t_cards = _cards((await c[teacher].get("/search/results", params=search)).text)
    out["cards"] = {r: (s_cards.get(r), t_cards.get(r)) for r in revs}
    for view in ("", "waiting"):
        queue = await c[teacher].get("/teaching/queue", params={"view": view} if view else None)
        out[f"queue {view}"] = sorted(re.findall(r'href="/teaching/review/([^"]+)"', queue.text))
    page = (await c[teacher].get(f"/teaching/students/{UIDS[student]}/submissions")).text
    out["student page"] = {
        section: sorted(set(re.findall(r"/api/teaching/review/([^/\"]+)/panel", body)))
        for section, body in re.findall(
            r'x-show="section === \'(\w+)\'"(.*?)(?=x-show="section === |\Z)', page, re.DOTALL
        )
    }
    out["gradebook"] = _gradebook((await c[student].get("/gradebook")).text).get(ex)
    out["exchange teacher"] = _thread(
        (await c[teacher].get("/exchange", params={"exercise": ex, "student": UIDS[student]})).text
    )
    out["exchange student"] = _thread(
        (await c[student].get("/exchange", params={"exercise": ex})).text
    )
    out["pending"] = await _pending(w, student)
    row = pill_rows((await c[student].get(f"/learning-loop/ps/{STEP}/exercises")).text).get(ex)
    out["step pill"] = None if row is None else (row.standing, row.words, row.links)
    sf = (await c[student].get(f"/learning-loop/ps/{STEP}/submissions-and-feedback")).text
    out["step submissions"] = [
        (entry, "earlier" if "data-earlier-version" in body
         else (re.search(r'data-exercise-standing="(\w+)"', body) or [None, "-"])[1])
        for entry, exu, body in _TURN.findall(sf) if exu == ex
    ]  # fmt: skip
    for key, r in zip(rev_keys, revs, strict=True):
        out[f"revision page {r}"] = [
            _revision_page((await c[who].get("/revised-exercises/detail", params={"uid": r})).text)
            for who in (student, teacher)
        ]
        if key in w.reports:
            report = await c[student].get("/entry-reports/detail", params={"uid": w.reports[key]})
            out[f"report box {r}"] = _report_box(report.text)
        out[f"turn-ins {r}"] = await _run(
            w.driver,
            "MATCH (e:Entity)-[f:FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE]->(:Entity {uid: $u}) "
            "RETURN e.uid AS e, type(f) AS t, e.status AS status ORDER BY e.uid",
            u=r,
        )
    return out


# ============================================================================
# 1. Each case: the door's answer, the pages' agreement, no surface changed on a refusal
# ============================================================================

CLOSED_ANSWER = (422, "BUSINESS_REVISION_CLOSED", REVISION_CLOSED_FOR_STUDENT)
REMOVED_ANSWER = (422, "BUSINESS_EXERCISE_REMOVED", EXERCISE_REMOVED_FOR_STUDENT)
NEWER_ANSWER = (422, "BUSINESS_NEWER_REVISION_SENT", newer_revision_sent(2))
CLAIM_ANSWER = (
    403,
    CLAIM_REFUSED,
    "belongs to no PathStep you are in progress on, and it is not a revision addressed to you.",
)
ADMITTED = (201, None, None)

# (id, actor, revision, door, asking review, from, whose surfaces, the answer)
CASES: tuple[tuple[str, str, str, str, bool, str, str, tuple[int, str | None, str | None]], ...] = (
    ("c1", "ada", "ada", "upload", True, "revision page", "ada", ADMITTED),
    ("c2", "ben", "ben", "upload", True, "report page", "ben", ADMITTED),
    ("c3", "dot", "dot", "upload", False, "address", "dot", ADMITTED),
    ("c4", "eli", EX1, "upload", True, "address", "eli", ADMITTED),
    ("c5", "fay", "fay", "vault", True, "vault", "fay", ADMITTED),
    ("c6", "gwen", "gwen", "upload", True, "address", "gwen", ADMITTED),
    ("c7", "ivy", "ivy", "upload", True, "revision page", "ivy", ADMITTED),
    ("c8", "jon", "jon", "upload", True, "revision page", "jon", ADMITTED),
    ("c9", "kai", "kai", "upload", True, "revision page", "kai", ADMITTED),
    ("c10", "rex", "rex", "upload", True, "revision page", "rex", ADMITTED),
    ("c11", "ray", "ray", "json", True, "api", "ray", ADMITTED),
    ("c12", "sue", "sue", "form", True, "api", "sue", ADMITTED),
    ("k1", "hal", "hal", "upload", True, "address", "hal", NEWER_ANSWER),
    ("k2", "hav", "hav", "vault", True, "vault", "hav", NEWER_ANSWER),
    ("k3", "lou", "lou", "upload", True, "address", "lou", CLOSED_ANSWER),
    ("k4", "mo", "mo", "upload", False, "address", "mo", CLOSED_ANSWER),
    ("k5", "quin", "quin", "vault", True, "vault", "quin", CLOSED_ANSWER),
    ("k6", "ria", "ria", "json", True, "api", "ria", CLOSED_ANSWER),
    ("k7", "sam", "sam", "form", True, "api", "sam", CLOSED_ANSWER),
    ("k8", "T", "ned", "upload", True, "address", "ned", CLAIM_ANSWER),
    ("k9", "T", "ned", "upload", False, "address", "ned", CLAIM_ANSWER),
    ("k10", "T2", "ned", "upload", False, "address", "ned", CLAIM_ANSWER),
    ("k11", "X", "ned", "upload", False, "address", "ned", CLAIM_ANSWER),
    ("c13", "ned", "ned", "upload", True, "revision page", "ned", ADMITTED),
    ("k12", "ola", "ola", "upload", True, "address", "ola", REMOVED_ANSWER),
    ("k13", "ola", "ola", "upload", False, "address", "ola", REMOVED_ANSWER),
    ("k14", "pia", "pia", "vault", True, "vault", "pia", REMOVED_ANSWER),
)  # fmt: skip


async def _send(
    w: World, cid: str, who: str, target: str, key: str, door: str, review: bool
) -> tuple[int, str | None, str | None]:
    """One turn-in through ``door``: its status, its error code and its words.

    The vault door answers a sync, not a request: a filed copy is ``ADMITTED``, a refused one
    carries no status or code, only the words the sync reports for the file.
    """
    c = w.clients
    if door == "vault":
        flipped = await _draft(w, who, target, status="submitted")
        error = flipped.get("submission_error")
        if error is None:
            assert flipped.get("submitted_copy_uid"), flipped
            return ADMITTED
        assert not flipped.get("submitted_copy_uid"), flipped
        prefix = "'status: submitted' filed no copy — "
        assert str(error).startswith(prefix), error
        return (0, None, str(error).removeprefix(prefix))
    if door == "json":
        response = await c[who].post(
            "/api/user-entries",
            json={"title": f"{who} json", "content": f"{MARK} json", "pipeline": "teacher_review",
                  "fulfills_exercise_uid": target},
        )  # fmt: skip
    elif door == "form":
        response = await c[who].post(
            "/api/user-entries/form",
            json={"exercise_uid": target, "form_data": {"notes": f"{MARK} form"}},
        )
    else:
        response = await _upload(w, who, target, f"{who}/{cid}", review=review)
    if response.status_code == 201:
        return ADMITTED
    body = response.json()
    return (response.status_code, body.get("code"), body.get("message"))


@pytest.mark.parametrize("case", CASES, ids=[case[0] for case in CASES])
async def test_the_door_admits_what_the_page_offers_and_a_refusal_changes_nothing(
    world: World,
    case: tuple[str, str, str, str, bool, str, str, tuple[int, str | None, str | None]],
) -> None:
    w = world
    cid, who, key, door, review, via, student, (status, code, words) = case
    target = w.revisions.get(key, key)
    rev_keys = tuple(k for k in (key, f"{key}2") if k in w.revisions)
    addressee = who == student and key in w.revisions

    # the page the student follows offers the turn-in exactly when the door admits it
    if addressee:
        page = _revision_page(
            (await w.clients[who].get("/revised-exercises/detail", params={"uid": target})).text
        )
        assert bool(page["turn_in"]) is (status == 201), page
        if via in ("revision page", "report page"):
            if via == "report page":
                report = await w.clients[who].get(
                    "/entry-reports/detail", params={"uid": w.reports[key]}
                )
                region = report.text[report.text.find("data-revision-box=") :]
            else:
                region = (
                    await w.clients[who].get("/revised-exercises/detail", params={"uid": target})
                ).text
            hrefs = [
                html_lib.unescape(h)
                for h, t in _ANCHOR.findall(region)
                if _plain(t) in TURN_IN_LABELS
            ]
            assert hrefs == [f"/submissions/submit?exercise_uid={target}"], hrefs
        submit = await w.clients[who].get("/submissions/submit", params={"exercise_uid": target})
        assert submit.status_code == 200, submit.text[:300]
        drawn = f'name="fulfills_exercise_uid" value="{target}"' in submit.text
        assert drawn is (status == 201), _plain(submit.text)[:400]
        if status != 201:
            assert words is not None and words in _plain(submit.text), _plain(submit.text)[:600]
            assert "← Back to the revision" in _plain(submit.text)
    elif who == "T":
        # the teacher who sent it: told only its student turns it in, no form
        submit = await w.clients[who].get("/submissions/submit", params={"exercise_uid": target})
        assert submit.status_code == 200, submit.text[:300]
        assert SENT_BY_YOU in _plain(submit.text) and "fulfills_exercise_uid" not in submit.text
    elif key in w.revisions:
        submit = await w.clients[who].get("/submissions/submit", params={"exercise_uid": target})
        assert submit.status_code == 404, submit.text[:300]

    before = await surfaces(w, student, rev_keys) if rev_keys else None
    answer = await _send(w, cid, who, target, key, door, review)
    after = await surfaces(w, student, rev_keys) if rev_keys else None

    if door == "vault":
        assert (answer[0] == 201) is (status == 201), answer
    else:
        assert answer[0] == status, answer
    if code is not None and door != "vault":
        assert answer[1] == code, answer
    if words is not None:
        assert answer[2] is not None and words in answer[2], answer
    if status != 201:
        changed = {k: (before[k], after[k]) for k in before} if before and after else {}
        assert before == after, {k: v for k, v in changed.items() if v[0] != v[1]}
    elif rev_keys:
        assert before != after  # an admitted turn-in reaches the revision's readers


# ============================================================================
# 2. The order of an approval and a turn-in, one at a time and at once
# ============================================================================


async def _answered_status(w: World, who: str) -> str:
    rows = await _run(
        w.driver, "MATCH (e:Entity {uid: $u}) RETURN e.status AS s", u=w.entries[f"{who}/v1"]
    )
    return str(rows[0]["s"])


async def test_an_approval_then_a_turn_in_refuses_the_turn_in(world: World) -> None:
    w = world
    approved = await _approve(w, "oa/v1")
    assert "Submission approved." in approved.text, approved.text[:300]
    refused = await _upload(w, "oa", w.revisions["oa"], "oa/after")
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "BUSINESS_REVISION_CLOSED"
    assert refused.json()["message"] == REVISION_CLOSED_FOR_STUDENT


async def test_a_turn_in_asking_review_then_an_approval_refuses_the_approval(world: World) -> None:
    w = world
    await _hand_in(w, "ob", w.revisions["ob"], "ob/R")
    refused = await _approve(w, "ob/v1")
    assert "A newer version of this work has been handed in" in html_lib.unescape(refused.text)
    assert await _answered_status(w, "ob") == "revision_requested"


async def test_a_turn_in_asking_no_one_then_an_approval_both_land(world: World) -> None:
    w = world
    await _hand_in(w, "oc", w.revisions["oc"], "oc/R", review=False)
    approved = await _approve(w, "oc/v1")
    assert "Submission approved." in approved.text, approved.text[:300]
    assert await _answered_status(w, "oc") == "completed"


async def test_two_turn_ins_at_once_both_land_with_their_own_revisions(world: World) -> None:
    w = world
    for who in ("r1a", "r1b"):
        rev = w.revisions[who]
        one, two = await asyncio.gather(
            _upload(w, who, rev, f"{who}/x"), _upload(w, who, rev, f"{who}/y")
        )
        assert sorted([one.status_code, two.status_code]) == [201, 201], (one.text, two.text)
        rows = await _run(
            w.driver,
            "MATCH (e:Entity)-[:FULFILLS_REVISED_EXERCISE]->(:Entity {uid: $u}) "
            "RETURN e.turn_in_revision AS n ORDER BY n",
            u=rev,
        )
        assert [r["n"] for r in rows] == [2, 3]


# The approval's refusals once a newer turn-in's feedback request stands: its review-page guard
# (a newer version handed in), and its statement's own (the entry no longer approvable).
APPROVAL_REFUSED = ("A newer version of this work has been handed in", "approvable status")


async def test_an_approval_and_a_turn_in_at_once_leave_one_of_three_outcomes(world: World) -> None:
    """The turn-in is refused (the approval landed first), the approval is refused (the turn-in's
    request landed first), or both land: the tie the turn-in's two statements leave open. Never
    a server error."""
    w = world
    for who in ("r2a", "r2b", "r2c"):
        approved, turned = await asyncio.gather(
            _approve(w, f"{who}/v1"), _upload(w, who, w.revisions[who], f"{who}/x")
        )
        assert approved.status_code < 500 and turned.status_code < 500, (approved.text, turned.text)
        landed = "Submission approved." in approved.text
        answered = await _answered_status(w, who)
        assert answered == ("completed" if landed else "revision_requested"), (
            answered,
            approved.text,
        )
        if turned.status_code == 422:
            assert landed and turned.json()["code"] == "BUSINESS_REVISION_CLOSED"
        else:
            assert turned.status_code == 201, turned.text
        if not landed:
            # refused for the newer turn-in, never a failure drawn as a fragment
            assert any(why in approved.text for why in APPROVAL_REFUSED), approved.text[:300]


# ============================================================================
# 3. What an admitted turn-in costs, and the Submit page's form keeps its words
# ============================================================================


async def test_an_admitted_turn_in_reads_no_refusal_and_a_refused_one_reads_it_once(
    world: World,
) -> None:
    """The refusal's words are read only once the audience step refused a turn-in."""
    w = world
    admitted, sent = await statements_sent_by(lambda: _upload(w, "sc", w.revisions["sc"], "sc/R"))
    assert admitted.status_code == 201, admitted.text
    assert not [s for s, _p in sent if "WHERE refusal IS NOT NULL" in s]
    refused, sent = await statements_sent_by(
        lambda: _upload(w, "ola", w.revisions["ola"], "ola/cost")
    )
    assert refused.status_code == 422 and refused.json()["code"] == "BUSINESS_EXERCISE_REMOVED"
    assert len([s for s, _p in sent if "WHERE refusal IS NOT NULL" in s]) == 1


# ============================================================================
# 4. The claim check on the two paths that are not turn-ins, and on a step listing a revision
# ============================================================================


async def _teachers_task(w: World) -> str:
    return await create(w.clients["T"], "tasks", f"{MARK} a task of hers")


async def test_a_living_note_or_an_upsert_naming_her_own_revision_or_task_is_refused(
    world: World,
) -> None:
    """A vault note and a JSON upsert carry ``fulfills_exercise_uid`` as intent alone; the
    claim check refuses the teacher who sent the revision, and anyone naming an entity they own
    that is no exercise, and nothing is written."""
    w = world
    task = await _teachers_task(w)
    for target in (w.revisions["ned"], task):
        note = await ingest_user_entry(
            data={"pipeline": "knowledge", "title": "her note", "fulfills_exercise_uid": target,
                  "content": f"{MARK} her note"},
            file_path=Path(f"/vault/{MARKS['T']}/note-{target}.md"),
            user_uid=UserUID(UIDS["T"]),
            user_entry_service=w.services.user_entry,
        )  # fmt: skip
        assert note.is_error and note.expect_error().code == CLAIM_REFUSED, note
        uid = UIDGenerator.generate_random_uid("ue")
        upsert = await w.clients["T"].post(
            "/api/user-entries",
            json={"uid": uid, "title": "her upsert", "content": f"{MARK} upsert",
                  "fulfills_exercise_uid": target},
        )  # fmt: skip
        assert upsert.status_code == 403, upsert.text
        assert upsert.json()["code"] == CLAIM_REFUSED
        written = await _run(w.driver, "MATCH (e:Entity {uid: $u}) RETURN count(e) AS n", u=uid)
        assert written[0]["n"] == 0


async def test_a_sync_reports_the_refused_note_and_ingests_the_rest(
    world: World, tmp_path: Path
) -> None:
    """Her personal-vault sync: the two notes the claim check refuses are among the sync's
    errors, each by name in the claim check's words, and counted as failed files; nothing of
    them is written; the note beside them is ingested, and the sync completes."""
    w = world
    task = await _teachers_task(w)
    root = tmp_path / "vault"
    content_root = tmp_path / "content"
    (root / "knowledge").mkdir(parents=True)
    content_root.mkdir()

    def note(name: str, extra: str = "") -> Path:
        path = root / "knowledge" / name
        path.write_text(
            f"---\ntype: user_entry\ntitle: {name}\npipeline: knowledge\n{extra}---\n\n{MARK} {name}\n"
        )
        return path

    note("own-revision.md", f"fulfills_exercise_uid: {w.revisions['ned']}\n")
    note("own-task.md", f"fulfills_exercise_uid: {task}\n")
    beside = note("beside.md")

    backends = build_production_backends(w.driver, Neo4jQueryExecutor(w.driver))
    ingestion = build_ingestion_service(
        driver=w.driver,
        default_user_uid=UserUID(UIDS["T"]),
        ingestion_backend=backends["ingestion_backend"],
        user_entry_service=w.services.user_entry,
    )
    allowlist = build_sync_allowlist(root, content_root=content_root)
    personal = VaultDescriptor(
        kind=VaultKind.PERSONAL,
        root=root,
        owner_uid=UserUID(UIDS["T"]),
        allowlist=allowlist,
        bridge=Mock(),
        supports_task_round_trip=False,
    )
    registry = VaultRegistry(content=None, personal=personal)
    ingestion.vault_registry = registry
    ingestion.sync_allowlist = allowlist
    user_service = Mock()
    user_service.get_user_zone = AsyncMock(return_value=Result.ok(default_zone()))
    reconciler = VaultReconciler(
        registry=registry,
        unified_ingestion=ingestion,
        user_entry_service=w.services.user_entry,
        tasks_service=Mock(),
        user_service=user_service,
    )

    synced = await reconciler.sync(VaultKind.PERSONAL, UserUID(UIDS["T"]))

    assert synced.is_ok, synced
    stats = synced.value
    assert stats.files_failed == 2, stats.errors
    for name in ("own-revision.md", "own-task.md"):
        lines = [line for line in stats.errors if name in line]
        assert len(lines) == 1 and CLAIM_ANSWER[2] in lines[0], stats.errors
    assert not [line for line in stats.ignored if ".md" in line and "own-" in line]
    reported = stats.errors
    rows = await _run(
        w.driver,
        "MATCH (:User {uid: $t})-[:OWNS]->(e:Entity:UserEntry {title: $title}) "
        "RETURN e.fulfills_exercise_uid AS f",
        t=UIDS["T"],
        title=beside.name,
    )
    assert rows == [{"f": None}], (rows, reported)
    refused = await _run(
        w.driver,
        "MATCH (e:Entity:UserEntry) WHERE e.user_uid = $t AND e.title IN $titles "
        "RETURN count(e) AS n",
        t=UIDS["T"],
        titles=["own-revision.md", "own-task.md"],
    )
    assert refused[0]["n"] == 0


async def test_a_step_that_lists_a_revision_is_no_claim_on_it(world: World) -> None:
    """Only the student a revision names answers it: a learner in progress on a step whose
    content-vault file lists the revision among its exercises is refused like anyone else, and
    nothing is written."""
    w = world
    stray, revision = f"ps.{MARK}.stray", w.revisions["ada"]
    step_file = w.vault / f"{stray}.md"
    step_file.write_text(
        f"---\ntype: ps\nuid: {stray}\ntitle: {stray}\nexercise_uids:\n  - {revision}\n"
        "---\nA lesson.\n"
    )
    touch_forward(step_file)
    await sync_vault(w.driver, w.vault)
    listed = await _run(
        w.driver,
        "MATCH (:Entity {uid: $s})-[:HAS_EXERCISE]->(:Entity {uid: $r}) RETURN count(*) AS n",
        s=stray,
        r=revision,
    )
    assert listed[0]["n"] == 1  # the sync wrote the listing
    started = await w.clients["ben"].post(
        f"/explore/ps/{stray}/progress", data={"state": "learning", "review": "false"}
    )
    assert started.status_code == 200, started.text[:300]

    for review in (True, False):
        sent = await _upload(w, "ben", revision, f"ben/stray-{review}", review=review)
        assert sent.status_code == 403, sent.text
        assert sent.json()["code"] == CLAIM_REFUSED
    answers = await _run(
        w.driver,
        "MATCH (e:Entity)-[:FULFILLS_REVISED_EXERCISE]->(:Entity {uid: $r}) "
        "WHERE e.user_uid = $ben RETURN count(e) AS n",
        r=revision,
        ben=UIDS["ben"],
    )
    assert answers[0]["n"] == 0
