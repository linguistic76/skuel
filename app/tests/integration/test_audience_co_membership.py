"""R8 co-membership against real Neo4j (ADR-088 §7).

The co-membership predicate — ``build_co_membership_fragment`` — decides every
person share: the one-pair check and the guarded person-share MERGE compose it.
(The list of people one may share with is its enumerating twin,
``co_members_subquery``; ``test_co_members_twin_truth_table.py`` holds the two
equal.) It is pinned here on the real Cypher because the default-group
carve-out is a *shape* rule (which edge reaches the group), not a name rule a
mocked backend could answer:

    admin ─OWNS─▶ default group ◀─MEMBER_OF─ alice, bob         (the enrolled platform)
    teacher ─OWNS─▶ class ◀─MEMBER_OF─ alice, carol              (a real class)
    teacher ─OWNS─▶ old_class (inactive) ◀─MEMBER_OF─ alice, dave

    alice ↔ carol   co-members (the class)
    alice ↔ teacher co-members (the class, through its owner)
    alice ↔ admin   co-members (the default group, through its OWNER)
    alice ↔ bob     NOT co-members (default-group roster only)
    alice ↔ dave    NOT co-members (an inactive group grants nothing)
    alice ↔ erin    NOT co-members (no group at all)

The same predicate guards the person-share MERGE, so ``share()`` refuses what
the pair check refuses — and the forms' ``share_with_admin`` exemption bypasses it.
"""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio

from core.models.group.group import default_group_uid
from core.models.type_hints import EntityUID, UserUID
from core.services.sharing.unified_sharing_service import UnifiedSharingService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

PREFIX = "r8comem"
ADMIN = seed_user_uid(f"{PREFIX}_admin")
TEACHER = seed_user_uid(f"{PREFIX}_teacher")
ALICE = seed_user_uid(f"{PREFIX}_alice")
BOB = seed_user_uid(f"{PREFIX}_bob")
CAROL = seed_user_uid(f"{PREFIX}_carol")
DAVE = seed_user_uid(f"{PREFIX}_dave")
ERIN = seed_user_uid(f"{PREFIX}_erin")
DEFAULT_GROUP = default_group_uid(ADMIN)
CLASS = f"group.{PREFIX}-class"
OLD_CLASS = f"group.{PREFIX}-old-class"
ENTRY = f"ue.{PREFIX}-alice"
PRIVATE_ENTRY = f"ue.{PREFIX}-alice-private"

_SEED = """
CREATE (admin:User {uid: $admin, title: $admin_name, is_active: true}),
       (teacher:User {uid: $teacher, title: $teacher_name, is_active: true}),
       (alice:User {uid: $alice, title: $alice_name, is_active: true}),
       (bob:User {uid: $bob, title: $bob_name, is_active: true}),
       (carol:User {uid: $carol, title: $carol_name, is_active: true}),
       (dave:User {uid: $dave, title: $dave_name, is_active: true}),
       (erin:User {uid: $erin, title: $erin_name, is_active: true}),
       (dg:Group {uid: $default_group, name: 'Default Group', is_active: true, is_default: true}),
       (cl:Group {uid: $class, name: 'Class', is_active: true}),
       (old:Group {uid: $old_class, name: 'Old class', is_active: false})
CREATE (admin)-[:OWNS]->(dg), (teacher)-[:OWNS]->(cl), (teacher)-[:OWNS]->(old)
CREATE (alice)-[:MEMBER_OF {role: 'student'}]->(dg), (bob)-[:MEMBER_OF {role: 'student'}]->(dg),
       (alice)-[:MEMBER_OF {role: 'student'}]->(cl), (carol)-[:MEMBER_OF {role: 'student'}]->(cl),
       (alice)-[:MEMBER_OF {role: 'student'}]->(old), (dave)-[:MEMBER_OF {role: 'student'}]->(old)
CREATE (e:Entity:UserEntry {
    uid: $entry, entity_type: 'user_entry', title: 'Draft', status: 'active',
    pipeline: 'none', user_uid: $alice, created_at: datetime(), updated_at: datetime()
})
CREATE (alice)-[:OWNS]->(e)
CREATE (p:Entity:UserEntry {
    uid: $private_entry, entity_type: 'user_entry', title: 'Secret', status: 'active',
    pipeline: 'knowledge', private: true, user_uid: $alice,
    created_at: datetime(), updated_at: datetime()
})
CREATE (alice)-[:OWNS]->(p)
"""

