"""A focus task that is finished and reopened from its line in the vault.

The task behind a ``- [ ] … 🆔`` line is the learner's focus. Ticking the line in
Obsidian completes the task on the note's next sync, through the same guarded status
write the task page's own control makes; the focus edge is not touched, and the read
shows no focus because the task is no longer open. Un-ticking the line reopens the
task and the read shows it as the focus again. Cancelling it in SKUEL reads the same.
The doors and the page are walked in
``tests/integration/routes/test_task_and_goal_focus_doors.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from adapters.persistence.neo4j.neo4j_query_executor import Neo4jQueryExecutor
from adapters.persistence.neo4j.user_context_queries import UserContextQueryExecutor
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.relationship_names import RelationshipName
from core.models.user.user import User
from core.services.user.user_context_builder import UserContextBuilder
from core.utils.timestamp_helpers import now_utc
from tests.helpers.production_backends import build_production_backends
from tests.integration._vault_rig import (
    FRONTMATTER,
    OWNER,
    Rig,
    cancel_in_skuel,
    reopen_in_skuel,
)

if TYPE_CHECKING:
    from core.ports.query_types import FocusState

pytestmark = [pytest.mark.asyncio(loop_scope="session"), pytest.mark.integration]


async def _focus_as_each_reader_sees_it(rig: Rig, task_uid: str) -> tuple[str | None, ...]:
    """The task focus at the standard depth, at the rich depth, and on the task's page."""
    builder = UserContextBuilder(UserContextQueryExecutor(Neo4jQueryExecutor(rig.driver)))
    user = User(uid=OWNER, title=OWNER, email=f"{OWNER}@test.com")
    standard = await builder.build_user_context(OWNER, user)
    rich = await builder.build_rich_user_context(OWNER, user)
    assert standard.is_ok, standard
    assert rich.is_ok, rich
    page = await build_production_backends(rig.driver)["users_backend"].get_focus_state(
        OWNER, task_uid, EntityType.TASK
    )
    assert page.is_ok, page
    state: FocusState | None = page.value
    assert state is not None
    return (
        standard.value.current_task_focus,
        rich.value.current_task_focus,
        task_uid if state["is_focus"] else None,
    )


async def _focus_edges(rig: Rig) -> list[str]:
    async with rig.driver.session() as session:
        result = await session.run(
            f"MATCH (:User {{uid: $owner}})-[:{RelationshipName.FOCUSES_ON.value}]->(t) "
            "RETURN t.uid AS uid",
            owner=OWNER,
        )
        return [row["uid"] async for row in result]


async def test_a_line_ticked_and_unticked_in_the_vault_moves_the_read_not_the_edge(
    rig: Rig,
) -> None:
    rig.note.write_text(FRONTMATTER + "- [ ] Vacuum\n", encoding="utf-8")
    await rig.sync()
    await rig.sync()  # the 🆔 the first sync wrote is re-ingested
    ((task_uid, _),) = await rig.owned_tasks()
    line = next(ln for ln in rig.note.read_text(encoding="utf-8").splitlines() if "🆔" in ln)
    moved = await build_production_backends(rig.driver)["users_backend"].move_focus(
        OWNER, task_uid, EntityType.TASK, now_utc()
    )
    assert moved.is_ok and moved.value is not None and moved.value["is_focus"], moved
    assert await _focus_as_each_reader_sees_it(rig, task_uid) == (task_uid, task_uid, task_uid)

    rig.note.write_text(FRONTMATTER + line.replace("- [ ]", "- [x]") + "\n", encoding="utf-8")
    await rig.sync()

    assert await rig.owned_tasks() == [(task_uid, EntityStatus.COMPLETED.value)]
    assert await _focus_as_each_reader_sees_it(rig, task_uid) == (None, None, None)
    assert await _focus_edges(rig) == [task_uid]

    done_line = next(ln for ln in rig.note.read_text(encoding="utf-8").splitlines() if "🆔" in ln)
    rig.note.write_text(FRONTMATTER + done_line.replace("- [x]", "- [ ]") + "\n", encoding="utf-8")
    await rig.sync()

    assert await rig.owned_tasks() == [(task_uid, EntityStatus.ACTIVE.value)]
    assert await _focus_as_each_reader_sees_it(rig, task_uid) == (task_uid, task_uid, task_uid)

    await cancel_in_skuel(rig, task_uid)
    assert await _focus_as_each_reader_sees_it(rig, task_uid) == (None, None, None)
    await reopen_in_skuel(rig, task_uid)
    assert await _focus_as_each_reader_sees_it(rig, task_uid) == (task_uid, task_uid, task_uid)
    assert await _focus_edges(rig) == [task_uid]
