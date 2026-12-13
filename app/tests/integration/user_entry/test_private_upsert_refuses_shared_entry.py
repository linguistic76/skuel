"""
A private vault note or private pipeline never shares an entry
==============================================================

ADR-088 §1: a ``private: true`` entry or one on a non-shareable pipeline
(``not Pipeline.allows_sharing()``) cannot be shared (``SHARES_WITH``,
``SHARED_WITH_GROUP``, or ``visibility = 'public'``).

Both sides lock the entry and recheck the opposing condition in one statement:

- ``UserEntryBackend.upsert`` refuses a private note or private pipeline when
  the matched node is already shared, returning a business error (classified by
  ``classify_user_entry_failure`` as a sync failure, not malformed YAML).
- ``SharingBackend.create_share``, ``create_group_share``, and
  ``update_visibility(PUBLIC)`` recheck ``private`` and ``pipeline`` under the
  node write lock so a share interleaved after ``_verify_owned_and_shareable``
  cannot attach to a note that just turned private.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from core.models.enums.metadata_enums import Visibility
from core.models.type_hints import EntityUID, UserUID
from core.models.user_entry.user_entry_request import UserEntryUpdateRequest
from core.services.ingestion.batch import classify_user_entry_failure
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
    the matching weekly note is shared with another user; the refusal classifies
    as a sync failure (not malformed frontmatter) and the recipient keeps
    reading only the original shared text."""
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
    err = attempted.expect_error()
    assert err.category is ErrorCategory.BUSINESS
    assert classify_user_entry_failure(err) == ("user_entry_pipeline", "service")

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
    assert attempted.expect_error().category is ErrorCategory.BUSINESS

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
    assert attempted.expect_error().category is ErrorCategory.BUSINESS

    owner_read = await user_entry_service.get_entry(note_uid, owner)
    assert owner_read.is_ok
    assert owner_read.value is not None
    assert owner_read.value.content == "Public weekly note"
    assert owner_read.value.visibility is Visibility.PUBLIC


@pytest.mark.asyncio
async def test_private_pipeline_without_private_flag_cannot_overwrite_shared_entry(
    clean_neo4j,
    user_entry_service,
    sharing_service,
    seed_user,
    seed_group,
    seed_membership,
) -> None:
    """A ``pipeline: reference`` note with ``private`` unset is refused when the
    target weekly note is already shared (ADR-088 §1)."""
    owner = UserUID(await seed_user(seed_user_uid("ref_pipe_owner")))
    recipient = UserUID(await seed_user(seed_user_uid("ref_pipe_recipient")))
    teacher = UserUID(await seed_user(seed_user_uid("ref_pipe_teacher")))
    group_uid = await seed_group("group.ref-pipe-test", teacher)
    await seed_membership(owner, group_uid)
    await seed_membership(recipient, group_uid)

    ensured = await user_entry_service.ensure_periodic_note(
        owner, "weekly", "2026-W26", "Weekly Note: W26, 2026"
    )
    assert ensured.is_ok
    note_uid = EntityUID(ensured.value)
    assert (
        await user_entry_service.update_entry(
            note_uid, owner, UserEntryUpdateRequest(content="Shared text")
        )
    ).is_ok
    assert (await sharing_service.share(note_uid, owner, recipient)).is_ok

    vault_req = build_user_entry_request(
        data={
            "pipeline": "reference",
            "week_of": date(2026, 6, 22),
            "metadata": {"entry_kind": "weekly"},
        },
        file_path=Path("/vault/je_pro/2026-W26.md"),
        user_uid=owner,
        body="Private reference exemplar text",
    )
    assert vault_req.is_ok
    assert vault_req.value.private is False

    attempted = await user_entry_service.create_entry(vault_req.value, owner)
    assert attempted.is_error
    assert attempted.expect_error().category is ErrorCategory.BUSINESS

    visible = await user_entry_service.get_visible_to_user(note_uid, recipient)
    assert visible.is_ok
    assert visible.value.content == "Shared text"


