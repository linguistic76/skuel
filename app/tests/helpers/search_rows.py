"""Build the rows the search reads answer, for tests that stand in for one.

``VectorSearchBackend.query_vector_index`` / ``query_fulltext_index`` answer
``IndexHit``s, each holding the node's model, and ``Neo4jVectorSearchService.hybrid_search``
answers ``HybridSearchHit``s; a domain's ``graph_aware_faceted_search`` answers
``SearchHit``s, and the search router's text sweep and body fold answer ``SearchCard``s.
A test names the model class an index hit holds, or the kind a search hit's model is;
nothing here reads a kind from a uid.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import EntityType
from core.models.ku.ku import Ku
from core.models.user_owned_entity import UserOwnedEntity
from core.ports.query_types import GraphNeighbour, HybridSearchHit, IndexHit, SearchCard, SearchHit

#: The owner a user-owned search hit is given when a test names none.
HIT_OWNER = "user_search_rows"


def index_entity(
    uid: str,
    title: str | None = None,
    *,
    model: type[Entity] = Ku,
    **fields: Any,  # boundary: the model's own fields, of whatever type each holds
) -> Entity:
    """The model a hit holds: ``model`` with ``uid`` and a title (the uid when none is given)."""
    return model(uid=uid, title=uid if title is None else title, **fields)


def index_hit(
    uid: str,
    score: float,
    title: str | None = None,
    *,
    model: type[Entity] = Ku,
    **fields: Any,  # boundary: the model's own fields, as above
) -> IndexHit:
    """An index read's hit on ``uid`` at ``score``."""
    return IndexHit(entity=index_entity(uid, title, model=model, **fields), score=score)


def hybrid_hit(
    uid: str,
    score: float,
    title: str | None = None,
    *,
    matched_vector: bool = True,
    matched_fulltext: bool = True,
    model: type[Entity] = Ku,
    **fields: Any,  # boundary: the model's own fields, as above
) -> HybridSearchHit:
    """A hybrid search's hit on ``uid`` at its fused ``score``, found by the halves named."""
    return HybridSearchHit(
        entity=index_entity(uid, title, model=model, **fields),
        score=score,
        matched_vector=matched_vector,
        matched_fulltext=matched_fulltext,
    )


def search_hit(
    kind: EntityType | str,
    uid: str,
    title: str | None = None,
    *,
    graph_context: Mapping[str, tuple[GraphNeighbour, ...]] | None = None,
    row_facts: Mapping[str, str | None] | None = None,
    **fields: Any,  # boundary: the model's own fields, as above
) -> SearchHit:
    """A faceted search's hit: the model of ``kind`` (owned by ``HIT_OWNER`` when it is a
    user-owned kind and no ``user_uid`` is given), with its neighbours and row facts."""
    model = ENTITY_TYPE_CLASS_MAP[EntityType(kind)]
    if issubclass(model, UserOwnedEntity):
        fields.setdefault("user_uid", HIT_OWNER)
    return SearchHit(
        entity=index_entity(uid, title, model=model, **fields),
        graph_context=dict(graph_context or {}),
        row_facts=row_facts,
    )


def search_card(
    kind: EntityType | str,
    uid: str,
    title: str = "",
    *,
    description: str | None = None,
    match_reason: str | None = None,
) -> SearchCard:
    """A card of a ``kind`` result: what the text sweep or the body fold shows."""
    return SearchCard(
        uid=uid,
        title=title,
        kind=EntityType(kind).value,
        description=description,
        match_reason=match_reason,
    )
