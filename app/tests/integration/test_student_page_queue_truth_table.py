"""The student's page reads the review queue's rows for the entries its own list holds
====================================================================================

The teacher's page for one student lists the student's ``teacher_review`` entries that ask her
(``get_student_entries_for_teacher``), then buckets them by two reads of the review queue's rows
for those entries: Needs Review (the reviewable statuses) and Revision Requested
(``revision_requested``, an entry kept only while the revision answering it is still to do).
Both reads take the entry uids the list returned and keep only the entries the student owns
that ask this teacher; from there they are the queue's own rule text, the one tail the queue
page composes too, so the two surfaces answer one rule.

The world is the shared exercise world (cases C01 to C23, ``_exercise_world_rig``) with every
learner in T's classroom, and Sam, Fay and Ida in T2's, plus one learner per state the world
does not write, each through the doors:

- Fay: a request to T on EX1, then a newer copy asking only T2 (a sibling T cannot see);
- Gus: one request filed with two of T's groups;
- Hal: a request filed with a group T then deactivated;
- Ida: a request to T, and an entry asking only T2 that is shared with T's classroom
  (``SHARED_WITH_GROUP``) and with T (``SHARES_WITH``);
- Jon: two requests on EX4, then EX4 removed from the content vault (its edges gone with it:
  the older superseded by ``created_at``);
- Lou: a request to T on EX1, a revision from T, then a later version of EX1 that asks no one
  (``pipeline`` none);
- Rex (C21): his vault note retitled and flipped to ``submitted`` again (the note lineage).

Each table holds, per teacher and student, the rows each of the two reads returns, in order,
and the three buckets the page draws; the queue's own rows sit beside them. The tables hold on
the source before these reads took the list's uids and on this one. Then the read is given what
no page sends it: uids of another student's entry, of an entry asking only another teacher, of
no node; the student's own uids under another student; one uid twice; none at all.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio

from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_revision_standing,
)
from core.models.enums.entity_enums import EntityStatus
from core.models.enums.learning_enums import RevisionBasis
from core.models.search_request import REVISION_STATE_TURNED_IN
from tests.helpers.statement_cost import statements_sent_by
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._exercise_world_rig import Cast, World, exercise_world, run
from tests.integration._revision_rig import send_revision

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [NEEDS_THE_APP]

MARK = "zzstudentqueuetruth"
CAST = Cast(
    MARK,
    extra={"S20": "Fay", "S21": "Gus", "S22": "Hal", "S23": "Ida", "S24": "Jon", "S26": "Lou"},
)
UIDS = CAST.uids
WAITING = EntityStatus.REVISION_REQUESTED.value
T2_CLASS = ("S1", "S20", "S23")

#: (teacher, student) pages the tables read: every learner in T's classroom, and T2's three
PAGES: tuple[tuple[str, str], ...] = (
    *(("T", learner) for learner in CAST.learners),
    *(("T2", learner) for learner in T2_CLASS),
)

#: (needs review, waiting, pending, revision, completed): entry names, each in its order
type PageRows = tuple[
    tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]
]

#: (teacher, student) -> the page's rows
PAGE_ROWS: dict[tuple[str, str], PageRows] = {
    ("T", "S1"): ((), ("S1/R5",), (), ("S1/R5",), ("S1/R1", "S1/EX1")),  # superseded by revision; R13 to do
    ("T", "S2"): ((), ("S2/EX1",), (), ("S2/EX1",), ()),
    ("T", "S3"): ((), (), (), (), ("S3/EX1",)),
    ("T", "S4"): (("S4/EX1-again",), (), ("S4/EX1-again",), (), ("S4/EX1",)),  # superseded by revision
    ("T", "S5"): ((), (), (), (), ("S5/EX1-again", "S5/EX1")),
    ("T", "S6"): (("S6/R9",), (), ("S6/R9",), (), ("S6/EX1",)),
    ("T", "S7"): ((), (), (), (), ("S7/EX1",)),
    ("T", "S8"): ((), (), (), (), ()),  # his one turn-in deleted
    ("T", "S9"): ((), ("S9/EX3",), (), ("S9/EX3",), ()),  # EX3 removed from the vault: the snapshot
    ("T", "S10"): ((), (), (), (), ()),
    ("T", "S11"): ((), (), (), (), ()),
    ("T", "S12"): (("S12/EX1",), (), ("S12/EX1",), (), ()),
    ("T", "S13"): (("S13/EX1",), (), ("S13/EX1",), (), ()),
    ("T", "S14"): ((), (), (), (), ("S14/EX1",)),
    ("T", "S15"): ((), ("S15/EX1",), (), ("S15/EX1",), ()),
    ("T", "S16"): ((), (), (), (), ()),  # no pipeline
    ("T", "S17"): (("S17/EX1",), (), ("S17/EX1",), (), ()),
    ("T", "S18"): (("S18/copy-2",), (), ("S18/copy-2",), (), ("S18/copy",)),  # the note lineage
    ("T", "S19"): ((), ("S19/EX1",), (), ("S19/EX1",), ()),
    ("T", "S20"): (("S20/EX1",), (), ("S20/EX1",), (), ()),  # her newer copy asks only T2
    ("T", "S21"): (("S21/EX1",), (), ("S21/EX1",), (), ()),  # filed with two of T's groups, one row
    ("T", "S22"): ((), (), (), (), ()),  # filed with a group T deactivated
    ("T", "S23"): (("S23/EX1",), (), ("S23/EX1",), (), ()),  # her entry shared with T and T's classroom asks only T2
    ("T", "S24"): (("S24/EX4-again",), (), ("S24/EX4-again",), (), ("S24/EX4",)),  # EX4 removed: superseded by created_at
    ("T", "S26"): ((), (), (), (), ("S26/EX1",)),  # a later version that asks no one: RL turned in
    ("T2", "S1"): ((), ("S1/EX2",), (), ("S1/EX2",), ()),
    ("T2", "S20"): (("S20/EX1-to-T2",), (), ("S20/EX1-to-T2",), (), ()),  # her older copy asks only T
    ("T2", "S23"): (("S23/EX2-shared",), (), ("S23/EX2-shared",), (), ()),
}  # fmt: skip

#: teacher -> (needs review, waiting): the queue's rows, in order
QUEUE_ROWS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "T": (
        ("S18/copy-2", "S24/EX4-again", "S23/EX1", "S21/EX1", "S20/EX1", "S17/EX1", "S6/R9", "S4/EX1-again", "S13/EX1", "S12/EX1"),
        ("S1/R5", "S19/EX1", "S15/EX1", "S9/EX3", "S2/EX1"),
    ),
    "T2": (
        ("S23/EX2-shared", "S20/EX1-to-T2", "S2/R4"),
        ("S1/EX2",),
    ),
}  # fmt: skip


async def _post(w: World, who: str, target: str, name: str, audience: list[str] | None) -> str:
    """The upload door: ``target``, and a request to ``audience`` (``None``: no pipeline)."""
    data: dict[str, str | list[str]] = {"fulfills_exercise_uid": target}
    if audience is not None:
        data |= {"pipeline": "teacher_review", "audience": audience}
    sent = await w.clients[who].post(
        "/api/user-entries/upload",
        files={"file": (f"{name.replace('/', '-')}.md", f"{MARK} {name}".encode(), "text/markdown")},
        data=data,
    )  # fmt: skip
    assert sent.status_code == 201, sent.text
    w.entries[name] = str(sent.json()["user_entry"]["uid"])
    return w.entries[name]


async def _group(w: World, owner: str, name: str, members: tuple[str, ...]) -> str:
    created = await w.clients[owner].post("/api/groups/create", json={"name": f"{MARK} {name}"})
    assert created.status_code == 201, created.text
    group = str(created.json()["uid"])
    for who in members:
        added = await w.clients[owner].post(
            f"/api/groups/{group}/members/add", json={"user_uid": UIDS[who]}
        )
        assert added.status_code == 200, added.text
    return group


async def _states(w: World) -> None:
    """The states the exercise world does not write, each on its own learner."""
    await w.add_ex4()
    ex1, ex2, ex4 = CAST.ex1, CAST.ex2, CAST.ex4
    classroom = await _group(w, "T", "class", CAST.learners)
    t2_class = await _group(w, "T2", "class two", T2_CLASS)
    club = await _group(w, "T", "club", ("S21",))
    old = await _group(w, "T", "old class", ("S22",))
    # Fay: T on EX1, then a newer copy that asks only T2
    await _post(w, "S20", ex1, "S20/EX1", ["teachers"])
    await asyncio.sleep(0.05)
    await _post(w, "S20", ex1, "S20/EX1-to-T2", [f"teacher:{t2_class}"])
    # Gus: one request filed with two of T's groups
    await _post(w, "S21", ex1, "S21/EX1", [f"teacher:{classroom}", f"teacher:{club}"])
    # Hal: a request filed with a group T then deactivated
    await _post(w, "S22", ex1, "S22/EX1", [f"teacher:{old}"])
    closed = await w.clients["T"].post(
        "/api/groups/update", params={"uid": old}, json={"is_active": False}
    )
    assert closed.status_code == 200, closed.text
    # Ida: a request to T, and an entry asking only T2, shared with T's classroom and with T
    await _post(w, "S23", ex1, "S23/EX1", ["teachers"])
    await _post(
        w, "S23", ex2, "S23/EX2-shared",
        [f"teacher:{t2_class}", f"group:{classroom}", f"user:{UIDS['T']}"],
    )  # fmt: skip
    # Jon: two requests on EX4, then EX4 removed from the content vault
    await _post(w, "S24", ex4, "S24/EX4", ["teachers"])
    await asyncio.sleep(0.05)
    await _post(w, "S24", ex4, "S24/EX4-again", ["teachers"])
    await w.remove_ex4()
    # Lou: a request, a revision, then a later version that asks no one
    await _post(w, "S26", ex1, "S26/EX1", ["teachers"])
    w.revisions["RL"] = await send_revision(
        w.driver, w.clients["T"], w.entries["S26/EX1"], f"{MARK} RL"
    )
    await _post(w, "S26", ex1, "S26/EX1-later", None)
    # Rex: his vault note flipped to submitted a second time
    rows = await run(
        w.driver,
        "MATCH (c:Entity {uid: $uid}) RETURN c.submitted_from_uid AS note",
        uid=w.entries["S18/copy"],
    )
    await asyncio.sleep(0.05)
    again = await w.draft(
        "S18", ex1, "rex retitled", status="submitted", prior_uid=str(rows[0]["note"])
    )
    assert again["submitted_copy_uid"], again
    w.entries["S18/copy-2"] = str(again["submitted_copy_uid"])


async def _the_states_are_written(w: World) -> None:
    """The control for the states: each edge the tables rest on is in the graph."""
    rows = await run(
        w.driver,
        """
        MATCH (e:Entity:UserEntry) WHERE e.uid IN $uids
        RETURN e.uid AS uid,
               COUNT { (e)-[:SUBMITTED_TO_GROUP]->() } AS groups,
               COUNT { (e)-[:SHARED_WITH_GROUP]->() } AS shared_groups,
               COUNT { (:User {uid: $t})-[:SHARES_WITH]->(e) } AS shared_with_t,
               COUNT { (e)-[:FULFILLS_EXERCISE]->() } AS edges
        """,
        uids=[
            w.entries[name] for name in ("S21/EX1", "S23/EX2-shared", "S24/EX4", "S24/EX4-again")
        ],
        t=UIDS["T"],
    )
    by = {_names(w)[row["uid"]]: row for row in rows}
    assert by["S21/EX1"]["groups"] == 2, by
    assert by["S23/EX2-shared"]["shared_groups"] == 1, by
    assert by["S23/EX2-shared"]["shared_with_t"] == 1, by
    assert by["S24/EX4"]["edges"] == by["S24/EX4-again"]["edges"] == 0, by


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(
    skuel_app: FastHTMLApp, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[World]:
    async with exercise_world(skuel_app, tmp_path_factory, CAST) as w:
        await _states(w)
        await _the_states_are_written(w)
        yield w


def _names(w: World) -> dict[str, str]:
    return {uid: name for name, uid in w.entries.items()}


def _named(w: World, uids: list[str]) -> tuple[str, ...]:
    names = _names(w)
    return tuple(names.get(uid, uid) for uid in uids)


async def scoped(
    w: World, teacher: str, student: str, uids: list[str], status: str | None
) -> list[str]:
    """One read of the queue's rows for the named entries: the rows' entry uids, in order."""
    read = await w.services.teacher_review.get_review_queue_for_student_entries(
        UIDS[teacher], UIDS[student], uids, status_filter=status
    )
    assert read.is_ok, read
    return [str(item["submission_uid"]) for item in read.value]


async def page_rows(w: World, teacher: str, student: str) -> PageRows:
    listed = await w.services.teacher_review.get_student_submissions(UIDS[teacher], UIDS[student])
    assert listed.is_ok, listed
    uids = [str(item["uid"]) for item in listed.value]
    needs = await scoped(w, teacher, student, uids, None)
    waiting = await scoped(w, teacher, student, uids, WAITING)
    bucketed = await w.services.teacher_orchestrator.get_bucketed_student_submissions(
        UIDS[teacher], UIDS[student]
    )
    assert bucketed.is_ok, bucketed
    pending, revision, completed, _ = bucketed.value
    return (
        _named(w, needs),
        _named(w, waiting),
        _named(w, [str(item["uid"]) for item in pending]),
        _named(w, [str(item["uid"]) for item in revision]),
        _named(w, [str(item["uid"]) for item in completed]),
    )


async def queue_rows(w: World, teacher: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    views = []
    for status in (None, WAITING):
        read = await w.services.teacher_review.get_review_queue(UIDS[teacher], status_filter=status)
        assert read.is_ok, read
        views.append(_named(w, [str(item["submission_uid"]) for item in read.value]))
    return views[0], views[1]


@dataclass
class Read:
    pages: dict[tuple[str, str], PageRows]
    queues: dict[str, tuple[tuple[str, ...], tuple[str, ...]]]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def read(world: World) -> Read:
    return Read(
        pages={page: await page_rows(world, *page) for page in PAGES},
        queues={teacher: await queue_rows(world, teacher) for teacher in ("T", "T2")},
    )


@pytest.mark.parametrize("page", PAGES, ids=[f"{t}-{s}" for t, s in PAGES])
def test_the_page_reads_its_rows_and_buckets(read: Read, page: tuple[str, str]) -> None:
    """Each read's rows in order, and the three buckets the page draws."""
    assert read.pages[page] == PAGE_ROWS[page], read.pages[page]


