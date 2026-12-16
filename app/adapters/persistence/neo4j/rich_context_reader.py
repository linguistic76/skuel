"""
Rich context reader — every node the rich context carries, read once as its model
================================================================================

``RICH_CONTEXT_STATEMENTS`` return each node they select as its property map
(``properties(n)``) beside the neighbourhood columns the statement chose for it.
``read_rich_context_nodes`` reads each of those maps through the persistence
mapper (``from_neo4j_node``) as the node's model, in place in the merged
``mega_data`` map, so ``core/`` never receives a node's property map (ADR-092).

A node the mapper refuses is left out of its list and named once in
``mega_data["unread_rich_nodes"]`` (its kind, uid, title, the refusal and its place
in the list); the mapper logged the refusal at ERROR as it raised it. A node whose
uid is empty is refused the same way, logged here: the mapper reads an empty string
as a uid, and every reader of the context finds a node by its uid. So is a node
whose stored ``entity_type`` names another type (a ``:Task`` holding ``'goal'``),
which the model refuses at construction. The context still builds: one node with a
value its type cannot hold does not take the user's whole context with it.

See: /docs/decisions/ADR-092-one-model-one-reader.md
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from adapters.persistence.neo4j.neo4j_mapper import UnreadableStoredValueError, from_neo4j_node
from core.models.choice.choice import Choice
from core.models.enums.entity_enums import EntityType
from core.models.event.event import Event
from core.models.goal.goal import Goal
from core.models.habit.habit import Habit
from core.models.ku.ku import Ku
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.path_step import PathStep
from core.models.principle.principle import Principle
from core.models.task.task import Task
from core.ports.query_types import UnreadRichNode
from core.utils.logging import get_logger
from core.utils.type_converters import read_enum_value

if TYPE_CHECKING:
    from core.models.entity import Entity

logger = get_logger(__name__)

_NO_UID = "has no uid"

# The activity kinds: ``entities.<key>`` items, each ``{entity: <node>, graph_context}``.
_ACTIVITY_KINDS: tuple[tuple[str, EntityType, type[Entity]], ...] = (
    ("tasks", EntityType.TASK, Task),
    ("goals", EntityType.GOAL, Goal),
    ("habits", EntityType.HABIT, Habit),
    ("events", EntityType.EVENT, Event),
    ("choices", EntityType.CHOICE, Choice),
    ("principles", EntityType.PRINCIPLE, Principle),
)

# The curriculum kinds: ``rich.<key>`` items, each holding its node under ``<node key>``.
_CURRICULUM_KINDS: tuple[tuple[str, str, EntityType, type[Entity]], ...] = (
    ("knowledge", "ku", EntityType.KU, Ku),
    ("learning_paths", "path", EntityType.LEARNING_PATH, LearningPath),
    ("path_steps", "step", EntityType.PATH_STEP, PathStep),
)

# ``entities.learning_paths`` / ``entities.path_steps`` are the curriculum statement's
# ``rich.learning_paths`` / ``rich.path_steps`` items again, the node under ``entity``.
_CURRICULUM_ENTITY_KEYS: tuple[tuple[str, str], ...] = (
    ("learning_paths", "path"),
    ("path_steps", "step"),
)


def _stored_kind(stored: object) -> EntityType | None:
    """The member a stored ``entity_type`` reads as, by the mapper's own rule
    (``read_enum_value``: a value, a name, an alias); ``None`` for no value, or one the
    mapper refuses itself."""
    if not isinstance(stored, str):
        return None
    try:
        return read_enum_value(stored, EntityType, may_be_absent=True)
    except ValueError:
        return None


def _read_items(
    items: list[dict[str, Any]],  # boundary: the statement's {<node key>: properties(n), …} rows
    node_key: str,
    kind: EntityType,
    model_class: type[Entity],
    unread: list[UnreadRichNode],
) -> list[dict[str, Any]]:  # boundary: the same rows, each node read as its model
    """Each item with its node read as ``model_class``; a refused node is left out and
    named in ``unread`` with its place in ``items``. Refused: a stored value the mapper
    refuses, an empty uid, or a stored ``entity_type`` other than ``kind``."""
    read: list[dict[str, Any]] = []  # boundary: the rows this returns
    for position, item in enumerate(items):
        props = item[node_key]
        title = props.get("title")
        stored_type = props.get("entity_type")
        stored_kind = _stored_kind(stored_type)
        if stored_kind is not None and stored_kind is not kind:
            # Another EntityType: the model refuses it at construction, as a ValueError,
            # not a refusal of one stored value.
            reason = f"is stored with entity_type={stored_type!r}, not {kind.value!r}"
            uid = str(props.get("uid") or "")
            logger.error(f"A {kind} node in the rich context {reason}", uid=uid)
        else:
            try:
                model = from_neo4j_node(props, model_class)
            except UnreadableStoredValueError as refusal:
                reason = refusal.describe()
                uid = str(refusal.uid or props.get("uid") or "")
            else:
                if model.uid:
                    read.append({**item, node_key: model})
                    continue
                reason, uid = _NO_UID, ""
                logger.error(
                    f"A {kind} node in the rich context {_NO_UID}", stored_keys=sorted(props)
                )
        unread.append(
            UnreadRichNode(
                kind=kind,
                uid=uid,
                title=title if isinstance(title, str) else None,
                reason=reason,
                position=position,
            )
        )
    return read


def read_rich_context_nodes(
    mega_data: dict[str, Any],  # boundary: the merged map execute_mega_query returns
) -> None:
    """Read every node map in ``mega_data`` as its model, in place.

    The nine kinds: the six activity lists under ``entities`` and the knowledge,
    learning-path and path-step lists under ``rich``. ``entities.learning_paths`` and
    ``entities.path_steps`` hold the same models as their ``rich`` lists, so each
    node is read once. Sets ``mega_data["unread_rich_nodes"]``, a tuple of
    ``UnreadRichNode``: the nodes the mapper refused, in the order read.
    """
    unread: list[UnreadRichNode] = []
    entities = mega_data.get("entities")
    rich = mega_data.get("rich")
    if isinstance(entities, dict):
        for key, kind, model_class in _ACTIVITY_KINDS:
            if key in entities:
                entities[key] = _read_items(entities[key], "entity", kind, model_class, unread)
    if isinstance(rich, dict):
        for key, node_key, kind, model_class in _CURRICULUM_KINDS:
            if key in rich:
                rich[key] = _read_items(rich[key], node_key, kind, model_class, unread)
        if isinstance(entities, dict):
            for key, node_key in _CURRICULUM_ENTITY_KEYS:
                if key in entities and key in rich:
                    entities[key] = [
                        {"entity": item[node_key], "graph_context": item["graph_context"]}
                        for item in rich[key]
                    ]
    mega_data["unread_rich_nodes"] = tuple(unread)
