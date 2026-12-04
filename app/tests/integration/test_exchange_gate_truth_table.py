"""Who the exchange gate admits, pair by pair
==========================================

A teacher opens a student's exchange thread when the student is in her classroom (a member of
an active group she owns) or has filed a feedback request with her directly
(``SUBMITTED_TO_TEACHER``, ADR-088 §9), and never her own (``exchange_authority``). Two reads
ask it: the gate's own read, which the exchange door sends before it opens a student's thread
for a teacher (``verify_teacher_exchange_authority``), and the revision's standing, whose
``teacher_exchange`` also asks that an entry in the revision's exchange asks the teacher, and
which decides whether the revision page links the teacher to the thread.

The tables below are every pair of the shared exercise world (``_exercise_world_rig``) the
gate's conditions tell apart, plus the states the world lacks, written through the app's own
doors:

- T's classroom (an active group) holds Sam, Kim (who has handed nothing in) and T herself;
  Fay and Gus filed with that group only, took a revision each, and left it; Gus then filed
  another exercise of T's with her directly;
- T's second group holds Pia (who filed with T directly) and was then deactivated, and her
  third held Hal (who filed with it only and took a revision) until it was deactivated too;
- T2's classroom holds Kai, who filed with T only;
- T3 is a teacher no one filed with and no group of whose anyone is in.

Each condition the gate reads appears in a pair it admits and in a pair it refuses, except the
three that refuse by themselves (the teacher herself, a stranger teacher, a revision whose
entry is gone), each seeded with every other condition it can hold.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

from tests.helpers.seed_uids import seed_user_uid
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run
from tests.integration._revision_rig import send_revision

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [NEEDS_THE_APP]

MARK = "zzexchangetruth"
CAST = Cast(MARK, extra={"S20": "Fay", "S21": "Gus", "S22": "Hal"})
#: another exercise T teaches, on the same step
EX4 = CAST.ex4
#: a teacher no student filed with and no group of whose anyone is in
STRANGER = seed_user_uid(f"{MARK}t3")

#: (teacher, student) -> whether the gate's own read admits the teacher to the student's thread
GATE: dict[tuple[str, str], bool] = {
    ("T", "S1"): True,  # Sam: in her classroom, and filed with her directly
    ("T", "S2"): True,  # Lee: filed with her directly, in no classroom
    ("T", "S3"): True,  # Ana: filed with her directly, the revision closed
    ("T", "S17"): True,  # Pia: in her deactivated group, and filed with her directly
    ("T", "S22"): False,  # Hal: in her deactivated group, filed with that group only
    ("T", "S20"): False,  # Fay: left her group, filed with that group only
    ("T", "S21"): True,  # Gus: left her group, then filed another of her exercises directly
    ("T", "X"): True,  # Kim: in her classroom, and has handed nothing in
    ("T", "S10"): False,  # Zed: has handed nothing in, in no classroom
    ("T", "T"): False,  # T herself: in her own classroom
    ("T2", "S2"): True,  # Lee: filed with T2 directly
    ("T2", "S3"): False,  # Ana: filed with another teacher only
    ("T2", "S12"): True,  # Kai: filed with another teacher only, in T2's classroom
    ("T2", "S1"): True,  # Sam: filed with T2 directly, in another teacher's classroom
    ("T3", "S1"): False,  # a stranger teacher, about a student every other teacher may open
}

#: revision -> its standing's ``teacher_exchange`` (its owner, its addressee)
STANDING: dict[str, bool] = {
    "R1": True,  # T, Sam: her classroom, an entry filed with her directly
    "R2": True,  # T, Lee: an entry filed with her directly
    "R3": True,  # T2, Sam: an entry filed with T2 directly, Sam in T's classroom
    "R4": True,  # T2, Lee
    "R6": True,  # T, Ana: closed
    "RP": True,  # T, Pia: her deactivated group, an entry filed with her directly
    "RH": False,  # T, Hal: the group the entry was filed with deactivated
    "RF": False,  # T, Fay: left the group the entry was filed with
    "RG": True,  # T, Gus: left that group, filed with her directly on another exercise
    "R12": False,  # T, Eva: the entry the revision answers deleted, the only one in its exchange
}


async def _group(w: World, owner: str, name: str, members: tuple[str, ...]) -> str:
    created = await w.clients[owner].post("/api/groups/create", json={"name": f"{MARK} {name}"})
    assert created.status_code == 201, created.text
    group = str(created.json()["uid"])
    for member in members:
        added = await w.clients[owner].post(
            f"/api/groups/{group}/members/add", json={"user_uid": CAST.uids[member]}
        )
        assert added.status_code == 200, added.text
    return group


async def _leave(w: World, owner: str, group: str, member: str) -> None:
    removed = await w.clients[owner].post(
        f"/api/groups/{group}/members/remove", json={"user_uid": CAST.uids[member]}
    )
    assert removed.status_code == 200, removed.text


async def _deactivate(w: World, owner: str, group: str) -> None:
    updated = await w.clients[owner].post(
        "/api/groups/update", params={"uid": group}, json={"is_active": False}
    )
    assert updated.status_code == 200, updated.text


async def _file_with_group(w: World, who: str, exercise: str, name: str, group: str) -> str:
    """The upload door with one group as the audience: a feedback request to it alone."""
    sent = await w.clients[who].post(
        "/api/user-entries/upload",
        files={"file": (f"{name.replace('/', '-')}.md", f"{MARK} {name}".encode(), "text/markdown")},
        data={"fulfills_exercise_uid": exercise, "pipeline": "teacher_review",
              "audience": f"teacher:{group}", "about_path_step_uid": CAST.step},
    )  # fmt: skip
    assert sent.status_code == 201, sent.text
    w.entries[name] = str(sent.json()["user_entry"]["uid"])
    return w.entries[name]


async def _filed(w: World, who: str) -> list[dict[str, object]]:
    """Where each of ``who``'s entries is filed: with whom directly, and with which groups."""
    return await run(
        w.driver,
        """
        MATCH (:User {uid: $uid})-[:OWNS]->(e:Entity:UserEntry)
        RETURN e.uid AS uid,
               [(e)-[:SUBMITTED_TO_TEACHER]->(t:User) | t.uid] AS teachers,
               [(e)-[:SUBMITTED_TO_GROUP]->(g:Group) | g.uid] AS groups
        """,
        uid=CAST.uids[who],
    )


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        await run(
            w.driver,
            "MERGE (u:User {uid: $uid}) SET u.title = $uid, u.display_name = 'Ms Stranger', "
            "u.role = 'teacher'",
            uid=STRANGER,
        )
        groups: list[str] = []
        try:
            await w.add_ex4()
            classroom = await _group(w, "T", "class", ("S1", "X", "T", "S20", "S21"))
            groups.append(classroom)
            older = await _group(w, "T", "older", ("S17",))
            groups.append(older)
            hal = await _group(w, "T", "hal", ("S22",))
            groups.append(hal)
            groups.append(await _group(w, "T2", "class", ("S12",)))
            e, r, c = w.entries, w.revisions, w.clients
            # Fay and Gus file with the classroom only, take a revision each, and leave
            await _file_with_group(w, "S20", CAST.ex1, "S20/EX1", classroom)
            await _file_with_group(w, "S21", CAST.ex1, "S21/EX1", classroom)
            await _file_with_group(w, "S22", CAST.ex1, "S22/EX1", hal)
            r["RF"] = await send_revision(w.driver, c["T"], e["S20/EX1"], f"{MARK} RF")
            r["RG"] = await send_revision(w.driver, c["T"], e["S21/EX1"], f"{MARK} RG")
            r["RH"] = await send_revision(w.driver, c["T"], e["S22/EX1"], f"{MARK} RH")
            r["RP"] = await send_revision(w.driver, c["T"], e["S17/EX1"], f"{MARK} RP")
            await _leave(w, "T", classroom, "S20")
            await _leave(w, "T", classroom, "S21")
            # Gus, out of every group, files another of T's exercises: with her directly
            await w.hand_in("S21", EX4, "S21/EX4", from_step=True)
            await _deactivate(w, "T", older)
            await _deactivate(w, "T", hal)
            yield w
        finally:
            await run(w.driver, "MATCH (g:Group) WHERE g.uid IN $uids DETACH DELETE g", uids=groups)
            await run(w.driver, "MATCH (u:User {uid: $uid}) DETACH DELETE u", uid=STRANGER)


