---
title: "Structured-List Items Silently Corrupt Without a Nested `uid:`"
updated: 2026-12-28
status: "done — the write gate both ingest doors share refuses the one file whose milestone or option has no uid, and names the item"
registered: 2026-09-06
trigger: "the next touch of Goal/Choice authoring, or the first vault-authored milestone or option that comes back wrong"
check: "`uv run pytest tests/unit/adapters/test_dates_inside_a_stored_map.py -k list_item` — a goal file whose milestone has no uid is refused, its neighbour prepared"
---

# Structured-List Items Silently Corrupt Without a Nested `uid:`

*Case file for the [deferred-work.md](../deferred-work.md) entry of the same name. Found while driving
the vault door in the [activity-templates-vault-door](activity-templates-vault-door.md) arc, PR-2.*

**Status: ✅ CLOSED 2026-12-28.** The gate this file asked for came with the rule that a write never
stores a value its field's type cannot read (#1706): `to_neo4j_patch` rebuilds each item of
`milestones` and `options` as its dataclass before anything is written, so an item without its
`uid` refuses its one file at both ingest doors, and the files beside it are stored. The required
keys come from the element dataclass, as asked below. The report first named the item `Milestone
None`; it now names it by what it holds: `in the item {'title': 'M'}, 'uid': is absent, and the
field requires a value`. The preview does not list this refusal, as it lists none the write gate
makes ([UNIFIED_INGESTION_GUIDE.md](../../patterns/UNIFIED_INGESTION_GUIDE.md)). What follows is the
file as it was registered.

Three fields take a list of maps rather than a list of strings: `milestones` (Goal and
GoalTemplate), `options` (Choice and ChoiceTemplate), and `expressions` (Principle and
PrincipleTemplate). `Milestone` and `ChoiceOption` both declare a **required** `uid`;
`PrincipleExpression` does not, which is why only two of the three are affected.

Authored with the `uid`, the round trip is clean — verified 2026-09-06 against the live graph
through the real read path:

```python
milestones: [{"uid": "ms.1", "title": "M1", "target_value": 1.0}]
# → (Milestone(uid='ms.1', title='M1', …),)
```

Authored **without** it, the write reports success and every later read of the node
fails: `from_neo4j_node` cannot build a `Milestone` without its `uid` and raises
`UnreadableStoredValueError` for the goal's `milestones` field, so the goal (or template)
disappears behind an error until the file is fixed and re-synced. `./dev stored-value-census`
and the graph-health poller name it; the author is told nothing at sync time.

This is the same shape as the offset gate PR-1 shipped in the same arc: a structured value
that persists happily and then cannot be read. It is **not** template-specific — Goal
and Choice are both vault-ingestible today and have carried this since they were, so the fix
belongs at the shared ingest gate, not on the six template configs.

**The fix**, when it is scheduled: `validate_entity_data` rejects a list-of-maps field whose
element dataclass requires `uid` when any item omits it, with one actionable per-file message —
the division of labour the `created_at` and offset gates already use. Deriving the required-key
set from the element dataclass rather than listing three field names keeps it honest when a
fourth structured field appears.

**Interim:** [ACTIVITY_TEMPLATE_AUTHORING.md § Structured lists](../../guides/ACTIVITY_TEMPLATE_AUTHORING.md)
tells template authors to write the `uid`. Goal and Choice authoring has no equivalent note.

**Named cost:** a milestone or option authored without a nested `uid` is stored, reported as
ingested, and read back as a string — so the goal shows no milestones and the choice shows no
options, with a warning in the log as the only signal.
