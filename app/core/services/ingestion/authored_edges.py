"""
Authored-Edge Fingerprint
=========================

The edge set a file's registered frontmatter fields declare, in the form the
file's ``IngestionMetadata`` row stores and the refresh pass diffs.

A re-ingest MERGEs every edge the file declares; the fingerprint recorded at
the previous ingest is what makes a *dropped* declaration visible. The diff
``prior - current`` is exactly the set of edges this file authored but omits
from its current frontmatter — and nothing else: an edge of the same type
written by an app door (lateral routes, prerequisite approval, exercise
curriculum links) is not in the file's fingerprint and is never touched. An
edge MERGEd by both a file and an app door is one edge; the file's retraction
deletes it — the vault is the author (ADR-070 Decision 10). Two edges of that
diff are left alone: one whose opposite the file now declares, which the link
statement has already replaced (``retracted_edges``), and one another file of the
same sync declares from its other end (``stored_edge``).

The previous fingerprint also tells a line the file merely still holds from one
written since. Where the edge a line writes takes another's place, the old line
leaves the other edge standing: the app moved it (``already_named_targets``;
ADR-070 Decision 11, point 8).

Scope is the entity's registered relationship fields
(``EntityIngestionConfig.relationship_config``) — the same fields the
relationship template reads, so the fingerprint and the write cannot drift.

Key form: ``{rel_type}|{direction}|{target_uid}``. ``|`` is not part of any
uid or relationship type (separator grammar), so the key splits unambiguously.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.ingestion.ingestion_types import AuthoredEdge, EdgeDirection
from core.models.relationship_names import RelationshipName
from core.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from core.ingestion.ingestion_types import RelationshipConfig

logger = get_logger("skuel.services.ingestion.authored_edges")

_KEY_SEPARATOR = "|"
_DIRECTIONS: frozenset[str] = frozenset({"incoming", "outgoing"})


def _edge_direction(rel_info: RelationshipConfig) -> EdgeDirection:
    """The pattern the relationship template writes for this field."""
    return "incoming" if rel_info.get("direction") == "incoming" else "outgoing"


def _declared_targets(value: object) -> list[str]:
    """The target uids a prepared field value can create edges for.

    Mirrors the relationship template's read of the same value: a string is one
    target, a list its elements. A non-string element or an empty string can
    match no node and authors nothing.
    """
    if isinstance(value, str):
        candidates: list[object] = [value]
    elif isinstance(value, list | tuple | set):
        candidates = list(value)
    else:
        return []
    return [target for target in candidates if isinstance(target, str) and target]


def authored_edge_fingerprint(
    entity_data: Mapping[str, object],
    relationship_config: Mapping[str, RelationshipConfig] | None,
) -> list[str]:
    """Sorted, de-duplicated keys for every edge the prepared entity declares.

    Computed from the prepared ``entity_data`` over the registered relationship
    fields only — the precondition (a field is registered) is the guard, not a
    list of types. Two declarations of one target are one edge (MERGE), so the
    key set is a set.
    """
    if not relationship_config:
        return []
    keys: set[str] = set()
    for field_name, rel_info in relationship_config.items():
        direction = _edge_direction(rel_info)
        for target_uid in _declared_targets(entity_data.get(field_name)):
            keys.add(_KEY_SEPARATOR.join((rel_info["rel_type"], direction, target_uid)))
    return sorted(keys)


def parse_authored_edge(key: str) -> AuthoredEdge | None:
    """Decode one fingerprint key; ``None`` when it names no edge the template
    writes (unknown relationship type or direction) — such a key can address
    no edge, so the caller skips it rather than failing the sync."""
    parts = key.split(_KEY_SEPARATOR, 2)
    if len(parts) != 3 or not all(parts):
        return None
    rel_type_name, direction, target_uid = parts
    rel_type = RelationshipName.from_string(rel_type_name)
    if rel_type is None or direction not in _DIRECTIONS:
        return None
    return AuthoredEdge(
        rel_type=rel_type,
        direction="incoming" if direction == "incoming" else "outgoing",
        target_uid=target_uid,
    )


def _opposite_key(edge: AuthoredEdge) -> str | None:
    """The key of the edge that takes ``edge``'s place between the same two nodes, and
    runs the other way; ``None`` for a type nothing replaces."""
    opposite = edge.rel_type.replaces_reverse()
    if opposite is None:
        return None
    direction = "outgoing" if edge.direction == "incoming" else "incoming"
    return _KEY_SEPARATOR.join((opposite.value, direction, edge.target_uid))


def stored_edge(source_uid: str, edge: AuthoredEdge) -> tuple[str, RelationshipName, str]:
    """The stored edge a file's declaration names, as start, type and end: what two
    files that declare one edge from its two ends have in common."""
    if edge.direction == "incoming":
        return edge.target_uid, edge.rel_type, source_uid
    return source_uid, edge.rel_type, edge.target_uid


def retracted_edges(prior: Iterable[str], current: Iterable[str]) -> list[AuthoredEdge]:
    """The edges the previous ingest authored that the current declaration
    drops — decoded for the delete primitive, in key order.

    An edge whose place the current declaration gives to its opposite
    (``RelationshipName.replaces_reverse``) is not one of them: the statement that
    wrote the opposite deleted it, and a second delete would take a link made since.

    A dropped key that names no edge is skipped with a warning: the edge it once
    recorded is not retracted, and the caller re-stamps the row without the key, so
    the warning is the only trace that a stored edge of a retired type may remain.
    """
    declared = set(current)
    dropped = sorted(set(prior) - declared)
    edges: list[AuthoredEdge] = []
    for key in dropped:
        edge = parse_authored_edge(key)
        if edge is None:
            logger.warning(
                "Authored-edge key names no edge the ingestion writes; "
                "the edge it recorded is not retracted",
                extra={"authored_edge_key": key},
            )
            continue
        if _opposite_key(edge) in declared:
            continue
        edges.append(edge)
    return edges


def already_named_targets(
    prior: Iterable[str], relationship_config: Mapping[str, RelationshipConfig]
) -> dict[str, list[str]]:
    """Field → the targets the previous ingest already named under it, for each field
    whose edge takes another link's place (``RelationshipName.replaces_reverse``).

    What tells a line the file merely still holds from one its author has written since.
    The relationship template writes the first only where the other link is not there: a
    choice the app has moved from "Informed by" to "Went against" stays moved, though its
    file still names the principle as informing it.
    """
    named: dict[str, list[str]] = {}
    for field_name, rel_info in relationship_config.items():
        if RelationshipName(rel_info["rel_type"]).replaces_reverse() is None:
            continue
        head = _KEY_SEPARATOR.join((rel_info["rel_type"], _edge_direction(rel_info), ""))
        targets = [key.removeprefix(head) for key in prior if key.startswith(head)]
        if targets:
            named[field_name] = targets
    return named


def goals_losing_contributions(edges: Iterable[AuthoredEdge]) -> list[str]:
    """The goals a retraction takes a contribution from — its outgoing CONTRIBUTES_TO_GOAL targets.

    Only a task or an event authors that edge outgoing, so every target is a goal
    whose tally the retraction changes; the caller announces them, since nothing
    can find them from the contributor once the edge is gone.
    """
    return [
        edge.target_uid
        for edge in edges
        if edge.rel_type is RelationshipName.CONTRIBUTES_TO_GOAL and edge.direction == "outgoing"
    ]


def goals_losing_habits(edges: Iterable[AuthoredEdge], source_uid: str) -> list[str]:
    """The goals a retraction takes a supporting habit from — its SUPPORTS_GOAL edges' goals.

    A habit file authors ``SUPPORTS_GOAL`` outgoing, so its target is the goal; a goal
    file authors it incoming (``connections.supporting_habits``), so the goal is the
    file's own ``source_uid``. A principle authors the same edge type; its goal is named
    too, and the recompute, which counts habits only, writes nothing for it. The caller
    announces them, since nothing can find them from the habit once the edge is gone.
    """
    return [
        edge.target_uid if edge.direction == "outgoing" else source_uid
        for edge in edges
        if edge.rel_type is RelationshipName.SUPPORTS_GOAL
    ]


__all__ = [
    "already_named_targets",
    "authored_edge_fingerprint",
    "goals_losing_contributions",
    "goals_losing_habits",
    "parse_authored_edge",
    "retracted_edges",
    "stored_edge",
]
