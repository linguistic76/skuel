---
title: 'Pure Cypher vs APOC: Strategic Decision Guide'
updated: 2026-12-18
status: current
category: patterns
tags: [apoc, cypher, patterns, strategy]
related_skills:
- neo4j-cypher-patterns
related_docs: []
---

# Pure Cypher vs APOC: Strategic Decision Guide

**Principle**: *"Pure Cypher for core graph logic. APOC is not part of the product runtime."*

---
## Related Skills

For implementation guidance, see:
- [@neo4j-cypher-patterns](../../.claude/skills/neo4j-cypher-patterns/SKILL.md)

---

## Naming — there are no `SemanticCypherBuilder`, `ApocQueryBuilder`, or `SemanticGraphBuilder` classes

<a id="no-builder-classes"></a>
> This document previously described the query layer as three classes:
> `SemanticCypherBuilder`, `ApocQueryBuilder`, and `SemanticGraphBuilder`, and listed
> the first two as "✅ Implemented". **None of the three was ever built.** They appear
> in no `.py` file in the tree, and `git log --all -S"class SemanticCypherBuilder"`
> finds the string only in this document. The names are not importable —
> `from adapters.persistence.neo4j.query import SemanticCypherBuilder` raises
> `ImportError`.
>
> What shipped instead is a **package of module-level functions**:
> `adapters/persistence/neo4j/query/cypher/` — `build_*` functions across
> `crud_queries.py`, `domain_queries.py`, `semantic_queries.py`
> and the fragment modules beside them. Import and call them directly; there is no object
> to construct.
>
> This is the same defect class as the `CypherGenerator` fiction — see
> [query_architecture.md § Naming](./query_architecture.md#no-cyphergenerator-class).
> The APOC half of the fiction is worse than cosmetic: `ApocQueryBuilder` was
> presented as the *sanctioned* home for `apoc.periodic.iterate` batch writes, but
> SKUEL001 makes APOC unsuppressable above the persistence boundary and the compose
> allowlist blocks every namespace except `apoc.meta.*` at the server. A reviewer
> following the old text would have approved code the linter and the database both reject.

---

## The Decision, As Enforced

The "hybrid strategy" this document once recommended — wrap APOC behind an adapter class
so it can be swapped for pure Cypher later — **was not adopted**. The codebase went
further: APOC was removed from the product runtime entirely, and two linter rules now
hold the line.

| Guard | Rule | Scope | Severity |
|-------|------|-------|----------|
| No APOC above the boundary | **SKUEL001** | `core/`, `adapters/inbound/`, `ui/` — whole-namespace match, `apoc.meta.*` included | CRITICAL, **unsuppressable** |
| No raw Cypher above the boundary | **SKUEL021** | same three trees; all Cypher lives in `adapters/persistence/neo4j/` | ERROR |

At the server, the allowlist is narrower still — `infrastructure/docker-compose.yml`
pins **both** knobs to the one namespace we use:

```yaml
NEO4J_dbms_security_procedures_unrestricted: "apoc.meta.*"
NEO4J_dbms_security_procedures_allowlist: "apoc.meta.*"
```

An `apoc.periodic.iterate` call from `core/`, `adapters/inbound/`, or `ui/` therefore
fails twice: the linter rejects it before commit, and Neo4j refuses the procedure at
runtime.

> **⚠ The persistence layer itself is not linted for APOC.** SKUEL001's scope stops at
> the boundary, so a new `apoc.meta.*` call inside `adapters/persistence/` passes every
> automated gate — only the server allowlist would still permit it, and only for that one
> namespace. Nothing in the product calls APOC today, so treat any such call as a
> deliberate architectural reversal requiring review, not as a permitted default.
> This is the one APOC gap with no automated control: nothing checks it.

---

## Why Pure Cypher Wins for Core Graph Logic

1. **Query planner** — cost-based optimization over MATCH/MERGE patterns
2. **Index usage** — `uid` lookups hit the index automatically
3. **Query cache** — parameterized queries reuse execution plans
4. **Statistics** — pattern matching benefits from cardinality estimates
5. **Inline filtering** — `WHERE r.confidence > 0.8` composes with the traversal

APOC procedures bypass the planner, so even where they are available they forfeit 1–4.

---

## Decision Matrix: When to Use What

### Pure Cypher (everything in the product runtime)

| Operation | Pattern | Where it lives |
|-----------|---------|----------------|
| Single relationship | `MATCH (a)-[r:TYPE]->(b)` | `query/cypher/semantic_queries.py` |
| Fixed-depth traversal | `MATCH (a)-[r:TYPE*1..3]->(b)` | `query/cypher/semantic_queries.py` |
| Prerequisite chains | variable-length + distance | `build_prerequisite_chain()` |
| Confidence filtering | `WHERE r.confidence >= $min_confidence` | `query/confidence_filter.py` |
| MERGE operations | `MERGE (a)-[r:TYPE]->(b)` | `UniversalNeo4jBackend` |
| Property updates | `SET r += $props` | `UniversalNeo4jBackend` |
| CRUD / search / count | model introspection | `query/cypher/crud_queries.py` |
| Fluent composition | method chaining | `UnifiedQueryBuilder` |

### APOC — the product runtime calls none of it

**No application code path invokes an APOC procedure or function.** Not in `core/`,
not in `adapters/`, not in `ui/`, not at boot — measured 2026-08-11, zero `apoc.*`
call sites in the product trees. `apoc.meta.*` is allowlisted at the server, but
nothing in the product calls it; its only live callers are the two integration tests
below. The hand-run migration archive does use APOC — but from other namespaces
(`apoc.periodic.*`, `apoc.create.*`, `apoc.util.*`), never `apoc.meta.*`.

| Use | Procedure | Where | Status |
|-----|-----------|-------|--------|
| One-shot data migrations | `apoc.periodic.iterate`, `apoc.create.*`, `apoc.util.sha256` | `scripts/migrations/*.cypher` (3 files) | **The only live use.** A deliberate archive — run once by hand, excluded from both Cypher linters |
| Plugin canary | `apoc.meta.*`, `apoc.periodic.iterate`, `apoc.convert.fromJsonMap`, `apoc.version()` | `tests/integration/test_apoc_canary.py` | Test-only, under a permissive fixture — see Operational Hygiene §2 |
| Allowlist lockdown | `apoc.meta.*` (allowed) vs 4 out-of-namespace calls (refused) | `tests/integration/test_apoc_allowlist_lockdown.py` | Test-only, under a compose-shaped fixture — see Operational Hygiene §2a |
| Schema introspection | `apoc.meta.*` | — | Allowlisted at the server, **not called by any product code** |

**Migrations are not a precedent for new code.** They are historical records of
already-executed schema changes; both Cypher linters exclude that directory by design.

> **There is no boot-time APOC probe** — the integration canary is the only thing in
> the tree that probes the plugin. A `Neo4jSchemaService._check_apoc_available()`
> helper once suggested otherwise; unreachable *and* malformed, it was deleted in full
> on 2026-08-11 rather than repaired — repairing the syntax of unreachable code is not
> the One Path Forward fix.
>
> ⚠ **`apoc.version` is a *function*, not a procedure** — the trap that helper fell
> into. `CALL apoc.version() YIELD version` raises
> `Neo.ClientError.Procedure.ProcedureNotFound` *even against a fully permissive
> server* (`apoc.*` unrestricted, no allowlist — measured 2026-08-11 against a real
> neo4j:2026.06.0 testcontainer), so that form reports APOC as unavailable on a server
> where APOC is installed and wide open. Probe it as the canary does:
> `RETURN apoc.version()`. The allowlist is a separate gate on top of this — see
> Operational Hygiene §2a.

### Never APOC

| Operation | Use instead |
|-----------|-------------|
| Simple MATCH | `MATCH (n)-[r]->(m)` |
| Simple MERGE | `MERGE (a)-[r:TYPE]->(b)` |
| Property updates | `SET n.prop = $value` |
| Bounded traversal | `MATCH path = (a)-[*1..3]->(b)` |
| Subgraph extraction | variable-length patterns + `collect()` |

---

## Semantic Types Compile to Pure Cypher

`SemanticRelationshipType` members compile to edge types via `to_neo4j_name()` — but
**that mapping is many-to-one, not an identity**. The precise namespaced predicate is
*not* the edge type:

```python
from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType

rel_pattern = "|".join(
    st.to_neo4j_name()
    for st in [
        SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING,
        SemanticRelationshipType.BUILDS_MENTAL_MODEL,
    ]
)
# → "REQUIRES_KNOWLEDGE|RELATED_TO"      (executed — NOT the member names)
```

`RelationshipName` owns the edge type — the coarse bucket — and
`REQUIRES_THEORETICAL_UNDERSTANDING` is **not** a `RelationshipName` member, so writing
it as an edge type produces a relationship outside the graph contract that ordinary
semantic queries never traverse (and SKUEL030 flags it in persistence Cypher). The
collapse is made non-lossy by the link's **readings**: the pair has one edge of the
bucket's type, and its `semantic_types` property holds every predicate written onto it,
so two predicates sharing one bucket are two readings of one link, each still findable.

In practice you do not assemble the pattern yourself — the `build_*` functions take the
enum members and emit both the query and its parameters. Each call below was executed
against the current tree:

```python
from adapters.persistence.neo4j.query import (
    build_prerequisite_chain,
    build_semantic_context,
)
from adapters.persistence.neo4j.query.cypher import (
    build_far_node_clause,
    build_publication_clause,
)
from core.infrastructure.relationships.semantic_relationships import SemanticRelationshipType

# Neighbourhood around a curriculum node: every node past it published shared content
shared, shared_params = build_far_node_clause("hop", "[]")
published, published_params = build_publication_clause("hop")
query, params = build_semantic_context(
    node_uid="ku.python-basics",
    semantic_types=[
        SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING,
        SemanticRelationshipType.BUILDS_MENTAL_MODEL,
    ],
    depth=2,
    hop_scope=f"{shared} AND {published}",
)
# params → {"uid", "semantic_type_values", "min_confidence"}; the gate's own
# parameter ({"publication_draft"}) rides in shared_params / published_params

# Transitive prerequisites, confidence-gated
query, params = build_prerequisite_chain(
    node_uid="ku.async-python",
    semantic_types=[SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING],
    depth=3,
    min_confidence=0.7,
)
# params → {"uid", "semantic_type_values", "min_confidence", "min_strength"}
```

Query producers return `tuple[str, dict[str, ...]]` — the query and its parameters,
never an interpolated string. Relationship *types* are validated against the enum before
they reach the pattern (SKUEL030), which is why they may be inlined while every value
stays a `$parameter`.

**The 48 (`def build_*` at module level in `query/cypher/`, measured 2026-11-29) are not uniform — the ones below do not fit that shape.** Check the signature before
unpacking:

| Function | Returns | Why it differs |
|----------|---------|----------------|
| `build_relationship_filter_fragments` | `list[str]` | Emits WHERE fragments the caller AND-joins — not a query |
| `build_search_visibility_clause` | `tuple[str, dict[str, str]] \| None` | **Returns `None`** when no scoping applies; `query, params = ...` raises `TypeError` |
| `build_publication_clause` | `tuple[str, dict[str, str]]` | Clause builder — composes *into* a query |
| `build_knowledge_read_clause` | `tuple[str, Neo4jProperties]` | Clause builder |
| `build_holds_any_reading` / `build_holds_reading` | `str` | A WHERE predicate over a link's readings; the caller supplies the named `$parameter` |
| `build_readings_or_edge_type` | `str` | A list expression — the link's readings, or its edge type when it holds none |

The others return `tuple[str, dict[str, Neo4jValue]]`. The clause and fragment
builders are *composition helpers*: they produce a piece of a query, and calling one
where a full query is expected yields Cypher that does not parse.

**Do not hand-author the write.** A semantic reading is written by `build_semantic_merge()`,
the one semantic writer (backend: `merge_semantic_edge`, which registry-validates the pair
first). It resolves the edge type, validates it and every metadata key as a safe
identifier, merges the pair's one link of that type, and adds the predicate to the link's
`semantic_types` — once, in the order first written:

```python
from adapters.persistence.neo4j.query import build_semantic_merge
from core.infrastructure.relationships.semantic_relationships import (
    RelationshipMetadata, SemanticRelationshipType, SemanticTriple,
)

query, params = build_semantic_merge(
    SemanticTriple(
        subject="task_3f9a0c41d2e87b65",
        predicate=SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING,
        object="ku.python-basics",
        metadata=RelationshipMetadata(confidence=0.95, source="tasks_service_explicit"),
    )
)
```

which emits (executed, verbatim):

```cypher
MATCH (s:Entity {uid: $subject})
MATCH (o:Entity {uid: $object})
FOREACH (n IN CASE WHEN s.uid < o.uid THEN [s, o] ELSE [o, s] END | SET n.uid = n.uid)
MERGE (s)-[r:REQUIRES_KNOWLEDGE]->(o)
ON CREATE SET r += {confidence: $meta_confidence, strength: $meta_strength, created_at: $meta_created_at, source: $meta_source}
SET r.confidence = $meta_confidence,
    r.semantic_types = CASE WHEN $predicate IN coalesce(r.semantic_types, [])
                            THEN r.semantic_types
                            ELSE coalesce(r.semantic_types, []) + $predicate END
RETURN r.semantic_types AS semantic_types, r.confidence AS confidence,
       r.source AS source, r.notes AS notes
```

Note the edge type is `REQUIRES_KNOWLEDGE`, not the predicate name, and that the predicate
is **added to** the readings, never set over them: a hand-written
`SET r.semantic_types = [$predicate]` would drop every reading another predicate of the
same edge type wrote. The merge identity is the pair and the edge type, so a reading
written where the owner's link already is lands on that link — the write sets only the
readings and `confidence` there, and the metadata is the creating write's. The endpoints'
write locks are taken before the link is read (`SET n.uid = n.uid`), the lower uid first
whichever way the link runs, so semantic writes onto one pair run one at a time in either
direction: without the locks, concurrent `MERGE`s each take shared locks and upgrade them and
deadlock, and locked subject-then-object a write `a → b` and one `b → a` deadlock too — a
deadlock ends one auto-commit statement, which `TimedSession.run` sends again at most three
times (four sends in all) and answers as an error once the sends run out, losing the refused
writes' readings
(`tests/integration/test_semantic_writer_one_link.py`). The order is the semantic writer's
own: the owner's link write locks its anchor first and grounding its entity first, so it does
not order a semantic write against those. Only the edge is merged: the
endpoints are `MATCH`ed as `:Entity`, so a uid that names nothing writes nothing and returns
no row (a `MERGE` on the endpoints would create a bare node for it — neo4j-cypher-patterns
SKILL.md § 0).

---

## Operational Hygiene

### 1. Version pinning — server and driver are decoupled

| Component | Pin | Location |
|-----------|-----|----------|
| Neo4j server | the exact calendar-line tag in the compose file's `image:` (never a floating tag; the testcontainer reads this same pin) | `infrastructure/docker-compose.yml` |
| Python driver | `neo4j>=5.26.0,<6` — the 5 line (deliberate cap); the exact release is in `app/uv.lock` | `app/pyproject.toml` |
| APOC plugin | `NEO4J_PLUGINS: '["apoc"]'` — version tracks the server image | `infrastructure/docker-compose.yml` |

The driver's cap is **intentional and decoupled** from the server version (Bolt is
forward-compatible). Inside 5 the driver moves with the lock; the 6.x driver is a
separate decision. The server image moves by its own monthly PR. See ADR-067 §3/§3a.

