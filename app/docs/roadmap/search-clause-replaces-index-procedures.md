---
title: "The SEARCH Clause Replaces the Index Query Procedures"
status: "open — deprecated, not removed; no call site changes yet"
registered: 2026-12-05
trigger: "A Neo4j release note or the Cypher manual's removals list names `db.index.vector.queryNodes` or `db.index.fulltext.queryNodes` as removed (or a pinned image stops answering one), or a search change touches a call site below anyway"
check: "read the Cypher manual's deprecations page (removals sections) for the two procedures; `git grep -n 'db.index.vector.queryNodes\\|db.index.fulltext.queryNodes' -- adapters`; count the FeatureDeprecationWarning notices the integration suite logs (the driver's `neo4j.notifications` logger)"
updated: 2026-12-05
---

# The SEARCH Clause Replaces the Index Query Procedures

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

The server deprecates the two procedures SKUEL reads its vector and fulltext
indexes with, in favour of Cypher's `SEARCH` clause. A deprecation, not a
removal: every call still answers, and nothing here changes a call site.

## What the server says

From the [Cypher manual's deprecations page](https://neo4j.com/docs/cypher-manual/25/deprecations-additions-removals-compatibility/):

- `db.index.vector.queryNodes` (and `queryRelationships`) — deprecated in
  **Neo4j 2026.04**, "in favor of Cypher's `SEARCH` clause" (introduced for
  vector search in 2026.01).
- `db.index.fulltext.queryNodes` (and `queryRelationships`) — deprecated in
  **Neo4j 2026.10**, in favour of the `FULLTEXT` keyword in the `SEARCH` clause
  (introduced in 2026.09).

`SEARCH` is Cypher 25 only: the manual adds every Cypher feature introduced
from 2025.06 to Cypher 25 alone, and a `neo4j:2026.10.2` container refuses
`CYPHER 5 MATCH … SEARCH …` for both index kinds (`42I67`, "unsupported
language feature … parsable in CYPHER 25, but it is run in CYPHER 5"; measured
2026-12-05). So the local sandbox, whose compose pins `CYPHER_5` for the
databases it creates, would refuse the replacement; the integration containers
and the live graph default to Cypher 25 (ADR-067 § 3a's table).

## Where the server says it

- **The integration suite on the pin** (`neo4j:2026.10.2`, CORE, 2026-12-05):
  284 notices for the vector procedure and 33 for the fulltext one, as the
  driver logs them (`FeatureDeprecationWarning`, category `DEPRECATION`). The
  fulltext notice is new with this image: `neo4j:2026.07.1` sends none for it,
  and sends the vector one.
- **The live graph** flags both procedures (and `id()`) as deprecated in its
  `EXPLAIN` notifications — read 2026-12-05.

## The call sites

- `adapters/persistence/neo4j/vector_search_backend.py:124` and `:134`
  (`query_vector_index`: its unfiltered read, and its widening read for an
  audience that filters rows), `:216` (`query_fulltext_index` — the hybrid rung's
  keyword half), `:297` (`semantic_search_chunks`).
- `adapters/persistence/neo4j/neo4j_reference_chunk_adapter.py:228`
  (`search_reference_chunks`, the Resource shelf).

Moving them is one change per door, and it needs the language the statement runs
in to be Cypher 25 wherever it runs — the sandbox's pin included.
[label-generic-vector-rung.md](label-generic-vector-rung.md) § Every read the
rung makes is its reader's records the `SEARCH … WHERE` form measured as a
filtered vector read and not adopted, for reasons of its own.

## Two smaller deprecations

- **`id()`** — `adapters/persistence/neo4j/cross_domain_backend.py:957`, `:994`
  (`CrossDomainBackend.find_learning_clusters`, an `id(n1) < id(n2)` pair
  order): 6 notices in the suite; `elementId()` replaces it.
- **`apoc.periodic.iterate`** — tests only (a migration test, the APOC canary,
  the allowlist lockdown): 8 notices; `CALL { … } IN TRANSACTIONS` replaces it.
