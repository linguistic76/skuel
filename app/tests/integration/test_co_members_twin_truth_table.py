"""The list of people one may share with is the people the co-membership predicate admits
========================================================================================

R8 (ADR-088 §7) is written twice in ``sharing_backend.py``, from the same parts: the predicate
``build_co_membership_fragment``, which the one-pair check (``query_co_member_uid``) and the
guarded person-share MERGE (``create_share``) compose, and its enumerating twin
``co_members_subquery``, which the list (``query_co_members``, the Submit page and the Share
panel) composes. This table holds the three equal, for every reader and every other user of a
world that holds each kind of pair:

    teach ─OWNS─▶ class ◀─MEMBER_OF─ rita, amy                (two members of one active group,
                                                               and the owner of a group rita is in)
    rita ─OWNS─▶ rita's group ◀─MEMBER_OF─ cam, amy           (members of a group rita owns; amy
                                                               shares two groups with her)
    adm ─OWNS─▶ default group ◀─MEMBER_OF─ rita, dan          (the default group: its roster is not
                                                               listed, its owner is)
    oldt ─OWNS─▶ old class (inactive) ◀─MEMBER_OF─ rita, eve  (an inactive group grants nothing)
    fay                                                       (in no group)

Each reader's list is the expected one, in its order (by display name, case folded; cam has no
display name and is ordered by her username), each user once, never the reader. For every
other user the pair check and the MERGE agree with the list.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

from core.models.group.group import default_group_uid
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from neo4j import AsyncDriver

    from adapters.persistence.neo4j.backends.sharing_backend import SharingBackend

pytestmark = [pytest.mark.integration]

PREFIX = "r8twin"
#: name -> (display name or None, username)
PEOPLE: dict[str, tuple[str | None, str]] = {
    "rita": ("Rita", "r8twin_rita"),
    "amy": ("amy", "r8twin_amy"),
    "teach": ("Ms Teach", "r8twin_teach"),
    "cam": (None, "cam"),
    "adm": ("Admin", "r8twin_adm"),
    "dan": ("Dan", "r8twin_dan"),
    "oldt": ("Old teacher", "r8twin_oldt"),
    "eve": ("Eve", "r8twin_eve"),
    "fay": ("Fay", "r8twin_fay"),
}
UID = {name: seed_user_uid(f"{PREFIX}_{name}") for name in PEOPLE}
GROUPS = {
    "class": f"group.{PREFIX}-class",
    "ritas": f"group.{PREFIX}-ritas",
    "default": default_group_uid(UID["adm"]),
    "old": f"group.{PREFIX}-old",
}
ENTRY = {name: f"ue.{PREFIX}-{name}" for name in PEOPLE}

#: reader -> the people the list names, in its order
LISTS: dict[str, list[str]] = {
    "rita": ["adm", "amy", "cam", "teach"],
    "amy": ["cam", "teach", "rita"],
    "teach": ["amy", "rita"],
    "cam": ["amy", "rita"],
    "adm": ["dan", "rita"],
    "dan": ["adm"],
    "oldt": [],
    "eve": [],
    "fay": [],
}

_SEED = """
UNWIND $people AS person
CREATE (u:User {uid: person.uid, title: person.username, is_active: true})
SET u.display_name = person.display_name
WITH count(*) AS made
CREATE (class:Group {uid: $class, name: 'Class', is_active: true}),
       (ritas:Group {uid: $ritas, name: 'Rita group', is_active: true}),
       (dg:Group {uid: $default, name: 'Default Group', is_active: true, is_default: true}),
       (old:Group {uid: $old, name: 'Old class', is_active: false})
WITH class, ritas, dg, old
UNWIND $edges AS edge
MATCH (u:User {uid: edge.user}), (g:Group {uid: edge.group})
FOREACH (_ IN CASE WHEN edge.kind = 'owns' THEN [1] ELSE [] END | CREATE (u)-[:OWNS]->(g))
FOREACH (_ IN CASE WHEN edge.kind = 'member' THEN [1] ELSE [] END |
    CREATE (u)-[:MEMBER_OF {role: 'student'}]->(g))