### 2. Canary suite — a plugin canary, **not** a lockdown test

`tests/integration/test_apoc_canary.py` runs against a Neo4j testcontainer and asserts
the plugin still answers after an image bump: `apoc.version()` agreeing with the server
line, `apoc.meta.graph()`, `apoc.meta.nodeTypeProperties()`, `apoc.periodic.iterate()`,
and `apoc.convert.fromJsonMap()`, plus companion classes covering semantic relationship
types and variable-length patterns.

```bash
uv run pytest tests/integration/test_apoc_canary.py -v
```

Run it before and after any Neo4j image bump.

> **⚠ It does not exercise the production security profile — by design.**
> `tests/integration/conftest.py` sets `NEO4J_dbms_security_procedures_unrestricted`
> to `apoc.*` and **never sets the allowlist at all**, so the fixture is strictly more
> permissive than compose. **Three** of its calls sit outside `apoc.meta.*` and are
> refused under the compose profile: `apoc.periodic.iterate`,
> `apoc.convert.fromJsonMap`, and — easy to miss — `apoc.version()` itself, which is a
> *function* and gated by the same allowlist. That last one is why the permissive
> fixture must stay permissive: the version canary, the whole point of a plugin canary,
> cannot run under the production profile at all.
>
> So a green canary run is **not** evidence that the compose allowlist is intact, and
> it would keep passing if that allowlist were widened or dropped. Treat this module as
> "is the plugin alive?", never as "is the lockdown on?"