@pytest.mark.asyncio
async def test_private_upsert_applies_when_unshared_node_has_null_visibility(
    clean_neo4j,
    user_entry_service,
    neo4j_driver,
    seed_user,
) -> None:
    """An unshared node with no stored ``visibility`` property must not evaluate
    ``private_on_shared`` to null and silently skip the write."""
    owner = UserUID(await seed_user(seed_user_uid("null_vis_owner")))
    ensured = await user_entry_service.ensure_periodic_note(
        owner, "weekly", "2026-W26", "Weekly Note: W26, 2026"
    )
    assert ensured.is_ok
    note_uid = ensured.value

    async with neo4j_driver.session() as session:
        await session.run(
            "MATCH (n:UserEntry {uid: $uid}) REMOVE n.visibility",
            uid=note_uid,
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
        body="Updated private text on null-visibility node",
    )
    assert vault_req.is_ok

    synced = await user_entry_service.create_entry(vault_req.value, owner)
    assert synced.is_ok
    assert synced.value[0].content == "Updated private text on null-visibility node"
    assert synced.value[0].private is True


@pytest.mark.asyncio
async def test_share_and_publish_writers_recheck_privacy_when_interleaved_with_upsert(
    clean_neo4j,
    user_entry_service,
    sharing_service,
    seed_user,
    seed_group,
    seed_membership,
) -> None:
    """When a note flips to ``private: true`` or a private pipeline after
    ``_verify_owned_and_shareable`` has already passed, the backend share and
    publish writers refuse atomically under lock."""
    owner = UserUID(await seed_user(seed_user_uid("race_owner")))
    recipient = UserUID(await seed_user(seed_user_uid("race_recipient")))
    teacher = UserUID(await seed_user(seed_user_uid("race_teacher")))
    group_uid = await seed_group("group.race-share-test", teacher)
    await seed_membership(owner, group_uid)
    await seed_membership(recipient, group_uid)

    ensured = await user_entry_service.ensure_periodic_note(
        owner, "weekly", "2026-W26", "Weekly Note: W26, 2026"
    )
    assert ensured.is_ok
    note_uid = EntityUID(ensured.value)

    # Simulate the pre-write check passing while the entry is still non-private.
    precheck = await sharing_service._verify_owned_and_shareable(note_uid, owner)
    assert precheck.is_ok

    # Interleaved vault sync commits private: true text before the share writers run.
    vault_req = build_user_entry_request(
        data={
            "pipeline": "extract_activities",
            "private": True,
            "week_of": date(2026, 6, 22),
            "metadata": {"entry_kind": "weekly"},
        },
        file_path=Path("/vault/periodic_notes/2026-W26.md"),
        user_uid=owner,
        body="Private text committed mid-race",
    )
    assert vault_req.is_ok
    assert (await user_entry_service.create_entry(vault_req.value, owner)).is_ok

    now = datetime.now().isoformat()
    person_write = await sharing_service.backend.create_share(
        entity_uid=note_uid,
        owner_uid=owner,
        recipient_uid=recipient,
        role="viewer",
        share_version="original",
        shared_at=now,
        require_co_membership=True,
    )
    assert person_write.is_ok
    assert person_write.value == []

    group_write = await sharing_service.backend.create_group_share(
        entity_uid=note_uid,
        owner_uid=owner,
        group_uid=group_uid,
        share_version="original",
        shared_at=now,
    )
    assert group_write.is_ok
    assert group_write.value == []

    public_write = await sharing_service.backend.update_visibility(
        entity_uid=note_uid,
        owner_uid=owner,
        visibility=Visibility.PUBLIC,
    )
    assert public_write.is_ok
    assert public_write.value == []

    # Recipient cannot read the private note through any share path.
    visible = await user_entry_service.get_visible_to_user(note_uid, recipient)
    assert visible.is_error
    assert visible.expect_error().category is ErrorCategory.NOT_FOUND

    # Same privacy recheck holds for a non-shareable pipeline (private=False).
    ensured_q = await user_entry_service.ensure_periodic_note(
        owner, "quarterly", "2026-Q3", "Quarterly Note: Q3 2026"
    )
    assert ensured_q.is_ok
    q_uid = EntityUID(ensured_q.value)
    ref_req = build_user_entry_request(
        data={
            "pipeline": "reference",
            "quarter_of": date(2026, 7, 1),
            "metadata": {"entry_kind": "quarterly"},
        },
        file_path=Path("/vault/je_pro/2026-Q3.md"),
        user_uid=owner,
        body="Private reference committed mid-race",
    )
    assert ref_req.is_ok
    assert (await user_entry_service.create_entry(ref_req.value, owner)).is_ok

    ref_person = await sharing_service.backend.create_share(
        entity_uid=q_uid,
        owner_uid=owner,
        recipient_uid=recipient,
        role="viewer",
        share_version="original",
        shared_at=now,
        require_co_membership=True,
    )
    assert ref_person.is_ok
    assert ref_person.value == []
