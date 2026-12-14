# skuel-lint: disable-file=SKUEL005 -- fail-soft read-projection; entities returned unchanged on lookup failure (derived field is best-effort, not a propagated error)
"""The derived entity→Goal read-projection shared by Tasks, Habits and Events.

A task (``CONTRIBUTES_TO_GOAL``), habit (``SUPPORTS_GOAL``) or event
(``CONTRIBUTES_TO_GOAL``) is linked to its goals by a graph edge, not a stored
property. The in-memory scorers read one goal uid off the frozen model, so each
domain's search service projects it at fetch time through
:func:`enrich_with_goal_links` — one function, so the three cannot drift apart. The
graph is the single source of truth; the projected field is never written back.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models.entity import Entity
    from core.utils.result_simplified import Result


def pick_goal(goal_uids: list[str], active_goal_uids: list[str] | None) -> str:
    """Return the best goal UID for scoring: prefer an active goal, else first."""
    if active_goal_uids:
        active_set = set(active_goal_uids)
        for uid in goal_uids:
            if uid in active_set:
                return uid
    return goal_uids[0]


async def enrich_with_goal_links[E: Entity](
    entities: list[E],
    read_links: Callable[[list[str]], Awaitable[Result[dict[str, list[str]]]]],
    with_goal: Callable[[E, str], E],
    active_goal_uids: list[str] | None = None,
) -> list[E]:
    """Return ``entities`` with their derived goal uid populated.

    ``read_links`` is the domain backend's batch edge read (``get_goal_links_for_tasks``
    and its siblings), mapping each linked entity's uid to its goal uids;
    ``with_goal`` returns a copy of a (frozen) entity carrying one goal uid in the
    domain's projected field. A linked entity carries an active goal when it has one
    (:func:`pick_goal`), so the priority scorer sees the active goal rather than an
    arbitrary inactive one. An entity with no edge,
    and every entity when the read fails, comes back unchanged.
    """
    if not entities:
        return entities
    links = await read_links([entity.uid for entity in entities])
    if links.is_error or not links.value:
        return entities
    link_map = links.value
    return [
        with_goal(entity, pick_goal(link_map[entity.uid], active_goal_uids))
        if entity.uid in link_map
        else entity
        for entity in entities
    ]
