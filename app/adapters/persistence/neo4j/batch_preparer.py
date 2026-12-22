"""
Batch data preparation for Neo4j ingestion.

Pure functions that transform domain entities into Neo4j-ready dictionaries.
Extracted from CypherExecutor to separate data transformation from database execution.

CONNECTION DATA FLOW:
    1. YAML frontmatter → the ingestion preparer flattens ``connections`` to dotted
       keys on the entity dict (``connections.enables``; Neo4j stores no maps)
    2. HERE: the relationship keys are set aside, the rest is checked against the
       node's class and serialized as ``_node_props``, and the keys ride on the item
    3. BulkUpsertBackend: writes the node from ``_node_props``
    4. Cypher template: creates the graph edges via FOREACH + MERGE
    5. Result: edges exist in the graph; the keys are not node properties
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
from typing import Any

from pydantic_core import to_jsonable_python
from starlette.responses import JSONResponse

from adapters.persistence.neo4j.neo4j_mapper import (
    Neo4jGenericMapper,
    UnreadableStoredValueError,
    UnstorableValueError,
    read_stored_fields,
    to_neo4j_patch,
    unwrap_mapping_proxy,
    with_create_stamps,
    without_embedding_props,
)


class UnsendableValueError(UnstorableValueError):
    """A value its field reads that no JSON answer could send once it is stored.

    The mapper stores a dict, or a list, set or tuple holding one, as JSON text, and
    reads a value authored as JSON text the same way; Python's JSON writes and reads
    back more than a JSON answer sends: ``NaN`` and the
    infinities, a lone surrogate, nesting past the serializer's depth. Read, the model
    holds the value, and an answer that sends the model fails. ``prepare_batch_items``
    refuses the file that holds it, as the form-submission door refuses such an answer
    (``json_response_carries``).
    """

    def describe(self) -> str:
        return (
            f"{self.entity_class} {self.uid!r}: {self.field}={self.value!r:.80} "
            f"cannot be stored: no JSON answer can send it ({self.reason})"
        )


def _why_no_answer_sends(key: str, held: object) -> str | None:  # boundary: a field's value
    """Why no JSON answer could send ``held``, a model's ``key``, or None when one can.

    The value is placed as the search hub's answer holds it (``/api/search/unified``
    sends each of its ``top_results`` whole: the result holds its entity, the entity
    the field), since the serializer's depth counts from the answer's top, and built
    as every JSON answer is: ``to_jsonable_python`` with the answers' fallback, then
    Starlette's ``JSONResponse``.
    """
    placed = {"top_results": [{"entity": {key: held}}]}
    try:
        JSONResponse(content=to_jsonable_python(placed, fallback=unwrap_mapping_proxy))
    except (ValueError, RecursionError) as error:
        return str(error)
    return None


def _unsendable(
    authored: dict[str, Any],  # boundary: a prepared vault file's node properties
    stored: dict[str, Any],  # boundary: the same, serialized by ``to_neo4j_patch``
    entity_class: type,
) -> UnsendableValueError | None:
    """The first field stored as JSON text whose value no answer could send, if any.

    The model is read from the stored properties, as the read will read them once the
    upsert has stamped the node (``with_create_stamps``). A field
    is JSON text when its stored value is a string the read holds as a mapping or a
    collection: the mapper's serialization of a dict, or of a collection holding one,
    and a value authored as JSON text, which the read parses the same way. Each is
    checked as the model holds it. A file whose properties do not read as its model is
    not this check's to refuse, but one whose model no read can build, a value nested past
    what its construction copies, is refused (``_too_deep_to_read``).
    """
    try:
        model: object = Neo4jGenericMapper.from_node(
            with_create_stamps(stored, entity_class), entity_class
        )
    except UnreadableStoredValueError:
        return None
    except RecursionError:
        too_deep = _too_deep_to_read(authored, stored, entity_class)
        if too_deep is None:
            raise
        return too_deep
    for key, value in stored.items():
        held = getattr(model, key, None)
        if not isinstance(value, str) or not isinstance(held, Mapping | list | tuple | set):
            continue
        reason = _why_no_answer_sends(key, held)
        if reason is not None:
            return UnsendableValueError(
                entity_class, authored.get("uid"), key, authored[key], reason
            )
    return None


def _too_deep_to_read(
    authored: dict[str, Any],  # boundary: a prepared vault file's node properties
    stored: dict[str, Any],  # boundary: the same, serialized by ``to_neo4j_patch``
    entity_class: type,
) -> UnsendableValueError | None:
    """The refusal of a file whose model no read can build, or None when no field is why.

    Its construction ran past the interpreter's recursion limit copying a value nested
    deeper than any answer's serializer goes. Each field stored as text is read alone by
    its own field's rule (``read_stored_fields``), so a text field stays text; the field
    named is the first the read holds as a mapping or a collection that no answer sends,
    or whose own read runs past the limit.
    """
    declared = {entity_field.name for entity_field in fields(entity_class)}
    for key, value in stored.items():
        if not isinstance(value, str) or key not in declared:
            continue
        try:
            held = read_stored_fields(stored, entity_class, (key,)).get(key)
        except UnreadableStoredValueError:
            continue
        except RecursionError:
            reason: str | None = "it nests deeper than a read can hold"
        else:
            if not isinstance(held, Mapping | list | tuple | set):
                continue
            reason = _why_no_answer_sends(key, held)
        if reason is not None:
            return UnsendableValueError(
                entity_class, authored.get("uid"), key, authored[key], reason
            )
    return None


def prepare_batch_items(
    entities: list[dict[str, Any]],  # boundary: prepared vault files, one dict each
    entity_class: type,
    rel_config: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[UnstorableValueError]]:  # boundary: batch items
    """
    Full pipeline: convert entities to Neo4j-ready dicts with connection handling.

    Steps:
        1. Drop the embedding writer's properties: they never ride in an entity payload.
        2. Set the relationship-config keys aside (the edge sources the Cypher template
           consumes), and serialize the rest with ``to_neo4j_patch`` against
           ``entity_class``, the class its node is read as. An entity holding a key
           that names no field of the class, a value that read would refuse, or a
           value stored as JSON text that no JSON answer could send, is left out and
           returned among the refusals.
        3. Put the relationship keys back on the item; with ``rel_config``, each item
           also gets ``_node_props``, the item without them, for node storage.

    A file's connections arrive as dotted keys (``connections.enables``) already:
    the ingestion preparer flattens them (``core/services/ingestion/preparer.py``).

    Args:
        entities: Prepared entity dicts, one per file
        entity_class: The model class the entities' nodes are read as
        rel_config: Relationship configuration dict. Keys are connection field names
            (e.g. "connections.enables"), each an edge source, never a node property.

    Returns:
        The items ready for CypherExecutor.execute_batch(), and one refusal for each
        entity left out
    """
    connection_keys = set(rel_config or ())
    items = []
    refusals: list[UnstorableValueError] = []
    for entity in entities:
        # The bulk template is ``MERGE … ON MATCH SET n += props``: the embedding
        # writer's properties must never ride in an entity payload (a null under
        # ``+=`` removes the stored vector).
        authored = without_embedding_props(entity)
        edge_sources = {k: v for k, v in authored.items() if k in connection_keys}
        node_part = {k: v for k, v in authored.items() if k not in connection_keys}
        try:
            item = to_neo4j_patch(node_part, entity_class, uid=entity.get("uid"))
        except UnstorableValueError as refusal:
            refusals.append(refusal)
            continue
        unsendable = _unsendable(node_part, item, entity_class)
        if unsendable is not None:
            refusals.append(unsendable)
            continue
        if rel_config is None:
            items.append(item)
            continue
        # The template reads each edge source as ``coalesce(item.`key`, [])``; the node
        # is written from ``_node_props`` alone, so no edge source becomes a property.
        items.append({**item, **edge_sources, "_node_props": item})
    return items, refusals
