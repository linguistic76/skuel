---
updated: 2026-12-05
---

# Neo4j Server Tuning (memory, JVM, Cypher language)

**Core Principle:** "The server config is data, not code — it lives in one compose file and only `.env` changes across stages."

Every Neo4j **server**-side setting is expressed as a `NEO4J_*` environment variable on the `neo4j`
service in **`infrastructure/docker-compose.yml`** (the single source; the app compose `extends` it).
The Neo4j Docker image translates each `NEO4J_<key>` var into the matching `neo4j.conf` setting
(`__` → `_`, single `_` → `.`). Nothing is hand-edited inside the container. This keeps the config
**environment-agnostic** (ADR-044): only credentials/memory in `.env` change from Docker → Droplet →
AuraDB.

This doc covers the **server process** knobs. For the per-query transaction ceiling wired on the
driver side, see [NEO4J_QUERY_TIMEOUT.md](NEO4J_QUERY_TIMEOUT.md) / ADR-064.

These knobs configure the servers SKUEL starts — the local sandbox (`skuel-neo4j`, stopped and
opt-in) on the pinned image. The live graph is AuraDB, which configures itself; the integration
containers start the same image with sizing of their own. Which server answers where:
[ADR-067 § 3a](../decisions/ADR-067-dependency-upgrade-policy.md)'s table.

> **Self-host-only (AURA-TEMPORARY):** the memory sizing (heap/page-cache) below exists **only
> because SKUEL self-hosts the sandbox**. AuraDB sizes memory by instance tier, so it is marked
> `# AURA-TEMPORARY:` in the compose files. Don't over-invest in tuning it. Checklist:
> [AURADB_MIGRATION_GUIDE.md § 6.2](../deployment/AURADB_MIGRATION_GUIDE.md). The version pin is not
> temporary (ADR-067 § 3a), and the driver-side knobs (per-query timeout, schema monitoring, APOC
> scoping) port cleanly and are **not** temporary.

## Config surface

| Concern | `NEO4J_*` env var | Value | Notes |
|---------|-------------------|-------|-------|
| Heap (initial / max) | `server_memory_heap_initial__size` / `..._max__size` | `${NEO4J_HEAP_INIT}` / `${NEO4J_HEAP_MAX}` | From `.env`; the only memory knobs that change per stage |
| Page cache | `server_memory_pagecache_size` | `${NEO4J_PAGECACHE}` | Graph-traversal working set |
| Server-side tx timeout | `db_transaction_timeout` | `600s` | Bulk ceiling; the driver adds a tighter per-tx bound (ADR-064) |
| Query cache entries | `server_memory_query__cache_per__db__cache__num__entries` | `2000` | Parameterized-query plan cache |
| Cypher planner | `dbms_cypher_planner` | `COST` | Cost-based optimization |
| Slow-query log | `db_logs_query_enabled` / `_threshold` | `INFO` / `1s` | Logs queries > 1s with parameters |
| APOC allowlist | `dbms_security_procedures_allowlist` | `apoc.meta.*` | Meta procedures only (SKUEL001 — domain services use pure Cypher) |
| Cypher language | `db_query_default__language` | `CYPHER_5` | The sandbox's databases alone; the vendor conf sets CYPHER_25, the integration containers and the live graph run Cypher 25 |

The image's bundled `neo4j.conf` ships ~22 vendor-recommended `server.jvm.additional` lines
(verified on `2026.05.0`/`2026.06.0`: explicit G1GC, `-XX:+AlwaysPreTouch`,
`--enable-native-access=ALL-UNNAMED`, `--add-opens`, netty and Lucene-vectorization flags), and
SKUEL runs with all of them: compose deliberately does **not** mount `/conf`, because the
entrypoint wipes `$NEO4J_HOME/conf/*` whenever `/conf` is mounted (an empty `/conf` mount used to
erase the whole vendor flag set on every boot — restored 2026-07-20; symptoms while erased:
"restricted method ... native access" boot warnings, no `AlwaysPreTouch`, Lucene vectorization
sysprop missing). Compose sets no `server.jvm.additional` flag of its own: the live JVM runs the
vendor flags (23 on `2026.10.2`) plus `-Xms`/`-Xmx` from the memory settings. A flag set through
`NEO4J_server_jvm_additional` would append to the vendor set, not replace it
(`_append_not_replace_configs` in the Neo4j image's own `docker-entrypoint.sh`). One vendor-conf
setting is deliberately overridden: the vendor sets `db.query.default_language=CYPHER_25` for new
installs, while compose pins CYPHER_5 for the databases the sandbox creates, so restoring the vendor
conf never flips the sandbox's language as a side effect. The integration containers set no
language and run the query corpus under the image's default, Cypher 25, as the live graph does. The
setting applies to **newly created** databases only — an existing database keeps the language it
was created with. Verify with
`SHOW DATABASES YIELD name, defaultLanguage`; migrate a pre-pin database with
`ALTER DATABASE neo4j SET DEFAULT LANGUAGE CYPHER 5`. (Dev verified 2026-07-20: `neo4j` and
`system` both report `CYPHER 5`.)

## Vector API (SIMD) — the server's own

SKUEL runs one **1024-dim cosine vector index** per label in `EmbeddingGeometry.INDEX_LABELS`
(`core/constants.py`). Semantic search, canon retrieval (ADR-076/077), ZPD, and the "Related
concepts" detail-page lens all query them via `db.index.vector.queryNodes(...)`. (Embeddings are
generated **Python-side** — OpenAI `text-embedding-3-small` @1024, ADR-068, BGE staged long-term —
never by a Neo4j GenAI plugin; the server only *indexes and searches* the vectors.)

