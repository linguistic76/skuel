"""
A private vault note never overwrites an already-shared entry
=============================================================

ADR-088 §1: a ``private: true`` entry cannot be shared (``SHARES_WITH``,
``SHARED_WITH_GROUP``, or ``visibility = 'public'``). Because periodic notes
share one deterministic UID across the calendar routes and vault ingestion
(including date-valued ``week_of:`` / ``quarter_of:``), ``UserEntryBackend.upsert``
guards atomically in the MERGE statement so syncing a ``private: true`` vault
note onto an already-shared node is refused without writing its text.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from core.models.enums.metadata_enums import Visibility
from core.models.type_hints import EntityUID, UserUID
from core.models.user_entry.user_entry_request import UserEntryUpdateRequest
from core.services.ingestion.user_entry_ingestion import build_user_entry_request
from core.utils.result_simplified import ErrorCategory
from tests.helpers.seed_uids import seed_user_uid


@pytest.mark.asyncio
async def test_private_weekly_vault_note_cannot_overwrite_user_shared_entry(
    clean_neo4j,
    user_entry_service,
    sharing_service,
    seed_user,
    seed_group,
    seed_membership,
) -> None:
    """A ``private: true`` vault note with date-valued ``week_of`` is refused when
    the matching weekly note is shared with another user; the recipient keeps
    reading only the original shared text, never the private vault text."""
    owner = UserUID(await seed_user(seed_user_uid("priv_owner")))
    recipient = UserUID(await seed_user(seed_user_uid("priv_recipient")))
    teacher = UserUID(await seed_user(seed_user_uid("priv_teacher")))
    group_uid = await seed_group("group.priv-share-test", teacher)
    await seed_membership(owner, group_uid)
    await seed_membership(recipient, group_uid)

    ensured = await user_entry_service.ensure_periodic_note(
        owner, "weekly", "2026-W26", "Weekly Note: W26, 2026"
    )
    assert ensured.is_ok
    note_uid = EntityUID(ensured.value)

    updated = await user_entry_service.update_entry(
        note_uid, owner, UserEntryUpdateRequest(content="Shared weekly summary")
    )
    assert updated.is_ok

    shared = await sharing_service.share(note_uid, owner, recipient)
    assert shared.is_ok

    vault_req = build_user_entry_request(
        data={
            "pipeline": "extract_activities",
            "private": True,
            "week_of": date(2026, 6, 22),
            "metadata": {"entry_kind": "weekly"},
        },
        file_path=Path("/vault/periodic_notes/2026-W26.md"),
        user_uid=owner,
        body="Confidential vault journal text",
    )
    assert vault_req.is_ok
    assert vault_req.value.uid == note_uid

    attempted = await user_entry_service.create_entry(vault_req.value, owner)
    assert attempted.is_error
    assert attempted.expect_error().category is ErrorCategory.VALIDATION

    # Prior recipient still reads only the original shared text, never the vault text.
    visible = await user_entry_service.get_visible_to_user(note_uid, recipient)
    assert visible.is_ok
    assert visible.value.content == "Shared weekly summary"
    assert visible.value.private is False

    # Once unshared, the same private: true vault note syncs cleanly.
    revoked = await sharing_service.unshare(note_uid, owner, recipient)
    assert revoked.is_ok

    synced = await user_entry_service.create_entry(vault_req.value, owner)
    assert synced.is_ok
    assert synced.value[0].content == "Confidential vault journal text"
    assert synced.value[0].private is True

    after_unshare = await user_entry_service.get_visible_to_user(note_uid, recipient)
    assert after_unshare.is_error
    assert after_unshare.expect_error().category is ErrorCategory.NOT_FOUND


@pytest.mark.asyncio
async def test_private_quarterly_vault_note_cannot_overwrite_group_shared_entry(
    clean_neo4j,
    user_entry_service,
    sharing_service,
    seed_user,
    seed_group,
    seed_membership,
) -> None:
    """A ``private: true`` vault note with date-valued ``quarter_of`` is refused
    when the matching quarterly note is shared with a group."""
    owner = UserUID(await seed_user(seed_user_uid("priv_grp_owner")))
    peer = UserUID(await seed_user(seed_user_uid("priv_grp_peer")))
    teacher = UserUID(await seed_user(seed_user_uid("priv_grp_teacher")))
    group_uid = await seed_group("group.priv-quarterly-test", teacher)
    await seed_membership(owner, group_uid)
    await seed_membership(peer, group_uid)

    ensured = await user_entry_service.ensure_periodic_note(
        owner, "quarterly", "2026-Q3", "Quarterly Note: Q3 2026"
    )
    assert ensured.is_ok
    note_uid = EntityUID(ensured.value)

    updated = await user_entry_service.update_entry(
        note_uid, owner, UserEntryUpdateRequest(content="Shared Q3 plan")
    )
    assert updated.is_ok

    shared = await sharing_service.share_with_group(note_uid, owner, group_uid)
    assert shared.is_ok

    vault_req = build_user_entry_request(
        data={
            "pipeline": "extract_activities",
            "private": True,
            "quarter_of": date(2026, 7, 1),
            "metadata": {"entry_kind": "quarterly"},
        },
        file_path=Path("/vault/periodic_notes/2026-Q3.md"),
        user_uid=owner,
        body="Private Q3 reflections",
    )
    assert vault_req.is_ok
    assert vault_req.value.uid == note_uid

    attempted = await user_entry_service.create_entry(vault_req.value, owner)
    assert attempted.is_error
    assert attempted.expect_error().category is ErrorCategory.VALIDATION

    visible = await user_entry_service.get_visible_to_user(note_uid, peer)
    assert visible.is_ok
    assert visible.value.content == "Shared Q3 plan"


@pytest.mark.asyncio
async def test_private_vault_note_cannot_overwrite_public_entry(
    clean_neo4j,
    user_entry_service,
    neo4j_driver,
    seed_user,
) -> None:
    """A ``private: true`` vault note is refused when the target entry is public."""
    owner = UserUID(await seed_user(seed_user_uid("priv_pub_owner")))
    ensured = await user_entry_service.ensure_periodic_note(
        owner, "weekly", "2026-W26", "Weekly Note: W26, 2026"
    )
    assert ensured.is_ok
    note_uid = ensured.value

    updated = await user_entry_service.update_entry(
        note_uid, owner, UserEntryUpdateRequest(content="Public weekly note")
    )
    assert updated.is_ok

    async with neo4j_driver.session() as session:
        await session.run(
            "MATCH (n:UserEntry {uid: $uid}) SET n.visibility = $vis",
            uid=note_uid,
            vis=Visibility.PUBLIC.value,
        )

    vault_req = build_user_entry_request(
        data={
            "pipeline": "extract_activities",
            "private": True,
            "week_of": date(2026, 6, 22),
            "metadata": {"entry_kind": "weekly"},
        },
        file_path=Path("/vault/periodic_notes/2026-W26.md"),
        user_uid=owner,
        body="Private text that must not publish",
    )
    assert vault_req.is_ok

    attempted = await user_entry_service.create_entry(vault_req.value, owner)
    assert attempted.is_error
    assert attempted.expect_error().category is ErrorCategory.VALIDATION

    owner_read = await user_entry_service.get_entry(note_uid, owner)
    assert owner_read.is_ok
    assert owner_read.value is not None
    assert owner_read.value.content == "Public weekly note"
    assert owner_read.value.visibility is Visibility.PUBLIC
