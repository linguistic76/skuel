"""The learning loop's revision doors, driven as a person drives them.

``turn_in`` hands in work against an exercise or a revised exercise through the upload door
(``POST /api/user-entries/upload``); ``send_revision`` sends a revision from the review
page's one door (``POST /api/teaching/review/{entry}/revision``) and answers its uid, read
back through the report it responds to.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

from core.models.relationship_names import RelationshipName

if TYPE_CHECKING:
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