def _uid(who: str) -> str:
    return STRANGER if who == "T3" else CAST.uids[who]


@pytest.mark.asyncio(loop_scope="session")
async def test_the_world_holds_the_states_the_tables_name(world: World) -> None:
    """The seeding did what the tables say: who filed where, and which groups are active."""
    w, u = world, CAST.uids
    for who in ("S20", "S22"):
        (filed,) = await _filed(w, who)
        assert filed["teachers"] == [] and len(filed["groups"]) == 1, (who, filed)
    gus = {str(row["uid"]): row for row in await _filed(w, "S21")}
    assert gus[w.entries["S21/EX1"]]["teachers"] == [], gus
    assert gus[w.entries["S21/EX4"]]["teachers"] == [u["T"]], gus
    membership = await run(
        w.driver,
        """
        MATCH (s:User)-[:MEMBER_OF]->(g:Group)<-[:OWNS]-(t:User)
        WHERE s.uid IN $uids
        RETURN s.uid AS student, t.uid AS teacher, g.is_active AS active
        """,
        uids=[u[who] for who in ("S1", "X", "T", "S17", "S22", "S12", "S20", "S21")],
    )
    names = {uid: who for who, uid in u.items()}
    held = sorted(
        (names[str(m["student"])], names[str(m["teacher"])], m["active"]) for m in membership
    )
    assert held == sorted([
        ("S1", "T", True), ("X", "T", True), ("T", "T", True), ("S17", "T", False),
        ("S22", "T", False), ("S12", "T2", True),
    ]), held  # fmt: skip


