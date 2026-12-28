"""
Endpoint Queries — what a node IS, who OWNS it, whether it is PUBLISHED, and the write
==================================================================================

The three batched reads the link-edge guard (``core/services/mixins/link_edge_guard.py``)
decides with, and the write that re-asserts its rule. Two backends serve the reads —
the domain backends (``_RelationshipCrudMixin.get_node_labels_batch`` /
``get_owner_uids_batch`` / ``get_published_uids_batch``) and the ingestion write
backend, whose vault door admits frontmatter targets by the same rule — so the Cypher
lives here once: a second copy of "who owns this node" is how a check that reads one
spelling of ownership drifts from one that reads three.

A uid is bound through ``build_uid_anchor``: one index seek per label a uid can name —
``:Entity``, ``:User``, ``:Group`` — instead of a label-less match, which scans every
node in the graph once per uid. The labels read still sees a User or a Group, so a
link door handed one refuses it as the wrong kind; a uid naming a node of any other
label (a session, a log row) reads as no node, which every caller refuses alike.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from adapters.persistence.neo4j.query.cypher import build_publication_clause
from adapters.persistence.neo4j.query.cypher._helpers import validate_identifier
from adapters.persistence.neo4j.query.cypher.crud_queries import build_owner_uids_expression
from core.models.enums.neo_labels import NeoLabel

if TYPE_CHECKING:
    from core.models.relationship_names import RelationshipName

# The labels a uid is looked up under. :Entity is every domain node; :User and :Group
# are the uid-bearing nodes outside it that an edge joins to an entity.
_UID_LABELS: Final = (NeoLabel.ENTITY, NeoLabel.USER, NeoLabel.GROUP)


def build_uid_anchor(alias: str, uid_expression: str, own_label: NeoLabel | None = None) -> str:
    """A ``CALL`` subquery binding ``alias`` to the node ``uid_expression`` names.

    One ``UNION`` branch per label in ``_UID_LABELS``, plus ``own_label`` when it is
    not one of them (a backend whose nodes live outside ``:Entity`` reads its own),
    so each branch is an index seek. Binds no row when the uid names none of them.

    Args:
        alias: the variable the node is bound to after the subquery.
        uid_expression: ``$uid`` for a parameter, or a variable already in scope —
            which the subquery imports.
        own_label: the calling backend's label.
    """
    validate_identifier(alias, context="anchor alias")
    labels = list(_UID_LABELS)
    if own_label is not None and own_label not in labels:
        labels.append(own_label)
    scope = "" if uid_expression.startswith("$") else uid_expression
    if scope:
        validate_identifier(scope, context="uid variable")
    branches = "\n    UNION\n".join(
        f"    MATCH ({alias}:{label.value} {{uid: {uid_expression}}}) RETURN {alias}"
        for label in labels
    )
    return f"CALL ({scope}) {{\n{branches}\n}}"


# uid -> labels; a uid that names no node is absent from the result.
NODE_LABELS_BATCH_QUERY: Final = f"""
UNWIND $uids AS uid
{build_uid_anchor("n", "uid")}
RETURN uid, labels(n) AS labels
"""

# uid -> owning user uids, for owned nodes only. Ownership is spelled three ways in
# this graph — ``n.user_uid`` (UserOwnedEntity), ``n.owner_uid`` (Group) and
# ``(:User)-[:OWNS]->(n)`` — and all three are read. A node with none of them (shared
# curriculum) is absent from the result, which is what lets a caller say "must match if
# owned, allowed if shared" without listing which types are user-owned.
OWNER_UIDS_BATCH_QUERY: Final = f"""
UNWIND $uids AS uid
{build_uid_anchor("n", "uid")}
OPTIONAL MATCH (owner:{NeoLabel.USER.value})-[:OWNS]->(n)
WITH uid, n, collect(DISTINCT owner.uid) AS owns_uids
WITH uid, [o IN owns_uids + [n.user_uid, n.owner_uid] WHERE o IS NOT NULL] AS owners
WHERE size(owners) > 0
RETURN uid, owners
"""

# uid -> present when the node passes THE publication predicate; a uid that names no
# node, or a node explicitly marked draft, is absent. Absence is the refusal, so a
# reader that answers nothing admits nothing. The guard asks it of unowned far ends
# only: publication is a property of shared content, not of a user's own entities.
# Bound to ``:Entity`` (the uid index): every label a link door admits is an Entity
# label, so a node outside it fails the kind check first — and reads unpublished if
# it ever did not, which refuses rather than admits. The guarded write below composes
# the same clause over its far node.
_PUBLISHED_CLAUSE, PUBLISHED_UIDS_BATCH_PARAMS = build_publication_clause("n")
PUBLISHED_UIDS_BATCH_QUERY: Final = f"""
UNWIND $uids AS uid
MATCH (n:Entity {{uid: uid}}) WHERE {_PUBLISHED_CLAUSE}
RETURN DISTINCT uid
"""


def build_uid_ordered_lock(uids: str) -> str:
    """The clauses that take the write lock of every entity ``uids`` names, in uid order.

    ``uids`` is a Cypher list expression over the statement's own parameters, written
    by the builder that composes these clauses; never a value. The statement that deletes one link as it
    merges another between the same two nodes (``RelationshipName.replaces_reverse``)
    is reached from both ends: the choice's doors, the principle's door, a choice
    file, a principle file and an Edge file. Each opens with these clauses, so every
    writer takes the two nodes' locks in one order and none waits on a lock the other
    holds. The sort feeds the ``SET`` directly: rows reach it in uid order. Leaves one
    row, ``_locked``, whatever the uids name.
    """
    return f"""MATCH (_lock:{NeoLabel.ENTITY.value}) WHERE _lock.uid IN {uids} // noqa: CYP003 - a list expression over the statement's own parameters, written by its builder; no value is interpolated