_SEEDED = [
    *(ADMIN, TEACHER, ALICE, BOB, CAROL, DAVE, ERIN),
    *(DEFAULT_GROUP, CLASS, OLD_CLASS, ENTRY, PRIVATE_ENTRY),
]
_CLEANUP = "MATCH (n) WHERE n.uid IN $uids DETACH DELETE n"

_PARAMS = {
    "admin": ADMIN,
    "admin_name": "r8_admin_name",
    "teacher": TEACHER,
    "teacher_name": "r8_teacher_name",
    "alice": ALICE,
    "alice_name": "r8_Alice",
    "bob": BOB,
    "bob_name": "r8_bob_name",
    "carol": CAROL,
    "carol_name": "r8_Carol",
    "dave": DAVE,
    "dave_name": "r8_dave_name",
    "erin": ERIN,
    "erin_name": "r8_erin_name",
    "default_group": DEFAULT_GROUP,
    "class": CLASS,
    "old_class": OLD_CLASS,
    "entry": ENTRY,
    "private_entry": PRIVATE_ENTRY,
}


@pytest_asyncio.fixture
async def graph(neo4j_driver: Any) -> Any:
    backend = build_production_backends(neo4j_driver)["sharing_backend"]
    await backend.execute_query(_CLEANUP, {"uids": _SEEDED})
    seeded = await backend.execute_query(_SEED + " RETURN count(e) AS n", _PARAMS)
    assert seeded.is_ok and seeded.value and seeded.value[0]["n"] == 1, seeded
    yield UnifiedSharingService(backend=backend), backend
    await backend.execute_query(_CLEANUP, {"uids": _SEEDED})


async def _shares_with_count(backend: Any) -> int:
    result = await backend.execute_query(
        "MATCH (:User)-[r:SHARES_WITH]->(e:Entity {uid: $uid}) RETURN count(r) AS c",
        {"uid": ENTRY},
    )
    assert result.is_ok, result.error
    return int(result.value[0]["c"]) if result.value else 0


class TestTheReads:
    async def test_a_classmate_resolves_by_exact_username(self, graph: Any) -> None:
        sharing, _ = graph
        assert (await sharing.resolve_co_member(ALICE, "r8_Carol")).value == CAROL
        # Case is preserved: the lowercase spelling is not a user.
        assert (await sharing.resolve_co_member(ALICE, "r8_carol")).value is None

    async def test_the_class_owner_and_the_default_group_owner_are_co_members(
        self, graph: Any
    ) -> None:
        sharing, _ = graph
        assert (await sharing.shares_group_with(ALICE, TEACHER)).value is True
        assert (await sharing.shares_group_with(ALICE, ADMIN)).value is True
        # And in the other direction: the admin may share with their student.
        assert (await sharing.shares_group_with(ADMIN, ALICE)).value is True

    async def test_the_default_group_roster_does_not_count(self, graph: Any) -> None:
        sharing, _ = graph
        assert (await sharing.shares_group_with(ALICE, BOB)).value is False
        assert (await sharing.resolve_co_member(ALICE, "r8_bob_name")).value is None

    async def test_the_default_group_is_known_by_is_default_never_by_its_uid(
        self, graph: Any
    ) -> None:
        """Without the flag the default group's roster counts; with it, any group's does not."""
        sharing, backend = graph
        await backend.execute_query(
            "MATCH (g:Group {uid: $uid}) SET g.is_default = false", {"uid": DEFAULT_GROUP}
        )
        assert (await sharing.shares_group_with(ALICE, BOB)).value is True
        await backend.execute_query(
            "MATCH (g:Group {uid: $uid}) SET g.is_default = true", {"uid": CLASS}
        )
        assert (await sharing.shares_group_with(ALICE, CAROL)).value is False
        assert (await sharing.shares_group_with(ALICE, TEACHER)).value is True  # its owner

    async def test_an_inactive_group_grants_nothing(self, graph: Any) -> None:
        sharing, _ = graph
        assert (await sharing.shares_group_with(ALICE, DAVE)).value is False

    async def test_a_stranger_and_an_unknown_name_read_the_same(self, graph: Any) -> None:
        sharing, _ = graph
        assert (await sharing.resolve_co_member(ALICE, "r8_erin_name")).value is None
        assert (await sharing.resolve_co_member(ALICE, "nobody_at_all")).value is None
        assert (await sharing.shares_group_with(ALICE, ERIN)).value is False
        assert (
            await sharing.shares_group_with(ALICE, seed_user_uid("does_not_exist"))
        ).value is False

    async def test_ones_own_username_resolves_to_oneself(self, graph: Any) -> None:
        """The resolver refuses the owner; the read must hand it the uid to compare."""
        sharing, _ = graph
        assert (await sharing.resolve_co_member(ALICE, "r8_Alice")).value == ALICE
        assert (await sharing.shares_group_with(ALICE, ALICE)).value is False

    async def test_reachable_groups_are_active_and_joined_or_owned(self, graph: Any) -> None:
        sharing, _ = graph
        alice = await sharing.reachable_groups(ALICE, [DEFAULT_GROUP, CLASS, OLD_CLASS, "g_none"])
        assert alice.value == frozenset({DEFAULT_GROUP, CLASS})
        teacher = await sharing.reachable_groups(TEACHER, [CLASS, OLD_CLASS, DEFAULT_GROUP])
        assert teacher.value == frozenset({CLASS})
        erin = await sharing.reachable_groups(ERIN, [CLASS])
        assert erin.value == frozenset()