### 2a. Lockdown suite — the production profile, on its own container

`tests/integration/test_apoc_allowlist_lockdown.py` answers the question the canary
cannot. It starts a **second** testcontainer configured from the compose files and
asserts both failure directions:

* **too wide** — `apoc.periodic.iterate`, `apoc.convert.fromJsonMap`, `apoc.version()`
  and `apoc.util.sha256` are each **refused**. A success-only test can never catch an
  allowlist that stopped applying; this is the valuable half.
* **too narrow** — `apoc.meta.graph/nodeTypeProperties/stats` still work.

```bash
uv run pytest tests/integration/test_apoc_allowlist_lockdown.py -v
```

Two properties keep it honest, and both were verified by mutating compose and
re-running:

1. **The container is configured *from* `infrastructure/docker-compose.yml`**, not from
   a constant copied out of it. Widening the file to `apoc.*` fails the refusal tests;
   deleting the knob fails fixture setup with a named message. A hard-coded
   `apoc.meta.*` in the test would have kept passing over a wide-open config.
2. **Every refusal is paired with a positive control** on the permissive container. An
   allowlist refusal and a *typo* raise the identical
   `Neo.ClientError.Procedure.ProcedureNotFound`, so a bare "it raised" assertion passes
   vacuously against a misspelled probe — confirmed by injecting one.

