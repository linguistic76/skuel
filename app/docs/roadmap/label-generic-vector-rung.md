---
title: "Label-Generic Vector Rung Has No Index for Most Domains"
updated: 2026-12-01
status: "open — a search-design decision, not a config change"
registered: 2026-09-10
trigger: "The first route that sets `enable_learning_aware`, or `enable_semantic_boost` with `context_uids`, on a request `SearchRouter.advanced_search` runs"
check: "grep the labels EmbeddingGeometry.INDEX_LABELS holds against the domains SearchRouter.advanced_search can scope to — every domain outside the tuple degrades silently; and grep the SearchRequest builders of advanced_search's callers for either flag"
---

# Label-Generic Vector Rung Has No Index for Most Domains

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

`SearchRouter._semantic_or_learning_search` computes its vector index from the
domain in scope:

```python
neo_label = NeoLabel.from_domain(entity_type)
label = neo_label.value
# → semantic_enhanced_search(label=…) / learning_aware_search(label=…)
# → Neo4jVectorSearchService.find_similar_by_vector
# → index_name = f"{label.lower()}_embedding_idx"
```

## No route reaches the rung

The rung runs only inside `SearchRouter.advanced_search`, on a request that
satisfies `has_semantic_boost()` (`enable_semantic_boost` **and** a non-empty
`context_uids`) or `has_learning_aware()` (`enable_learning_aware`). No route
builds such a request:

- **`/search/results`** reads the Semantic-boost checkbox into its `SearchRequest`,
  then runs `faceted_search`, which never calls the rung. The page draws no
  Learning-aware or Prefer-new-content control and the route binds neither field,
  so a link that carries one is answered as the same link without it. **Semantic
  boost** does one thing: when the request's scope holds Ku, it folds lesson-body
  hits from the content-chunk index into the results
  ([SEARCH_ARCHITECTURE.md](../architecture/SEARCH_ARCHITECTURE.md) § Body-Chunk
  Semantic Layer); for the six activity types it changes nothing.
- **`POST /api/search/unified`**, the one route that runs `advanced_search`, builds
  its request from eight named parameters — query, entity types, the graph filter's
  three, tags, tag mode, limit — and none of them is a flag or `context_uids`.

A crawl of the bootstrapped app as one user, with another user's rows seeded
nearest in every index — every GET read route with each seeded uid, the search page's
flag combinations, and every `entity_types` word of the unified API with both flags
and `context_uids` sent in the JSON body, a form body and the query string — reads
no Task or Goal index and returns none of the other user's rows.

## Every read the rung makes is its reader's

The rung hands the request's user to the vector service, and every entity index
door — the vector door (`VectorSearchBackend.query_vector_index`), its fulltext twin
and the anchor of a similar-to-this-node read — scopes its read by the audience of
the label it searches (`IndexReadAudience`): Task and Goal answer the reading user's
own nodes, and a read of either with no reader is refused before any query
(`tests/integration/test_vector_read_audience.py`). So whatever wires the rung later,
it does not read another user's rows.

The owner filter applies to the `k` nearest nodes the index answers, so another
user's nearer rows can crowd the reader's out: with twelve of another user's tasks
nearer than the reader's three, one pass at `k = 10` returns none of the three and
`k = 20` all three. An owner-scoped read therefore widens its candidate pool the way
the chunk read does — 10, 40, then 160 × `limit` — until `limit` rows survive; past
that ceiling a read under-fills. The fulltext twin needs no widening: the fulltext
procedure answers every match, so the owner filter runs over all of them before
`LIMIT` — with the same twelve better matches, one pass returns the reader's three.

**Filtered vector search is measured and not adopted.** Neo4j 2026.07 answers an
index declared `WITH [n.user_uid]` through the Cypher 25 `SEARCH … WHERE
node.user_uid = $viewer` clause exactly — the reader's three of three, with twelve
nearer rows, no hit lost. It is not the chokepoint's mechanism because it needs the
Task and Goal (and Entity) vector indexes recreated with the filter property (the
bootstrap's index sync is `IF NOT EXISTS`, so a live graph needs a drop, a recreate
and a repopulation), its support on AuraDB Free is unverified, and the Entity index's
per-row rule — `entity_type`, a NULL-tolerant `publication_state`, an `OR` — may not
be expressible in an in-index `WHERE`. It is the shape to take when one user's share
of an index falls below what the widening reaches.

## Most domains the rung can ask for have no index

The rung can ask for any of the eleven domains `advanced_search` admits to it
(every searchable domain but UserEntry, which it excludes), while
`EmbeddingGeometry.INDEX_LABELS` holds eight labels, five of them domains'.

**Habit, Choice, Principle, Event, Exercise and RevisedExercise have no per-label
vector index.** For those the query errors, the rung falls through to the domain's
text search, and a caller that set a flag sees it do nothing. It is graceful, silent,
and indistinguishable from "the semantic search found no better ordering".

## Why this is a design decision, not a config change

The obvious fix — add the missing labels to `INDEX_LABELS` — is wrong twice
over. It is six more vector indexes on an AuraDB Free instance under a node
cap, and it is redundant: every one of those nodes is already `:Entity`, already
carries `embedding`, and is already in `entity_embedding_idx`. Per-label indexes
buy a narrower scan, not a different answer.

The shape that actually fits is the **`Entity` index plus an `entity_type`
filter** — one index serving every domain, which is why `Entity` is in the tuple
at all. That needs care the config change does not: the vector query has to carry
the type predicate without breaking the score normalization
`find_similar_by_vector` does per label, and it has to coexist with
`learning_aware_search`'s guard, which admits `LEARNING_STATE_LABELS` (`Ku`,
`PathStep`) and searches anything else without the boost — `Entity` included,
since the hub's learning-aware callers name every hit as a Ku and the
`Entity` index holds every user's rows (a read of it answers published shared
content plus the reader's own rows).

## What was ruled here already

**Do not narrow `INDEX_LABELS`.** Task and Goal are in it *because* this rung
reads them. A 2026-09-09 measurement concluded the opposite — that nothing passed
`"Task"`/`"Goal"` as a vector-search label — and briefly removed both, plus added
their indexes to `drop_stale_indexes()`. The measurement was a name-grep for
`find_similar_*` call sites, and this rung's label is **computed**, so no grep for
a literal could have found it (Codex P1, PR #1308). Both were restored before
merge.

The general lesson is one the repo already carries: a dispatch that derives its
argument is invisible to a name search, and "no call site passes X" is only ever
as true as the search that produced it. Read the *path*, not the callers.
