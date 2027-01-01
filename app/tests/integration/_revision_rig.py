"""The learning loop's revision doors, driven as a person drives them.

``turn_in`` hands in work against an exercise or a revised exercise through the upload door
(``POST /api/user-entries/upload``); ``send_revision`` sends a revision from the review
page's one door (``POST /api/teaching/review/{entry}/revision``) and answers its uid, read
back through the report it responds to.

Two cases a test cannot write through the doors one at a time are written by the production
writers below the door's rule:

- ``request_after_approval``: a turn-in against a revision whose node is written while the
  revision is open, the approval of the entry it answers landing next, its feedback request
  last: the tie the turn-in door leaves to its two statements, which the doors make when an
  approval commits while a turn-in is in flight. The state it leaves (the revision turned in,
  the entry it answers approved) the doors also make one at a time: a turn-in asking no one,
  then the approval;
- ``turn_in_as_its_sender``: the teacher who sent a revision turning in against it, a state
  the doors do not make: written by the turn-in statement itself, which the reference claim
  check stands in front of.
"""

from __future__ import annotations

import html
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.enums.metadata_enums import Visibility
from core.models.enums.pipeline import Pipeline
from core.models.relationship_names import RelationshipName
from core.models.user_entry.user_entry import UserEntry
from core.utils.uid_generator import UIDGenerator

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx
    from neo4j import AsyncDriver


async def turn_in(
    client: httpx.AsyncClient,
    exercise_uid: str,
    name: str,
    *,
    body: str,
    for_review: bool = True,
) -> str:
    """Hand in ``body`` against ``exercise_uid``; answers the new entry's uid.

    ``for_review`` sends it for the teacher's review (``pipeline=teacher_review``, the
    teachers as its audience); without it the upload carries the exercise alone.
    """
    data = {"fulfills_exercise_uid": exercise_uid}
    if for_review:
        data |= {"pipeline": "teacher_review", "audience": "teachers"}
    response = await client.post(
        "/api/user-entries/upload",
        files={"file": (f"{name}.md", body.encode(), "text/markdown")},
        data=data,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["user_entry"]["uid"])


async def send_revision(
    driver: AsyncDriver, teacher: httpx.AsyncClient, entry_uid: str, instructions: str
) -> str:
    """Send a revision of ``entry_uid`` from the review page; answers the revision's uid."""
    sent = await teacher.post(
        f"/api/teaching/review/{entry_uid}/revision",
        data={"instructions": instructions, "fp_count": "0"},
    )
    assert sent.status_code == 200, sent.text
    assert "Revision requested." in html.unescape(sent.text), sent.text
    async with driver.session() as session:
        rows = await (
            await session.run(
                f"""
                MATCH (r:Entity:RevisedExercise)-[:{RelationshipName.RESPONDS_TO_REPORT.value}]->(:EntryReport)
                      -[:{RelationshipName.REPORT_FOR.value}]->(:Entity {{uid: $entry}})
                RETURN r.uid AS uid
                """,
                entry=entry_uid,
            )
        ).data()
    assert len(rows) == 1, rows
    return str(rows[0]["uid"])


@asynccontextmanager
async def request_after_approval(
    services: Any,  # boundary: the composed app's Services container
    approve: Callable[[], Awaitable[None]],
) -> AsyncIterator[None]:
    """The next turn-in writes its node, then ``approve`` lands, then its feedback request.

    The turn-in door writes the entry and its feedback request in two statements; an approval
    that commits between them reads no request on the newer turn-in, so both land. The door's
    own ``create_entry`` runs whole: only the moment of the approval is chosen.
    """
    resolver = services.user_entry.audience_resolver
    write_request = resolver.resolve_and_share

    # boundary: resolve_and_share's arguments, forwarded unchanged
    async def approved_first(*args: Any, **kwargs: Any) -> Any:
        await approve()
        return await write_request(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(resolver, "resolve_and_share", approved_first)
        yield


async def turn_in_as_its_sender(
    services: Any,  # boundary: the composed app's Services container
    sender_uid: str,
    revision_uid: str,
    name: str,
    *,
    body: str,
) -> str:
    """The teacher who sent ``revision_uid`` turns in against it, asking no one; answers the uid.

    Written by the turn-in statement (``create_with_exercise_link``) with the entry the upload
    door builds for a text file asking no one. That statement asks the revision's rule of its
    addressee alone; the claim check in front of it refuses the sender.
    """
    now = datetime.now(UTC)
    entry = UserEntry(
        uid=UIDGenerator.generate_random_uid("ue"),
        title="",
        entity_type=EntityType.USER_ENTRY,
        user_uid=sender_uid,
        created_by=sender_uid,
        content=body,
        status=EntityStatus.ACTIVE,
        pipeline=Pipeline.NONE,
        visibility=Visibility.PRIVATE,
        original_filename=f"{name}.md",
        file_size=len(body.encode()),
        file_type="text/markdown",
        fulfills_exercise_uid=revision_uid,
        created_at=now,
        updated_at=now,
    )
    written = await services.user_entry.backend.create_with_exercise_link(entry, revision_uid)
    assert written.is_ok, written
    return str(written.value.uid)