@pytest.mark.asyncio(loop_scope="session")
async def test_the_gates_own_read_admits_exactly_the_tables_pairs(world: World) -> None:
    backend = world.services.user_entry.backend
    verdicts: dict[tuple[str, str], bool] = {}
    for teacher, student in GATE:
        read = await backend.verify_teacher_exchange_authority(_uid(teacher), _uid(student))
        assert read.is_ok, read
        verdicts[(teacher, student)] = bool(read.value)

    assert verdicts == GATE


@pytest.mark.asyncio(loop_scope="session")
async def test_the_standing_links_the_teacher_to_exactly_the_tables_threads(world: World) -> None:
    backend = world.services.revised_exercises.backend
    verdicts: dict[str, bool] = {}
    for revision in STANDING:
        standing = await backend.get_revision_standing(world.revisions[revision])
        assert standing.is_ok and standing.value is not None, (revision, standing)
        verdicts[revision] = standing.value["teacher_exchange"]

    assert verdicts == STANDING


def test_each_condition_is_told_apart() -> None:
    """The tables' own control: every condition the comments name holds in a pair the gate
    admits and in one it refuses, but for the three that refuse by themselves. A request filed
    with her directly is in no pair she is refused: only she could hold it while refused, and
    no door files a teacher's work with herself."""
    admitted = {pair for pair, admits in GATE.items() if admits}
    refused = set(GATE) - admitted
    conditions = {
        "in her classroom": ({("T", "S1"), ("T", "X")}, {("T", "T")}),
        "in a deactivated group of hers": ({("T", "S17")}, {("T", "S22")}),
        "left her group": ({("T", "S21")}, {("T", "S20")}),
        "filed with her directly": ({("T", "S2"), ("T2", "S2")}, set()),
        "filed with another teacher only": ({("T2", "S12")}, {("T2", "S3")}),
        "has handed nothing in": ({("T", "X")}, {("T", "S10")}),
    }
    for name, (yes, no) in conditions.items():
        assert yes <= admitted and no <= refused, name
    assert {("T", "T"), ("T3", "S1")} <= refused
    assert {name for name, link in STANDING.items() if link} >= {"R1", "RP", "RG"}
    assert {name for name, link in STANDING.items() if not link} >= {"RH", "RF", "R12"}