WITH count(*) AS linked
UNWIND $entries AS entry
MATCH (u:User {uid: entry.user})
CREATE (u)-[:OWNS]->(:Entity:UserEntry {
    uid: entry.uid, entity_type: 'user_entry', title: 'Draft', status: 'active',
    pipeline: 'none', user_uid: entry.user, created_at: datetime(), updated_at: datetime()
})
RETURN count(*) AS n
"""

_EDGES = [
    ("teach", "owns", "class"), ("rita", "member", "class"), ("amy", "member", "class"),
    ("rita", "owns", "ritas"), ("cam", "member", "ritas"), ("amy", "member", "ritas"),
    ("adm", "owns", "default"), ("rita", "member", "default"), ("dan", "member", "default"),
    ("oldt", "owns", "old"), ("rita", "member", "old"), ("eve", "member", "old"),
]  # fmt: skip

_CLEANUP = "MATCH (n) WHERE n.uid IN $uids DETACH DELETE n"
_SEEDED = [*UID.values(), *GROUPS.values(), *ENTRY.values()]


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def sharing(neo4j_driver: AsyncDriver) -> AsyncIterator[SharingBackend]:
    backend = build_production_backends(neo4j_driver)["sharing_backend"]
    await backend.execute_query(_CLEANUP, {"uids": _SEEDED})
    seeded = await backend.execute_query(
        _SEED,
        {
            "people": [
                {"uid": UID[name], "display_name": shown, "username": username}
                for name, (shown, username) in PEOPLE.items()
            ],
            **GROUPS,
            "edges": [
                {"user": UID[who], "kind": kind, "group": GROUPS[group]}
                for who, kind, group in _EDGES
            ],
            "entries": [{"user": UID[name], "uid": ENTRY[name]} for name in PEOPLE],
        },
    )
    assert seeded.is_ok and seeded.value[0]["n"] == len(PEOPLE), seeded
    yield backend
    await backend.execute_query(_CLEANUP, {"uids": _SEEDED})


_NAME: dict[str, str] = {uid: name for name, uid in UID.items()}


def _shown_name(name: str) -> str:
    """The name the list orders by, case kept: its display name, else its username."""
    shown, username = PEOPLE[name]
    return shown or username


async def _listed(sharing: SharingBackend, reader: str) -> list[str]:
    result = await sharing.query_co_members(UID[reader])
    assert result.is_ok, result
    return [_NAME.get(str(row["uid"]), str(row["uid"])) for row in result.value]


async def _pair(sharing: SharingBackend, reader: str, other: str) -> bool:
    result = await sharing.query_co_member_uid(UID[reader], recipient_uid=UID[other])
    assert result.is_ok, result
    return bool(result.value)


async def _merged(sharing: SharingBackend, reader: str, other: str) -> bool:
    """Whether the guarded MERGE writes the share; the share is removed after."""
    result = await sharing.create_share(
        ENTRY[reader], UID[reader], UID[other], "viewer", "original",
        "2026-01-01T00:00:00+00:00", True,
    )  # fmt: skip
    assert result.is_ok, result
    await sharing.execute_query(
        "MATCH (:User {uid: $u})-[r:SHARES_WITH]->(:Entity {uid: $e}) DELETE r",
        {"u": UID[other], "e": ENTRY[reader]},
    )
    return bool(result.value)


@pytest.mark.parametrize("reader", list(PEOPLE))
async def test_the_list_is_the_table(sharing: SharingBackend, reader: str) -> None:
    """Who the reader may share with, in the list's order, each once, never herself."""
    assert await _listed(sharing, reader) == LISTS[reader]


@pytest.mark.parametrize("reader", list(PEOPLE))
async def test_the_pair_check_admits_exactly_the_listed(
    sharing: SharingBackend, reader: str
) -> None:
    """The predicate, one pair at a time, admits every user the list names and no other; the
    reader herself is her own co-member here (the caller refuses that case)."""
    admitted = {other for other in PEOPLE if await _pair(sharing, reader, other)}

    assert admitted == {*LISTS[reader], reader}


@pytest.mark.parametrize("reader", list(PEOPLE))
async def test_the_guarded_share_writes_exactly_to_the_listed(
    sharing: SharingBackend, reader: str
) -> None:
    """The person-share MERGE writes a share to every user the list names and to no other,
    never to the reader herself."""
    written = {other for other in PEOPLE if await _merged(sharing, reader, other)}

    assert written == set(LISTS[reader])


def test_each_kind_of_pair_is_once_listed_and_once_not() -> None:
    """The table tells every kind of pair apart: a classmate, a group's owner, a member of a
    group the reader owns and the default group's owner are listed; the default group's roster,
    an inactive group's members and owner, and a user in no group are not."""
    assert "amy" in LISTS["rita"] and "teach" in LISTS["rita"] and "cam" in LISTS["rita"]
    assert "adm" in LISTS["rita"] and "dan" not in LISTS["rita"]
    assert "rita" in LISTS["adm"] and "dan" in LISTS["adm"]
    assert "eve" not in LISTS["rita"] and "oldt" not in LISTS["rita"] and LISTS["eve"] == []
    assert all("fay" not in listed for listed in LISTS.values()) and LISTS["fay"] == []
    assert all(reader not in listed for reader, listed in LISTS.items())
    assert LISTS["rita"] != sorted(LISTS["rita"], key=_shown_name)