class TestTheGuardedWrite:
    async def test_a_co_member_share_lands_once(self, graph: Any) -> None:
        sharing, backend = graph
        first = await sharing.share(EntityUID(ENTRY), ALICE, CAROL)
        again = await sharing.share(EntityUID(ENTRY), ALICE, CAROL)
        assert first.is_ok and first.value is True
        assert again.is_ok and again.value is False
        assert await _shares_with_count(backend) == 1

    async def test_the_default_group_owner_may_be_shared_with(self, graph: Any) -> None:
        sharing, backend = graph
        result = await sharing.share(EntityUID(ENTRY), ALICE, ADMIN)
        assert result.is_ok, result.error
        assert await _shares_with_count(backend) == 1

    @pytest.mark.parametrize("recipient", [BOB, DAVE, ERIN, seed_user_uid("does_not_exist")])
    async def test_the_statement_refuses_what_the_read_refuses(
        self, graph: Any, recipient: str
    ) -> None:
        """Validation and the write are separate operations; the MERGE carries
        the same predicate so a change in between never lands an edge."""
        sharing, backend = graph
        result = await sharing.share(EntityUID(ENTRY), ALICE, recipient)
        assert result.is_error
        assert result.expect_error().category.value == "not_found"
        assert await _shares_with_count(backend) == 0

    async def test_the_owner_is_refused_by_the_statement_too(self, graph: Any) -> None:
        sharing, backend = graph
        result = await sharing.share(EntityUID(ENTRY), ALICE, ALICE)
        assert result.is_error
        assert await _shares_with_count(backend) == 0

    async def test_the_admin_exemption_bypasses_the_guard(self, graph: Any) -> None:
        """The forms' ``share_with_admin`` (ADR-088 §7) — the one writer that
        may reach a non-co-member."""
        sharing, backend = graph
        result = await sharing.share(EntityUID(ENTRY), ALICE, ERIN, require_co_membership=False)
        assert result.is_ok, result.error
        assert await _shares_with_count(backend) == 1

    async def test_the_admin_exemption_never_writes_a_self_share(self, graph: Any) -> None:
        sharing, backend = graph
        result = await sharing.share(EntityUID(ENTRY), ALICE, ALICE, require_co_membership=False)
        assert result.is_error
        assert await _shares_with_count(backend) == 0

    async def test_a_private_entry_is_unshareable_for_its_lifetime(self, graph: Any) -> None:
        """ADR-088 §1: the rule holds after create, on the sharing service itself."""
        sharing, backend = graph
        result = await sharing.share(EntityUID(PRIVATE_ENTRY), ALICE, CAROL)
        assert result.is_error
        assert result.expect_error().category.value == "validation"
        count = await backend.execute_query(
            "MATCH (:User)-[r:SHARES_WITH]->(e:Entity {uid: $uid}) RETURN count(r) AS c",
            {"uid": PRIVATE_ENTRY},
        )
        assert count.value and count.value[0]["c"] == 0

    async def test_the_guard_uses_the_owner_not_the_caller_label(self, graph: Any) -> None:
        """Ownership is checked first: a non-owner cannot use the guard to
        probe co-membership — the entity read is the not-found."""
        sharing, backend = graph
        result = await sharing.share(EntityUID(ENTRY), UserUID(CAROL), ALICE)
        assert result.is_error
        assert await _shares_with_count(backend) == 0
