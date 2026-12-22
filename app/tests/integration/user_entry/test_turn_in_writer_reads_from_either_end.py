"""
The turn-in writer mints the same revision whichever end it reads the prior turn-ins from.

``create_with_exercise_link`` reads the owner's prior turn-ins on the root exercise from
whichever end holds fewer edges (``learner_turn_ins_subquery``): her owned nodes while she
owns no more nodes than the root holds turn-ins (every learner's), else the root's turn-ins.
Each case below runs in three regimes: the writing learner owns FEWER nodes than the root
holds turn-ins, EXACTLY AS MANY, and MORE. The regime is set with nodes the writer does not
read as priors: another learner's turn-ins on the root, and entries of the writer's own that
hand nothing in. In every regime the revision is one more than the highest of the owner's
priors on the root (an edge's revision, else the entry's snapshot). It counts nothing another
learner handed in, and no entry whose edge is gone. Six turn-ins of one learner sent at once,
in each regime, take six numbers.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime
from itertools import count

import pytest
from neo4j import AsyncDriver

from adapters.persistence.neo4j.backends.user_entry_backend import UserEntryBackend
from core.models.enums.entity_enums import EntityType
from core.models.enums.pipeline import Pipeline
from core.models.user_entry.user_entry import UserEntry
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

LEARNER = seed_user_uid("either_end_learner")
OTHER = seed_user_uid("either_end_other")
FILLER = seed_user_uid("either_end_filler")
TEACHER = seed_user_uid("either_end_teacher")
ROOT = "ex.either-end.root"
REVISION = "re.either-end-revision"
WHO = {"L": LEARNER, "O": OTHER}
REGIMES = ("fewer", "equal", "more")


@dataclass(frozen=True)
class Case:
    """The turn-ins on the root before the write, in order: ``L`` or ``O`` hands in the root;
    ``L:unrevised`` hands it in, then its edge loses its revision and its snapshot reads 4;
    ``L:unlinked`` hands it in, then its edge is deleted and its snapshot reads 4;
    ``delete:N`` deletes the Nth of them. Then ``writer`` hands in ``target``; ``revision``
    is the number the write mints."""

    priors: tuple[str, ...]
    writer: str
    target: str
    revision: int


CASES: dict[str, Case] = {
    "a first turn-in": Case((), "L", ROOT, 1),
    "a second turn-in": Case(("L",), "L", ROOT, 2),
    "a turn-in on a revision counts on its root": Case(("L",), "L", REVISION, 2),
    "another learner's turn-ins are not hers": Case(("O", "O", "O", "L"), "L", ROOT, 2),
    "hers are not another learner's": Case(("O", "L", "L", "L"), "O", ROOT, 2),
    "an edge without a revision counts by its snapshot": Case(("L", "L:unrevised"), "L", ROOT, 5),
    "an entry whose edge is gone does not count": Case(("L", "L:unlinked"), "L", ROOT, 2),
    "a deleted turn-in leaves a gap": Case(("L", "L", "L", "delete:2"), "L", ROOT, 4),
}


@pytest.fixture
async def root_and_revision(neo4j_driver: AsyncDriver, clean_neo4j: None) -> None:
    async with neo4j_driver.session() as session:
        result = await session.run(
            """
            UNWIND $users AS uid
            MERGE (u:User {uid: uid}) ON CREATE SET u.title = uid
            WITH count(u) AS users
            CREATE (root:Entity:Exercise {uid: $root, entity_type: 'exercise', title: 'Root', created_at: datetime(), updated_at: datetime()})
            CREATE (re:Entity:RevisedExercise {uid: $revision, entity_type: 'revised_exercise',
                                               title: 'Revision 1', student_uid: $learner,
                                               original_exercise_uid: $root, user_uid: $teacher, created_at: datetime(), updated_at: datetime()})
            CREATE (re)-[:REVISES_EXERCISE]->(root)
            RETURN users
            """,
            users=[LEARNER, OTHER, FILLER, TEACHER],
            learner=LEARNER,
            teacher=TEACHER,
            root=ROOT,
            revision=REVISION,
        )
        seeded = await result.single()
        assert seeded is not None and seeded["users"] == 4


_UIDS = count(1)


def _entry(owner: str) -> UserEntry:
    now = datetime.now()
    return UserEntry(
        uid=f"ue.either-end-{next(_UIDS)}",
        title="",
        entity_type=EntityType.USER_ENTRY,
        user_uid=owner,
        created_by=owner,
        pipeline=Pipeline.TEACHER_REVIEW,
        created_at=now,
        updated_at=now,
    )


async def _run(driver: AsyncDriver, cypher: str, **params: object) -> list[dict[str, object]]:
    async with driver.session() as session:
        return [dict(row) for row in await (await session.run(cypher, params)).data()]


async def _degrees(driver: AsyncDriver, owner: str) -> tuple[int, int]:
    """What ``owner`` owns, and what the root holds."""
    (row,) = await _run(
        driver,
        """
        MATCH (u:User {uid: $owner}), (root:Entity {uid: $root})
        RETURN COUNT { (u)-[:OWNS]->() } AS owned,
               COUNT { (root)<-[:FULFILLS_EXERCISE]-() } AS held
        """,
        owner=owner,
        root=ROOT,
    )
    return int(str(row["owned"])), int(str(row["held"]))


def _backend(driver: AsyncDriver) -> UserEntryBackend:
    backend = build_production_backends(driver)["user_entry_backend"]
    assert isinstance(backend, UserEntryBackend), backend
    return backend


async def _hand_in(backend: UserEntryBackend, owner: str, target: str = ROOT) -> UserEntry:
    made = await backend.create_with_exercise_link(_entry(owner), target)
    assert made.is_ok, made.error
    return made.value


async def _seed(driver: AsyncDriver, backend: UserEntryBackend, priors: tuple[str, ...]) -> None:
    handed: list[str] = []
    for step in priors:
        if step.startswith("delete:"):
            deleted = await backend.delete(handed[int(step.split(":")[1]) - 1], cascade=True)
            assert deleted.is_ok, deleted.error
            continue
        who, _, then = step.partition(":")
        entry = await _hand_in(backend, WHO[who])
        handed.append(entry.uid)
        if then == "unrevised":
            await _run(
                driver,
                """
                MATCH (e:Entity {uid: $uid})-[r:FULFILLS_EXERCISE]->()
                REMOVE r.revision
                SET e.turn_in_revision = 4
                """,
                uid=entry.uid,
            )
        elif then == "unlinked":
            await _run(
                driver,
                """
                MATCH (e:Entity {uid: $uid})-[r:FULFILLS_EXERCISE]->()
                DELETE r
                SET e.turn_in_revision = 4
                """,
                uid=entry.uid,
            )


async def _set_regime(
    driver: AsyncDriver, backend: UserEntryBackend, writer: str, regime: str
) -> tuple[int, int]:
    """Raise what the root holds with the filler's turn-ins, then what the writer owns with
    entries of hers that hand nothing in, to the regime; return (owned, held)."""
    owned, held = await _degrees(driver, writer)
    target_held = max(owned, held) + 2
    target_owned = {"fewer": target_held - 1, "equal": target_held, "more": target_held + 1}[regime]
    for _ in range(target_held - held):
        await _hand_in(backend, FILLER)
    for _ in range(target_owned - owned):
        made = await backend.create(_entry(writer))
        assert made.is_ok, made.error
    degrees = await _degrees(driver, writer)
    assert degrees == (target_owned, target_held), (regime, degrees)
    return degrees


async def _edge_revision(driver: AsyncDriver, uid: str) -> int:
    (row,) = await _run(
        driver,
        "MATCH (e:Entity {uid: $uid})-[r:FULFILLS_EXERCISE]->(:Entity:Exercise) RETURN r.revision AS n",
        uid=uid,
    )
    return int(str(row["n"]))


@pytest.mark.asyncio
@pytest.mark.parametrize("regime", REGIMES)
@pytest.mark.parametrize("case", list(CASES))
async def test_the_revision_is_the_owners_next_from_either_end(
    neo4j_driver: AsyncDriver, root_and_revision: None, case: str, regime: str
) -> None:
    backend = _backend(neo4j_driver)
    spec = CASES[case]
    await _seed(neo4j_driver, backend, spec.priors)
    await _set_regime(neo4j_driver, backend, WHO[spec.writer], regime)

    written = await _hand_in(backend, WHO[spec.writer], spec.target)

    assert written.turn_in_revision == spec.revision
    assert await _edge_revision(neo4j_driver, written.uid) == spec.revision


@pytest.mark.asyncio
@pytest.mark.parametrize("regime", REGIMES)
async def test_turn_ins_sent_at_once_take_distinct_revisions_from_either_end(
    neo4j_driver: AsyncDriver, root_and_revision: None, regime: str
) -> None:
    """One prior, the regime set, then six turn-ins of the learner at once: 2 to 7, none
    shared."""
    backend = _backend(neo4j_driver)
    await _hand_in(backend, LEARNER)
    await _set_regime(neo4j_driver, backend, LEARNER, regime)

    results = await asyncio.gather(
        *(backend.create_with_exercise_link(_entry(LEARNER), ROOT) for _ in range(6))
    )

    assert all(result.is_ok for result in results), [r.error for r in results if r.is_error]
    revisions = sorted(result.value.turn_in_revision for result in results)
    assert revisions == [2, 3, 4, 5, 6, 7]
    edges = sorted([await _edge_revision(neo4j_driver, r.value.uid) for r in results])
    assert edges == revisions