Measured on `neo4j:2026.06.0`: the allowlist gates user-defined **functions** as well as
procedures, but they fail differently — blocked procedure →
`Neo.ClientError.Procedure.ProcedureNotFound`; blocked function →
`Neo.ClientError.Statement.SyntaxError` ("Unknown function"). Both are `ClientError`
subclasses.

> **⚠ The migration archive cannot run against this profile.**
> `scripts/migrations/*.cypher` use `apoc.periodic.iterate`, `apoc.create.*` and
> `apoc.util.sha256` — all outside `apoc.meta.*`, all measured as refused. The header of
> `hash_session_tokens_2026_03.cypher` lists "APOC plugin installed" as its
> prerequisite, which is necessary but **not sufficient**: these are hand-run against a
> session configured more permissively than compose. Widen the allowlist deliberately
> for the run, then put it back.

### 3. Procedure lockdown lives in compose, not `apoc.conf`

There is **no `apoc.conf` file** in this repo. The allowlist is set through
`NEO4J_*` environment variables on the `neo4j` service (shown above), which is stricter
than the older `unrestricted`-only advice: `allowlist` blocks the procedure outright
rather than merely removing its elevated privileges.

### 4. No triggers for business logic

```python
# ❌ WRONG - hidden reactive side effect
"CALL apoc.trigger.add('auto_timestamps', 'MATCH (n) SET n.updated_at = timestamp()', {})"

# ✅ CORRECT - explicit write in the backend
"MATCH (n:Task {uid: $uid}) SET n += $data RETURN n"
```