The server enables the Java Vector API itself from 2026.08.0 — the image's own `neo4j.conf` carries
`server.jvm.additional=--add-modules=jdk.incubator.vector` ("Enable access to JDK vector API") — and
compose sets no flag for it. The boot log names it (`WARNING: Using incubator modules:
jdk.incubator.vector`). An image whose conf leaves the line commented out boots with this warning
instead:

```
WARN  Java vector incubator module is not readable. For optimal vector performance,
      pass '--add-modules jdk.incubator.vector' to enable Vector API.
```

Without the module, the index's distance math runs **scalar** instead of using vectorized (SIMD) CPU
instructions — slower, and the gap widens as the embedded-node count grows.

## Verifying a server-config change

After changing any `NEO4J_*` var, recreate the container and confirm:

```bash
cd /home/mike/skuel/app
docker compose up -d neo4j            # recreate with the new env (forward, in-place)

# 1. the Vector API "not readable" warning is absent from the boot log
docker logs skuel-neo4j 2>&1 | grep -c "vector incubator module is not readable"   # -> 0

# 2. the module and the heap are in the live JVM (find the java pid, read its args)
JPID=$(docker exec skuel-neo4j sh -c 'for p in /proc/[0-9]*; do grep -qa java "$p/comm" && echo ${p#/proc/}; done' | head -1)
docker exec skuel-neo4j sh -c "tr '\0' '\n' < /proc/$JPID/cmdline" | grep -E 'add-modules|Xmx'

# 3. a real vector query still returns results (data + index intact)
docker exec skuel-neo4j cypher-shell -u neo4j -p "$NEO4J_PASSWORD" -d neo4j \
  "MATCH (n:Entity) WHERE n.embedding IS NOT NULL WITH n.embedding AS v LIMIT 1
   CALL db.index.vector.queryNodes('entity_embedding_idx', 3, v) YIELD node, score
   RETURN count(*) AS hits;"
```

> Server-config changes are a container **recreate**, which for Neo4j is a forward, in-place restart —
> the store is untouched. (Version *downgrades* are a different matter; see ADR-067 § 3a.)

## See also

- [NEO4J_QUERY_TIMEOUT.md](NEO4J_QUERY_TIMEOUT.md), [ADR-064](../decisions/ADR-064-neo4j-per-query-timeout.md) — the driver-side per-query timeout (the other half of "server behaviour we control")
- [ADR-080 — AuraDB Three-Horizon Strategy](../decisions/ADR-080-auradb-three-horizon-strategy.md) — the strategy behind the `AURA-TEMPORARY` convention: these self-host knobs are not the live graph's; §5 formalizes the marker
- [ADR-067 § 3a](../decisions/ADR-067-dependency-upgrade-policy.md) — Neo4j server version policy (calendar line, forward-only upgrades, the pin check) and the table of which server answers where
- [ADR-068](../decisions/ADR-068-openai-embeddings-now-bge-later.md) — embedding provider (why the vectors exist; the server only indexes them)
- `neo4j-cypher-patterns` skill § vector indexes — the query/DDL side (`sync_vector_indexes()`, `VectorSearchBackend`)
- `infrastructure/README.md` — running the Neo4j service (image, ports, volumes, upgrade steps)
- [AURADB_MIGRATION_GUIDE.md § 6.2](../deployment/AURADB_MIGRATION_GUIDE.md) — the self-host-only (`AURA-TEMPORARY`) knobs that disappear on AuraDB, vs. what ports cleanly