WITH _lock ORDER BY _lock.uid
SET _lock.uid = _lock.uid
WITH count(_lock) AS _locked"""


def build_reverse_delete(relationship: RelationshipName, source: str, target: str) -> str:
    """The clause that deletes the link an edge ``(source)-[:relationship]->(target)``
    takes the place of: the one running ``target`` to ``source``
    (``RelationshipName.replaces_reverse``). Empty for a type that replaces nothing.

    Composed after the ``MERGE`` in the statement that writes the edge, under the two
    nodes' write locks (``build_uid_ordered_lock``), so the pair never holds both.
    """
    reverse = relationship.replaces_reverse()
    if reverse is None:
        return ""
    return (
        f"FOREACH (_gone IN [({target})-[_reverse:{reverse.value}]->({source}) | _reverse] "
        f"| DELETE _gone)"
    )


def build_reverse_exists(relationship: RelationshipName, source: str, target: str) -> str:
    """The predicate that the pair holds the link :func:`build_reverse_delete` deletes.
    ``false`` for a type that replaces nothing."""
    reverse = relationship.replaces_reverse()
    if reverse is None:
        return "false"
    return f"EXISTS {{ ({target})-[:{reverse.value}]->({source}) }}"


def build_guarded_link_query(
    relationship: RelationshipName,
    *,
    anchor_is_source: bool,
    replace: bool,
    replace_label: NeoLabel | None,
) -> str:
    """The statement that writes an anchor's links and re-asserts the guard's rule.

    The link-edge guard admits a far end in reads taken before the write; this
    statement reads the same facts again under the write — after taking each node's
    write lock (``SET x.uid = x.uid`` writes nothing and is the pure-Cypher lock; reads
    are read-committed and lock-free, so without it a change committed between this
    statement's read and its ``MERGE`` would still be linked). A writer that re-owns,
    unpublishes or deletes the node waits for this transaction, or this one waits for
    it and reads what it committed. Every far uid must name an
    ``:Entity`` carrying one of ``$far_labels`` that is owned by one of the anchor's
    owners, or owned by nobody and published — the rule ``_refusal_reason`` states. A
    far end deleted, re-owned or unpublished since its admission fails it, and the
    statement then writes NOTHING: every far end passes, or no edge is merged and none
    is deleted.

    The anchor's owners must be exactly ``$expected_owners`` — the owners the caller's
    admission read — so an anchor that changed hands since then is refused like one
    that names nothing, rather than linked on its new owner's terms.

    With ``replace`` the anchor's other edges of this type — to a node carrying
    ``replace_label`` when one is given — are deleted in the same statement, so a
    replacement never leaves the anchor without its old link and without the new one.

    The links written here are the owner's. An edge a grounding pass inferred
    (``inferred``, ``KnowledgeGroundingBackend``) is not the owner's set, so a replace
    leaves it in place — it is removed at the grounding removal door, which records
    the removal. And a write that names a pair grounding already inferred makes it
    the owner's link: its inference stamp (``inferred``, ``confidence``,
    ``grounded_at``) is removed before ``$properties`` is set, as the entry's owner
    writer does (``UserEntryBackend.write_applied_knowledge``).

    The statement names the links its ``MERGE`` creates: ``created`` holds each far
    end no edge of this type joined to the anchor, read after the anchor's write lock
    is taken. Writing an edge locks both its nodes, so no other writer — a grounding
    pass included — can add one on the anchor between that read and the ``MERGE``.
    A pair grounding inferred is promoted, not created, and is not in it.

    A type that takes the place of another link between the same two nodes
    (``RelationshipName.replaces_reverse``) deletes that link for each far end it
    merges, and takes every node's lock in uid order before its first read
    (``build_uid_ordered_lock``), so the anchor's door and the far end's door never
    wait on each other.

    Parameters: ``$anchor_uid``, ``$expected_owners``, ``$far_uids`` (distinct), ``$far_labels``,
    ``$properties`` and ``PUBLISHED_UIDS_BATCH_PARAMS``. Returns one row —
    ``admitted`` (the far uids that passed), ``created`` and ``anchor_owners`` — or
    none when the anchor names no entity, or is not owned by exactly
    ``$expected_owners``.
    """
    rel = relationship.value
    link = f"(a)-[r:{rel}]->(f)" if anchor_is_source else f"(f)-[r:{rel}]->(a)"
    joined = f"(a)-[:{rel}]->(f)" if anchor_is_source else f"(f)-[:{rel}]->(a)"
    kind = f":{replace_label.value}" if replace_label is not None else ""
    stale = f"(a)-[old:{rel}]->(x{kind})" if anchor_is_source else f"(x{kind})-[old:{rel}]->(a)"
    replace_line = (
        f"FOREACH (gone IN [{stale} WHERE NOT x IN fars AND NOT coalesce(old.inferred, false) "
        f"| old] | DELETE gone)"
        if replace
        else ""
    )
    if relationship.replaces_reverse() is None:
        ordered_lock = reverse_delete = ""
    else:
        ordered_lock = build_uid_ordered_lock("$far_uids + [$anchor_uid]")
        reverse_delete = (
            build_reverse_delete(relationship, "a", "f")
            if anchor_is_source
            else build_reverse_delete(relationship, "f", "a")
        )
    return f"""
{ordered_lock}
MATCH (a:{NeoLabel.ENTITY.value} {{uid: $anchor_uid}})
SET a.uid = a.uid
WITH a, {build_owner_uids_expression("a")} AS anchor_owners
WHERE all(o IN anchor_owners WHERE o IN $expected_owners)
  AND all(o IN $expected_owners WHERE o IN anchor_owners)