@pytest.mark.parametrize("teacher", ["T", "T2"])
def test_the_queue_reads_its_rows(read: Read, teacher: str) -> None:
    """The queue's rows in both views, in order."""
    assert read.queues[teacher] == QUEUE_ROWS[teacher], read.queues[teacher]


@pytest.mark.asyncio(loop_scope="session")
async def test_a_later_version_asking_no_one_turns_the_revision_in(world: World) -> None:
    """Why Lou's row is in neither Waiting read: the Waiting rule keeps a revision-requested
    entry only while the revision answering it is still to do (``build_revision_state``), and a
    later version of the exercise handed in after the revision turns it in, whatever reviewer,
    if any, the later version asks — here none (``pipeline`` none)."""
    rows = await run(
        world.driver,
        f"MATCH (answer:Entity {{uid: $uid}}) RETURN {build_revision_standing('answer')} AS standing",
        uid=world.revisions["RL"],
    )

    assert rows[0]["standing"] == {
        "state": REVISION_STATE_TURNED_IN,
        "basis": RevisionBasis.LATER_VERSION.value,
        "entry_uid": world.entries["S26/EX1-later"],
    }, rows


# ------------------------------------------------------------------ what no page sends


type Asked = Callable[[World], Awaitable[tuple[str, ...]]]


