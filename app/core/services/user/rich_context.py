"""
Context-First rich-context accessors
====================================

THE shared access path for ``UserContext.entities_rich`` — the MEGA-QUERY's
``{"entity": <the node's model>, "graph_context": {...}}`` items. The executor read
each node as its model (ADR-092), so a hit here is the model a backend read would
answer.

Context-First Pattern: UserContext is the source of truth for user state.
Services consume context data when available and fall back to Neo4j only when
an entity is not in context. A caller names its kind with a literal key, so the
item it gets back is typed by that kind's model:
``rich_model(rich_items(context).get("habits", []), uid)`` is a ``Habit | None``.

See: /docs/architecture/UNIFIED_USER_ARCHITECTURE.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from core.models.entity import Entity
    from core.ports.query_types import EntitiesRich, RichEntityItem
    from core.services.user import UserContext


def rich_items(user_context: UserContext | None) -> EntitiesRich:
    """The context's ``entities_rich``; no kind at all for no context, so the caller's
    lookup misses and it falls back to Neo4j."""
    if user_context is None:
        return {}
    return user_context.entities_rich


def find_rich_item[T: Entity](
    items: Iterable[RichEntityItem[T]], uid: str
) -> RichEntityItem[T] | None:
    """The rich item (entity + graph_context) whose entity is ``uid``, or None."""
    for item in items:
        if item["entity"].uid == uid:
            return item
    return None


def rich_model[T: Entity](items: Iterable[RichEntityItem[T]], uid: str) -> T | None:
    """Context-First entity lookup: the model the rich context holds for ``uid``, or None."""
    item = find_rich_item(items, uid)
    return item["entity"] if item is not None else None


def rich_graph_context[T: Entity](
    items: Iterable[RichEntityItem[T]], uid: str
) -> dict[str, Any] | None:  # boundary: the statement's neighbourhood columns
    """The non-empty ``graph_context`` the rich context holds for ``uid``, or None."""
    item = find_rich_item(items, uid)
    if item is None:
        return None
    return item["graph_context"] or None


def rich_graph_uids(graph_ctx: dict[str, Any], key: str) -> list[str]:
    """Extract non-empty ``uid`` values from a graph_context neighbor list."""
    return [n["uid"] for n in graph_ctx.get(key, []) if n and n.get("uid")]


def rich_entities(user_context: UserContext) -> Iterator[Entity]:
    """Every model ``entities_rich`` holds, kind by kind (the engaged-Ku window included)."""
    rich = user_context.entities_rich
    for task in rich.get("tasks", []):
        yield task["entity"]
    for goal in rich.get("goals", []):
        yield goal["entity"]
    for habit in rich.get("habits", []):
        yield habit["entity"]
    for event in rich.get("events", []):
        yield event["entity"]
    for choice in rich.get("choices", []):
        yield choice["entity"]
    for principle in rich.get("principles", []):
        yield principle["entity"]
    for path in rich.get("learning_paths", []):
        yield path["entity"]
    for step in rich.get("path_steps", []):
        yield step["entity"]
    for ku in rich.get("ku", []):
        yield ku["entity"]


def rich_activity_entities(user_context: UserContext) -> dict[str, list[Entity]]:
    """The six activity kinds' models, keyed as ``entities_rich`` keys them (``"tasks"`` …
    ``"principles"``); a kind the context holds no list for maps to an empty one."""
    rich = user_context.entities_rich
    return {
        "tasks": [item["entity"] for item in rich.get("tasks", [])],
        "goals": [item["entity"] for item in rich.get("goals", [])],
        "habits": [item["entity"] for item in rich.get("habits", [])],
        "events": [item["entity"] for item in rich.get("events", [])],
        "choices": [item["entity"] for item in rich.get("choices", [])],
        "principles": [item["entity"] for item in rich.get("principles", [])],
    }


def rich_entity_titles(user_context: UserContext | None) -> dict[str, str]:
    """Every title the rich context carries, by uid.

    Reads the rich items of every domain in ``entities_rich`` (the engaged-Ku
    window included), the learner's knowledge units (``knowledge_units_rich``) and
    the path steps the context names — the active engagements
    (``active_path_steps_rich``), the steps in progress (``current_path_steps``) and
    the mastered ones (``mastered_path_steps``). An item without a title contributes
    nothing, so a reader falls back to its own text for that uid. A uid outside the
    context — a Ku the user has not engaged — is absent, and the caller reads it
    from the graph.
    """
    titles: dict[str, str] = {}
    if user_context is None:
        return titles

    def _take(uid: object, title: object) -> None:
        if uid and title:
            titles[str(uid)] = str(title)

    for entity in rich_entities(user_context):
        _take(entity.uid, entity.title)
    for uid, ku_item in user_context.knowledge_units_rich.items():
        _take(uid, ku_item["ku"].title)
    for step_item in user_context.active_path_steps_rich:
        _take(step_item["step"].uid, step_item["step"].title)
    for current in user_context.current_path_steps:
        _take(current.get("uid"), current.get("title"))
    for mastered in user_context.mastered_path_steps:
        _take(mastered.get("uid"), mastered.get("title"))
    return titles