Triggers are invisible to review, untestable in isolation, and would sit outside the
allowlisted namespace anyway.

---

## Status

| Component | Strategy | Location | Status |
|-----------|----------|----------|--------|
| Semantic relationships | Pure Cypher | `query/cypher/semantic_queries.py` | ✅ Shipped |
| CRUD / search | Pure Cypher | `query/cypher/crud_queries.py` | ✅ Shipped |
| Writes / MERGE | Pure Cypher | `UniversalNeo4jBackend` | ✅ Shipped |
| APOC in product runtime | Removed | — | ✅ None remaining |
| Procedure allowlist | `apoc.meta.*` | `infrastructure/docker-compose.yml` | ✅ Enforced + tested (`test_apoc_allowlist_lockdown.py`) |
| Boundary enforcement | SKUEL001 / SKUEL021 | `scripts/lint_skuel.py` | ✅ Enforced + tested |
| Canary tests | Plugin liveness only | `tests/integration/test_apoc_canary.py` | ✅ Shipped (permissive fixture — deliberately) |
| Lockdown tests | Production profile, both directions | `tests/integration/test_apoc_allowlist_lockdown.py` | ✅ Shipped (own container, built from compose) |
| Batch writes via APOC | Rejected | — | ❌ Not adopted |

**See also:** [query_architecture.md](./query_architecture.md) for the two query
layers and the `build_*` functions.