def _ask(teacher: str, student: str, names: list[str], status: str | None) -> Asked:
    async def asked(w: World) -> tuple[str, ...]:
        uids = [w.entries.get(name, name) for name in names]
        return _named(w, await scoped(w, teacher, student, uids, status))

    return asked


#: a read given what no page sends it, and the rows it answers; each beside its control
HOSTILE: dict[str, tuple[Asked, tuple[str, ...]]] = {
    "another student's entry that asks her": (_ask("T", "S1", ["S12/EX1"], None), ()),
    "  the control: that student's own page": (_ask("T", "S12", ["S12/EX1"], None), ("S12/EX1",)),
    "his entry that asks only another teacher": (_ask("T", "S1", ["S1/EX2"], WAITING), ()),
    "  the control: that teacher": (_ask("T2", "S1", ["S1/EX2"], WAITING), ("S1/EX2",)),
    "a uid no node holds": (_ask("T", "S1", ["ue_0000000000000000"], None), ()),
    "his entry asked of a student who does not own it": (_ask("T", "S2", ["S1/R5"], WAITING), ()),
    "  the control: the owner": (_ask("T", "S1", ["S1/R5"], WAITING), ("S1/R5",)),
    "one uid twice": (_ask("T", "S1", ["S1/R5", "S1/R5"], WAITING), ("S1/R5",)),
}


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("case", list(HOSTILE))
async def test_the_read_keeps_only_his_entries_that_ask_her(world: World, case: str) -> None:
    asked, expected = HOSTILE[case]

    assert await asked(world) == expected


@pytest.mark.asyncio(loop_scope="session")
async def test_one_uid_twice_is_sent_once(world: World) -> None:
    uid = world.entries["S1/R5"]
    _, sent = await statements_sent_by(
        partial(
            world.services.teacher_review.get_review_queue_for_student_entries,
            UIDS["T"], UIDS["S1"], [uid, uid], status_filter=WAITING,
        )
    )  # fmt: skip

    ((_, parameters),) = sent
    assert parameters["entry_uids"] == [uid], parameters


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("status", [None, WAITING])
async def test_no_uid_sends_no_statement(
    world: World, monkeypatch: pytest.MonkeyPatch, status: str | None
) -> None:
    backend = world.services.teacher_review.user_entry_backend
    original = backend.execute_query
    sent: list[str] = []

    # boundary: the backend's own parameter and row types, forwarded verbatim
    async def execute_query(query: str, params: dict[str, Any] | None = None) -> Any:
        sent.append(query)
        return await original(query, params)

    monkeypatch.setattr(backend, "execute_query", execute_query)
    read = await world.services.teacher_review.get_review_queue_for_student_entries(
        UIDS["T"], UIDS["S1"], [], status_filter=status
    )

    assert read.is_ok and read.value == [], read
    assert sent == []