CALL (a, anchor_owners) {{
    UNWIND $far_uids AS far_uid
    MATCH (n:{NeoLabel.ENTITY.value} {{uid: far_uid}})
    WHERE n <> a
      AND any(label IN labels(n) WHERE label IN $far_labels)
    SET n.uid = n.uid
    WITH n, {build_owner_uids_expression("n")} AS far_owners
    WHERE CASE WHEN size(far_owners) = 0 THEN {_PUBLISHED_CLAUSE}
               ELSE any(o IN far_owners WHERE o IN anchor_owners) END
    RETURN collect(n) AS fars
}}
WITH a, anchor_owners, fars, [f IN fars WHERE NOT EXISTS {{ {joined} }}] AS created
CALL (a, fars) {{
    WITH a, fars WHERE size(fars) = size($far_uids)
    {replace_line}
    FOREACH (f IN fars |
        MERGE {link}
        FOREACH (_ IN CASE WHEN coalesce(r.inferred, false) THEN [1] ELSE [] END |
            REMOVE r.inferred, r.confidence, r.grounded_at)
        SET r += $properties
        {reverse_delete})
}}
RETURN [n IN fars | n.uid] AS admitted, [n IN created | n.uid] AS created, anchor_owners
"""


__all__ = [
    "NODE_LABELS_BATCH_QUERY",
    "OWNER_UIDS_BATCH_QUERY",
    "PUBLISHED_UIDS_BATCH_PARAMS",
    "PUBLISHED_UIDS_BATCH_QUERY",
    "build_guarded_link_query",
    "build_reverse_delete",
    "build_reverse_exists",
    "build_uid_ordered_lock",
    "build_uid_anchor",
]
