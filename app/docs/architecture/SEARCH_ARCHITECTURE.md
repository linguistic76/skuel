---
title: Search Architecture - Unified Search System
updated: 2026-12-24
status: current
category: architecture
tags:
- architecture
- search
- mega-query
- graph-aware
- unified-domains
- pedagogical
- semantic
related:
- QUERY_PATTERNS.md
- UNIFIED_USER_ARCHITECTURE.md
- ADR-023-curriculum-baseservice-migration.md
related_skills:
- skuel-search-architecture
---
# Search Architecture - Unified Search System

## Related Skills

For implementation guidance, see:
- [@skuel-search-architecture](../../.claude/skills/skuel-search-architecture/SKILL.md)

## Overview

SKUEL's search architecture consists of **three complementary systems** that work together to provide fast property-based search, rich graph-aware exploration, and context-personalized results:

```
┌────────────────────────────────────────────────────────────────┐
│                      SEARCH INFRASTRUCTURE                      │
├────────────────────────────────────────────────────────────────┤
│                                                                │
│  ┌─────────────────────┐         ┌────────────────────────┐   │
│  │   Simple Search     │         │   MEGA-QUERY           │   │
│  │   (Property-based)  │         │   (Context-based)      │   │
│  └─────────────────────┘         └────────────────────────┘   │
│           │                                │                   │
│           ▼                                ▼                   │
│  ┌─────────────────────┐         ┌────────────────────────┐   │
│  │ Graph-Aware Search  │◄───────►│   UserContext          │   │
│  │ (Relationship-based)│         │   (cross-domain state) │   │
│  └─────────────────────┘         └────────────────────────┘   │
│                                                                │
└────────────────────────────────────────────────────────────────┘
```

**Core Principle:** "Property filters for speed, graph patterns for depth, user context for personalization, semantic relationships for relevance"

## Searchable Entity Types (12 total)

All 12 entity types resolve through `SearchRouter._SERVICE_REGISTRY` to an
explicit constructor dependency whose parameter name matches the `Services`
field compose reads it from — guarded by
`tests/unit/models/test_search_router_registry.py` (registry key → constructor
param → `Services` field, so `supports_search()` can't lie).

| Group | Entity Types | SearchVisibility | Search Mode |
|-------|---------|-----------|-------------|
| Activity (6) | Tasks, Goals, Habits, Events, Choices, Principles | `OWNER_ONLY` | Graph-Aware |
| Curriculum (3) | Ku, PS, LP | `PUBLIC` (shared, no filter) | Graph-Aware |
| Learning Loop (3) | Exercise (`PUBLIC` — curriculum, ADR-091 S2), UserEntry (`OWNER_ONLY`), RevisedExercise (`OWNER_OR_ADDRESSEE`) | mixed | Graph-Aware |

**Ku inclusion (July 2026):** Ku joined `_SEARCHABLE_DOMAINS` once the content
campaigns made Kus full lessons (bodies + NOUS topic membership). The old
exclusion rationale ("divergent facade signature") was a facade-shape bug:
`KuService` exposed `search` as a delegation *method*; it now exposes the
sub-service as the `.search` *attribute* (same shape as `PsService`), which is
what `_get_search_service` resolves.

**Deliberate exclusions:**
- **FormTemplate / FormSubmission** — not routed through `SearchRouter`, so neither is in
  `/search` or `POST /api/search/unified`. Each service carries the search mixin's `search` under
  its own declaration: FormTemplate's is shared content (`PUBLIC` — no owner), so its search
  answers any reader. One door calls it: the search box on `/teaching/forms`
  (`GET /teaching/forms/list-fragment?q=` and the page's own `?q=`, TEACHER and above), over the
  templates' titles and instructions; a blank query lists instead. FormSubmission's search has no
  door; the form-template CRUD routes are admin `get` / `list`.
- **MOC** is emergent identity (any entity with `ORGANIZES` relationships), not an `EntityType`, and is not a standalone searchable domain.

**UserEntry privacy line (July 2026):** entries hold private user content (journal
periodic notes live in this store), so `SearchRouter.search(USER_ENTRY, ...)` REQUIRES
`user_uid` (refused otherwise). UserEntry is excluded from the default "All Types"
sweep and from `advanced_search` aggregation; it participates only when explicitly
requested AND user-scoped — an explicit `entity_types` filter routes through the
OWNS-scoped `graph_aware_faceted_search()` path, and a multi-type filter sweeps it
owner-scoped (`search_domains` threads `user_uid`; each domain's `SearchVisibility`
declaration decides what the uid means — see next section). ⚠️ The `/search` page
is no longer such a caller: UserEntry is off its result scope (below), and the
"My Entries" dropdown option is gone with it — entries are searched where they
live, on the profile hub, once that search is built.

```python
from core.models.enums.entity_enums import EntityType
from core.orchestrator.search_router import SearchRouter

_SEARCHABLE_DOMAINS: frozenset[EntityType] = frozenset({
    # Activity (6)
    EntityType.TASK, EntityType.GOAL, EntityType.HABIT,
    EntityType.EVENT, EntityType.CHOICE, EntityType.PRINCIPLE,
    # Curriculum (3)
    EntityType.KU, EntityType.PATH_STEP, EntityType.LEARNING_PATH,
    # Learning Loop (3)
    EntityType.EXERCISE, EntityType.REVISED_EXERCISE, EntityType.USER_ENTRY,
})
assert _SEARCHABLE_DOMAINS == SearchRouter._SEARCHABLE_DOMAINS  # a SearchRouter class attribute
```

**`_SEARCHABLE_DOMAINS` is what the ROUTER can search, not what a surface does.**
The `/search` page searches a narrower set — the seven kinds (the **6 Activity
Domains + Ku**), and revised exercises by Type — declared at its own entry point as
`SEARCH_PAGE_ENTITY_TYPES` / `SEARCH_PAGE_NAMED_ONLY` / `scope_to_search_page`
(`adapters/inbound/search_routes.py`), never as an edit to the router's sweep
default. A search with no Type searches the seven kinds; RevisedExercise is
searched only when the Type names it (§ Revised exercises on `/search`). PathStep
and LearningPath are off the page (the `/explore/library` catalog carries Ku +
PathStep with richer facets; LPs are navigated from `/learning-paths`), and so
are Exercise and UserEntry. The scope narrows the REQUEST, not just the dropdown, because a
filter-only removal would leave an unfiltered search still returning rows no
facet could reach. `/explore` and `/explore/library` share `faceted_search` and
are untouched by it — they send their own `entity_types`. The library declares
its scope at its entry point the same way: `LIBRARY_ENTITY_TYPES`
(`adapters/inbound/explore_ui.py`, Ku + PathStep). Its type facet reads a word
through `EntityType.from_string` and admits only those two types; a blank word is
both, and any other word is a bare 400 before any search runs. Its sort and
learning-level facets read the same way: a sort outside the four the panel offers
(`relevance` included) or a word that is not a `LearningLevel` value is a bare 400; a
blank sort is newest first, a blank level every level.

**See:** [`docs/roadmap/done/search-facet-redesign.md`](../roadmap/done/search-facet-redesign.md)
— the closure record for the arc that set this scope.

---

## Ownership Scoping — SearchVisibility (July 2026 ruling)

**Core Principle:** "One scoping mechanism for every strategy — the domain declares
its visibility, the persistence layer composes the Cypher."

This mechanism is chokepoint A of the ownership read-enforcement contract
([ADR-085](../decisions/ADR-085-ownership-read-enforcement-contract.md), ratified
2026-08-21): every read on behalf of a user passes either this clause (search
strategies under `search_visibility`; `get_visible_to_user` by-UID reads under
`read_visibility`) or route-mediated `verify_ownership` — and nothing may add a
third enforcement mechanism. The
write-side invariant the property predicate rests on (`user_uid` property ==
`:OWNS` owner at every write door) is ratified in
[ADR-086](../decisions/ADR-086-universal-owns-and-attends-attendance.md), which
also specifies the future `OWNER_OR_ATTENDEE` visibility member for Events
attendance (implemented only when the attendee surface wires).

`DomainConfig.search_visibility` (`core/models/enums/metadata_enums.py`) is THE
scoping declaration for text, tags, graph-traversal, and faceted search alike.
`DomainConfig.get_search_visibility()` derives it when unset — an ownership
relationship implies `OWNER_ONLY`, its absence implies `PUBLIC` — so a domain
declares it explicitly only where the derivation is wrong.

| Value | Domains | Semantics |
|-------|---------|-----------|
| `PUBLIC` | PS, LP, KU, Exercise | No ownership filter — shared curriculum content (every exercise is curriculum, authored in the content vault, ADR-091 S2, S4); discovery applies the publication gate |
| `OWNER_ONLY` | Activities, UserEntry | Property scope `n.{ownership_property} = $user_uid` on the domain's declared `DomainConfig.ownership_property` (default `user_uid`; Group declares `owner_uid` — ADR-086) — **every** strategy, faceted included (see the convergence note below) |
| `OWNER_OR_AUDIENCE` | UserEntry — as its `read_visibility` only | The owner arm OR the **audience fragment** (`build_audience_fragment`, ADR-088 §3): a direct `:SHARES_WITH`, or `:MEMBER_OF` / `:OWNS` of an **active** group the entry is `:SHARED_WITH_GROUP` to (strict `is_active = true`). A feedback request (`:SUBMITTED_TO_GROUP`) admits nobody here. Never a search declaration — `DomainConfig` refuses it |
| `OWNER_OR_ADDRESSEE` | RevisedExercise — search and the by-UID read | The owner arm OR the **addressee fragment** (`build_addressee_fragment`): `n.student_uid = $user_uid`, the student the revision answers (ADR-091 S1 "addressed to", ADR-085 §2). A share link is not read: it neither grants a revision nor takes it away. Every strategy, faceted included; without a user, no clause and the same refusals as `OWNER_ONLY` |

### Opening by UID follows `read_visibility` (ADR-088 §5)

`DomainConfig.read_visibility` is the audience of the by-UID read,
`get_visible_to_user`; it defaults to the search declaration, so a direct read and a
search agree by construction for every domain that declares nothing. UserEntry declares
`OWNER_OR_AUDIENCE`: an entry **opens** for whoever the share links name while its
**search** stays owner-only, because a search row carries `status` (the teacher's
verdict) and `processed_content` — what a recipient must never see (R6). Shared items
are discovered on the Shared page and the `/groups` hub, never by search. This is not a
third mechanism: the same clause builder, one more declared member, composed through the
same by-UID chokepoint. RevisedExercise declares no `read_visibility`: a revision opens
by uid for whom its search answers, `OWNER_OR_ADDRESSEE` (ADR-085 §2).

**The audience fragment is a composition point of its own.** `build_audience_fragment()`
(`crud_queries.py`, beside the clause) holds no owner arm; the clause's `OWNER_OR_AUDIENCE`
branch ORs it with the owner arm, and the list readers that return other people's entries
(the Shared-with-you group half and the `/groups` list, from Submit & Share PR 6b) compose it
alone, so whatever is listed can be opened. Audit its composers as ADR-085 audits the clause's.

### Body-chunk (RAG) reads compose the same clause, decided per parent

`:ContentChunk` rows carry no ownership of their own — the owning Entity does, and
the chunk index mixes two audiences: shared curriculum bodies (Ku / PathStep,
`chunks_body_content`) and user-owned knowledge notes (non-private UserEntries,
canon P3). `VectorSearchBackend.semantic_search_chunks` therefore composes the
audience on the **parent**, on **every** query — there is no unscoped chunk read:

| Parent `EntityType.is_user_owned()` | Predicate (all via the shared builders) |
|---|---|
| `False` (curriculum) | `build_publication_clause("parent")` — published bodies only |
| `True` (UserEntry) | `build_search_visibility_clause(OWNER_ONLY, entity_alias="parent")` — `parent.user_uid = $user_uid` — plus `coalesce(parent.private, false) = false` |

`viewer_uid=None` emits the curriculum half alone (fail-closed: an anonymous
reader, or a caller with no user in hand, sees no user's notes). The split is
read off `EntityType.is_user_owned()`, never a hand-kept list, so a future
chunked type is scoped by construction. `retrieve_scoped_chunks(user_uid=…)`
(Askesis) forwards the asking user as the viewer; `/search`'s body-chunk fold
passes none. The canon vault draw (`owner_uid`) narrows further; it does not
replace the viewer. ADR-085 gap **G8** (found and closed 2026-08-30).

### Entity index reads compose the same clause, decided by label

A vector or fulltext index is per label and answers the nodes that match, whoever
owns them. Every entity index read through `Neo4jVectorSearchService` reaches one of
three `VectorSearchBackend` doors — the vector door `query_vector_index`, its fulltext
twin `query_fulltext_index`, and `get_node_embedding`, the anchor of a
similar-to-this-node read — and its audience is the label's: `IndexReadAudience.for_label`,
read off the same `EntityType` authority:

| Label | Audience | Vector and fulltext doors | Anchor (a by-uid read) |
|---|---|---|---|
| Ku, PathStep, LearningPath (any shared label) | `SHARED` | `build_search_visibility_clause(PUBLIC)` — published nodes, any reader | no predicate — a draft anchor is read (ADR-085 §2) |
| Task, Goal (any user-owned label) | `OWNER_ONLY` | `build_search_visibility_clause(OWNER_ONLY)` — the reader's own nodes | the reader's own node |
| RevisedExercise (an addressed label, `EntityType.is_addressed()`) | `OWNER_OR_ADDRESSEE` | `build_search_visibility_clause(OWNER_OR_ADDRESSEE)` — the reader's own nodes and the nodes addressed to the reader | the reader's own node, or one addressed to the reader |
| `Entity` | `PER_ROW` | the chunk read's split, on the node: published shared content, plus the reader's own user-owned rows and the addressed rows addressed to the reader (never `private`); no reader → the shared content alone; a node with no `entity_type` passes no half | the same split, without the publication gate |
| ContentChunk, ReferenceChunk | `CHUNK` | refused — each has its own walled reader | refused |

Both index doors take the label, derive the index's name from it, and answer an `IndexHit` per
node: the node as its model, with its score. A node of a domain label is read as that domain's
class, a node of `Entity` as the class its `entity_type` names; a node its class refuses fails
the read (ADR-092 D8.1).

On `Entity`, a user-owned row is read as its owner's, the `user_uid` the owner predicate names,
and an addressed row as its addressee's too:

- **A `private: true` note is withheld from every reader, its owner included.** The writers give a
  private note no vector: `UserEntryService`'s embedding publishes (on create and on both update
  paths) skip it, the vault re-sync that marks a note private removes its stored vector, the
  embedding worker drops a request still waiting when the note is marked, and the embedding store
  (`EmbeddingsBackend.store_embedding_metadata`) refuses a private note. The gate is the read side
  for a vector set on a private note by a writer other than the store. The owner's own search of
  their notes is the `UserEntry` label's read (`OWNER_ONLY`, no private gate), which answers the
  owner the private note.
- **A RevisedExercise is read by the teacher who sent it and the student it is addressed to.**
  Every search and index read of the type answers both: its `search_visibility` (and the
  `read_visibility` that follows it) is `OWNER_OR_ADDRESSEE`, its fulltext label read and its
  anchor read the label's `OWNER_OR_ADDRESSEE`, and this split's addressed half admits the user
  its `student_uid` names. The three doors that open one by uid — `/api/revised-exercises/view`,
  `/revised-exercises/detail` and the Submit page — read through `get_visible_to_user`, so
  absent and not-yours are one 404. The student lists it through `list_for_student`
  (`/api/revised-exercises/my-revisions`). The `SHARES_WITH {role: 'student'}` link the revision
  write creates is read by none of them: a share link neither grants a revision nor takes it
  away. The chunk read shares the split, so it would read an addressed parent's chunks for its
  addressee; no addressed type is chunked.

The service passes the reader (`viewer_uid`, or `learning_aware_search`'s `user_uid`)
and refuses, before it embeds or queries, an owner-only read with no reader — as
`SearchRouter.search()` refuses an unscoped owner-only search — an addressed label's read
with no reader likewise, and every read of a chunk label. An anchor the reader may not read answers exactly as a uid that names
nothing (not found). A vector read whose audience drops rows asks the index for a
widening pool (10, 40, 160 × `limit`) until `limit` survive, since the index answers
its nearest nodes before the filter; a fulltext read needs none — the procedure
answers every match, so its one pass filters all of them before `LIMIT`. A domain
label's audience agrees with its domain's `search_visibility` for every label a
vector or fulltext index is built over, with no exemption, and a label added to either
with no decided audience fails `tests/unit/services/test_vector_read_audience.py`; the
reads over real indexes, the private note and the revision included, are
`tests/integration/test_vector_read_audience.py`.

### Facet vocabularies scope by the same DECLARATION, through a different builder

⚠️ **Not a third enforcement mechanism, and worth understanding why not.** The tag
vocabulary (`SearchRouter.tag_frequencies` → `SearchOperationsMixin.tag_frequencies` →
`distinct_values_raw`) returns distinct *strings*, not entity rows, and reaches the graph
through `build_distinct_values_query` rather than `build_search_visibility_clause`. It is
still governed by the SAME `SearchVisibility` declaration in the table above — the router
reads it per domain and decides the scope:

| Declaration | Vocabulary scope |
|---|---|
| `PUBLIC` | counted corpus-wide |
| `OWNER_ONLY` | counted for the caller ALONE; **skipped entirely without a `user_uid`** |
| anything else | **skipped** — an audience in share edges (`OWNER_OR_AUDIENCE`), or an addressee named by a second property (`OWNER_OR_ADDRESSEE`), is something the one `user_uid` property filter cannot express. Refusing beats answering wrongly; no tag scope holds a revision today |

Two properties keep this inside ADR-085's spirit rather than beside it: the decision input
is the same declaration (never a second notion of ownership), and **every failure direction
is closed** — an unrecognised or unscopable domain contributes nothing, so the vocabulary
shrinks rather than leaking. `build_search_visibility_clause`'s own docstring assigns that
fail-closed skip to `SearchRouter`, which is exactly where it lives.

⚠️ The one real divergence: `build_distinct_values_query` scopes on `user_uid`
specifically, while the shared clause honours `DomainConfig.ownership_property`. A domain
declaring another property (Group: `owner_uid` — ADR-086) is therefore **refused** by the
router rather than filtered on a property it does not write. Every domain reachable today
declares the default, so this is an assertion rather than an assumption.

**Composition point:** `build_search_visibility_clause()`
(`adapters/persistence/neo4j/query/cypher/crud_queries.py`) — the single
WHERE-fragment builder consumed by `build_text_search_query`,
`build_graph_aware_search_query`, `build_array_any_match_query`,
`build_array_contains_query`, `build_relationship_traversal_query`,
`build_knowledge_read_clause`, `_crud_mixin.get_visible_to_user`,
`faceted_search_raw`, and the Exercise listings that
render links to the by-UID read — `ExerciseBackend.get_ps_exercises_with_status`,
`get_exercises_for_curriculum`, `get_required_knowledge_for_user` and the step
page's anonymous `_KnowledgeContextMixin.get_exercises_for_path_step`. No strategy
carries its own ad-hoc filter. The lateral-target audience filter
(`LateralRelationshipBackend.get_relationships`) is the far-node predicate instead
(`build_far_node_clause`, the caller as owner): a lateral target is read across an
edge, so it answers the far-node question — the caller's own through any ownership
spelling, or published shared content. (The relationship traversal and array-contains
builders joined with the ADR-085 gap closures, PR-3: G3, G5; G4 closed on the far-node rule.)

**Faceted search converged onto the clause (August 2026).** Until then the
faceted path expressed OWNER_ONLY as an anchor `MATCH (user:User {uid:
$user_uid})-[:OWNS]->(entity)` instead of composing the clause, making it the
only strategy that read the `:OWNS` **edge** rather than the denormalized
`user_uid` **property**. The two were held equal by the write-door invariant
`user_uid property == :OWNS owner`, so both answers agreed on a healthy graph —
but the split was real, and the edge is the half that actually went missing in
production: a 2026-07 ingest batch stamped `user_uid` with no edge and an
owner's own Principles vanished from `/search`. Converging on the property also
bought the only index-seek plan at the time (`NodeIndexSeek RANGE INDEX
entity:Task(user_uid)` vs. a `:User` label scan + expand — every OWNER_ONLY
label carries a `user_uid` RANGE index; `User.uid` had none until the ADR-086
uniqueness constraint landed with the arc's final PR). `OWNER_OR_ADDRESSEE` keeps
the same shape: `RevisedExercise` carries a RANGE index on `user_uid` (its teacher)
and on `student_uid` (its addressee), and the faceted and text searches start from a
seek on each, one per arm of the clause.

The invariant is unchanged and still enforced at every `:OWNS` write door (ADR-086 § 1) — the `:OWNS`
edge remains the ownership signal for cascade deletes, sharing, and the adapter
Cypher that traverses it. What changed is that **search scoping no longer
depends on it.**

⚠️ **An `OWNER_ONLY` domain must declare the property it actually writes.** The
clause renders that visibility as a *property* predicate on
`DomainConfig.ownership_property` (default `"user_uid"`), so a declaration
pointing at a field the domain does not store is a predicate that is null for
every row — its search silently returns nothing. The property name is
identifier-validated twice (at DomainConfig construction and again at the
composition point) because it is interpolated as a Cypher identifier — it comes
from a frozen declaration, never from user input. `GroupService` is the one
non-default declaration: `Group` stores ownership in `owner_uid` and carries no
`user_uid`, so its config declares `ownership_property="owner_uid"` (ADR-086;
the fix for Codex P2 on #1079). Group remains deliberately absent from
`_SEARCHABLE_DOMAINS`, `_SERVICE_REGISTRY` and `_GRAPH_AWARE_DOMAINS` — wiring
it into search is a product decision, not a side effect — but its declaration
now scopes correctly if that day comes. Guarded by
`test_search_router_registry.py::TestOwnerOnlyDomainsCarryTheScopingProperty`,
which asserts every searchable OWNER_ONLY domain's declared property exists on
its model.

⚠️ **Every clause-composing surface passes `has_user=True` unconditionally, on
purpose.** `build_search_visibility_clause(OWNER_ONLY, has_user=False)` emits
**no predicate at all**, so deriving `has_user` from `user_uid is not None`
would turn a null uid into an unscoped query over every user's rows. Passing
True always emits `entity.{ownership_property} = $user_uid`, which on a null
parameter is a null predicate matching nothing — fail-closed.

This is one convention, not a per-surface judgement: `faceted_search_raw` and
all five strategy builders (`build_text_search_query`,
`build_graph_aware_search_query`, `build_array_any_match_query`,
`build_relationship_traversal_query`, `build_array_contains_query`) hold the
floor themselves rather than relying on an upstream refusal. The three text/tag/
graph builders derived `has_user` until 2026-08-28; the refusals above are still
the *first* line of defence, but they live in another module and
`advanced_search`'s skip keys on `EntityType.is_user_owned()` — a different
signal from the `search_visibility` the clause reads. Guarded by
`test_search_visibility_scoping.py::TestEveryBuilderFailsClosed` (a rule over
the builder list, so a sixth builder inherits it) and
`::test_faceted_null_user_fails_closed`.

**Fail-closed rules:**
- `advanced_search` without `request.user_uid` skips user-owned domains
  entirely and returns the `PUBLIC` domains — shared content is the unscoped
  floor. `/api/search/unified` always passes the authenticated uid.
- A raw-layer caller passing `user_uid` with no visibility declaration gets
  `OWNER_ONLY` scoping by default (scoping-by-default; PUBLIC must be declared).
- **`SearchRouter.search()` refuses an `OWNER_ONLY` domain with no user** —
  the text strategy's chokepoint. Only `PUBLIC` (shared curriculum) may be
  searched anonymously; a service
  that declares nothing is refused too (default-deny). A search over several
  kinds — `search_domains`, the cross-domain sweep, `intelligent_search`,
  `advanced_search` — leaves a refused domain out without naming it, so refusing
  reads as a skip there while keeping the fault visible to a direct caller; a
  domain whose search FAILED it names (§ A search over several kinds); a faceted
  search that named one domain answers the failure. When present,
  `user_uid` is forwarded unconditionally; the config declaration decides what
  it means.

**Why that gate exists (August 2026).** `build_search_visibility_clause` emits
*no* ownership predicate for `OWNER_ONLY` without a user, and names external
surfaces as responsible for the skip. Only `user_entry` had one, by name, in
`faceted_search`. An anonymous single-domain faceted call for any *other*
OWNER_ONLY domain declined at `_graph_aware_domain_search` (correctly), fell
through to `_simple_domain_search`, and reached `search()` with no scope —
returning every user's rows. `/api/explore/search` resolved its raw `?type=`
param through `EntityType.from_string` with no catalog whitelist and serves
anonymous callers, so `?type=revised_exercise` reached it; that door reads its
type facet against its catalog, `LIBRARY_ENTITY_TYPES`, and refuses any other type
with a 400. `_simple_domain_search`
compounded it by taking no `user_uid` at all, dropping the scope for
authenticated callers too. Both are fixed; the by-name `user_entry` guard in
`faceted_search` stays as the loud refusal at the entry point.

Guarded by `tests/unit/test_search_visibility_scoping.py` (clause shapes,
parenthesization, derivation, faceted composition, router forwarding),
`tests/integration/test_advanced_search_scoping.py` (per-strategy cross-user
negatives incl. faceted + the exercise visibility matrix, revert-verified
against pre-fix main), and
`tests/integration/test_owner_only_ownership_invariant.py` (the write-door
invariant and the two read surfaces over it).

**The anonymous faceted path's floors.** An anonymous `faceted_search` that names
one OWNER_ONLY domain takes the graph-aware single-domain search alone, and is
answered with no rows: `_graph_aware_domain_search`'s PUBLIC-only gate answers
before the domain is asked; beneath it, `graph_aware_faceted_search`'s refusal and
the faceted predicate. An anonymous request naming several domains, or none,
takes the cross-domain sweep — the scored text sweep (`search()`'s refusal, the
text predicate) or, under a filter, an explicit sort or no query, `_faceted_sweep`
(its PUBLIC-only gate, the service's refusal, the faceted predicate). Removing any
one floor returns no row. `test_advanced_search_scoping.py::test_faceted_no_user_fails_closed_for_user_owned_domains`
(one domain) and `::test_faceted_sweep_no_user_fails_closed_for_user_owned_domains`
(two domains, under each sweep) hold the outcome over a real graph; their
docstrings name, for each floor, the test of its own layer that goes red when
that floor alone is removed.

---

## The Three Systems

### 1. Simple Search (Property-Based)

**Purpose:** Keyword search over a node's own properties — case-insensitive
`CONTAINS` over the domain's `search_fields`; it applies no facet filter

**When Used:** the scored cross-domain sweep (a relevance-sorted text query naming
several domains or none — `search_domains`), `advanced_search`'s text strategy,
`intelligent_search`'s curriculum domains, and `faceted_search` with
`domain=knowledge` (the Ku text search). A request that names one graph-aware
domain never falls back to it: that domain's failed search is answered as the failure.

**Implementation:** `SearchRouter.search()` → domain service `.search()`

**How it Works:**
1. `SearchRouter` receives `SearchRequest`
2. Routes to the domain search service's `.search()` — inherited from
   `BaseService` (`SearchOperationsMixin`), never defined per domain and never
   called directly from routes
3. The backend builds Cypher via `build_text_search_query()`
   (`adapters/persistence/neo4j/query/cypher/crud_queries.py`): case-insensitive
   `CONTAINS` over the domain's configured `search_fields`, visibility-scoped
   by `build_search_visibility_clause()`
4. Returns results sorted by the domain's `search_order_by`

**UI Mapping:** `/search` carries **two scope facets**, and they are mutually
exclusive. **Type** — the **6 Activity Domains**, since the facet redesign, and
revised exercises — optionally with its per-type context filters (status,
priority, frequency, event type, urgency, strength; for revised exercises,
Progress). **Nous** — the topic vocabulary, which puts the page in
*knowledge mode* and reveals the four knowledge context filters (SEL category,
learning level, content type, educational level). Nous is how Ku is reached now
that it has no Type option.

⚠️ The exclusivity is a property of the query, not a UI preference: `nous` is an
array property only curriculum nodes carry, and the faceted sweep applies it as a
WHERE clause to *every* swept domain, so `Type=Task, Nous=body` returns zero rows
by construction. The markup enforces it by disabling whichever control is not in
use (`x-bind:disabled`); htmx omits disabled elements from a request, so the
unused scope is absent rather than blank. The page's address can choose a Type but never a
Nous (§ The search page's address). See `ui/search/components.py`
§ *Mutually exclusive scope facets* and `searchFilters.isKnowledgeMode` in
`static/js/skuel.js`.

The **Tags** facet is not a scope facet and does not participate in that exclusivity:
`tags` is an `Entity` base field, so it filters every swept domain and its vocabulary spans
the page's whole result set, scoped per-user for the OWNER_ONLY half — see § Ownership
Scoping → *Facet vocabularies*.

```python
from core.models.enums import Domain
from core.models.search_request import SearchRequest

# "knowledge" routes to the Ku text search, which reads the query text alone —
# for SEL category, level or Nous facets on Ku, name it by entity_types=[EntityType.KU]
request = SearchRequest(query_text="meditation", domain=Domain.KNOWLEDGE)
response = await search_router.faceted_search(request, user_uid)
```

---

### 2. Graph-Aware Search (Relationship-Based)

**Purpose:** Rich relationship context leveraging Neo4j's graph structure

**When Used:** All 12 graph-aware domains when relationship filters are present, or always for graph-aware domains

**Implementation:** `SearchRouter.faceted_search()` → domain service `.graph_aware_faceted_search()`

**How it Works:**
1. `SearchRouter` routes to `_graph_aware_domain_search()` (checks `_GRAPH_AWARE_DOMAINS`)
2. Domain service executes `graph_aware_faceted_search(request, user_uid)`
3. Builds Cypher with:
   - Visibility scoping per the domain's `SearchVisibility` declaration
     (`OWNER_ONLY`: the owner predicate on `ownership_property`; `PUBLIC`: the publication
     gate only), composed by `build_search_visibility_clause`
   - Property filters from `SearchRequest`
   - Graph pattern filters (`ready_to_learn`, `supports_goals`, etc.)
4. Reads each row back as a `SearchHit` (`core/ports/query_types.py`): the node read by the
   mapper as its domain's model, with its one-hop neighbours (`graph_context`, each a
   `GraphNeighbour` holding the neighbour's title) for the two domains whose configs set
   enrichment patterns — Exercise, RevisedExercise; see § Domain-Specific Graph Search. A
   node its model refuses fails the domain's search.
5. Answers the domain's hits or the domain's failure — no text-search retry and no
   other domain in its place. A signed-out caller on a domain that is not `PUBLIC`
   gets no rows, and the domain's search is never called.

**UI Mapping:** "Graph Relationships" sidebar section — Ready to learn, Builds on known, In active path, Supports goals, Builds on habits, Applied recently, Aligned with values, Next logical step (`ui/search/components.py` `_relationship_checkboxes`)

```python
from core.models.enums import Domain
from core.models.search_request import SearchRequest

# Graph-aware with relationship filters
request = SearchRequest(
    query_text="python",
    domain=Domain.TASKS,
    ready_to_learn=True,
    supports_goals=True,
)
response = await search_router.faceted_search(request, user_uid)
# A Task hit's graph_context is empty: the Task config sets no enrichment patterns
```

---

### 3. MEGA-QUERY (Context-Based)

**Purpose:** Build complete user state (`UserContext`) for the intelligence services

**When Used:** Daily planning, ZPD assessment, Askesis — NOT the search path

**Implementation:** `/adapters/persistence/neo4j/user_context_queries.py`

**How it Works:**
1. One plan-cached statement per read family (`RICH_CONTEXT_STATEMENTS`), run
   concurrently and merged into one map
2. Fetches the user's state across all entity types
3. Powers the intelligence services (daily plan, ZPD, alignment)

**Relationship to Search:**
- NOT part of any search query — `SearchRouter` never builds a `UserContext`,
  so searching stays fast and adds no MEGA-QUERY latency
- Search gets its per-user awareness a cheaper way: the graph-relationship
  filters reference `$user_uid` directly inside each domain's own Cypher
  (see the walkthrough below)
- `build_rich(user_uid, window="30d")` extends MEGA-QUERY with activity
  window data — again for intelligence features, not search

---

## How They Work Together

### Request Flow

The public entry point is always `SearchRouter.faceted_search()`. The names
below the router are private routing helpers (`_`-prefixed) — you never call
them directly; they show where a request goes inside the router.

```
User types in the search box, or changes any filter
       │  (every control carries hx-get="/search/results" — HTMX re-fires
       │   the search with ALL current filters via hx-include)
       ▼
/search/results route (adapters/inbound/search_routes.py)
       │  SearchRequest.from_form_params() — normalizes empty→None,
       │  checkbox→bool, parses enums; invalid values → friendly error
       ▼
SearchRouter.faceted_search(request, user_uid)      ← THE public entry point
       │
       ├─ one domain named? (the Type dropdown, the library's type, or request.domain)
       │    ├─ YES, a graph-aware domain → _graph_aware_domain_search()
       │    │     → BaseService.graph_aware_faceted_search()
       │    │       → backend.faceted_search_raw()   ← builds the Cypher
       │    │         (owner predicate + property filters + text search
       │    │          + relationship-filter fragments + enrichment)
       │    │     a failed search → answered as the failure (no retry, no sweep)
       │    │     signed out + not PUBLIC → no rows; the domain is never asked
       │    ├─ YES, domain=knowledge → _simple_domain_search()  (the Ku text
       │    │     search; a failure is answered)
       │    ├─ YES, a domain value neither search carries → swept, as NO
       │    └─ NO (several entity types, or none) → _cross_domain_search()
       │          (sweeps the named domains, or every searchable one but
       │           UserEntry; a failed domain is named in failed_domains;
       │           every searched domain failed → answered as the failure)
       │
       ├─ enable_semantic_boost checked? → _augment_with_body_chunks()
       │    (FULL tier: vector search over lesson-body ContentChunks folds
       │     body hits into their parent Ku/PathStep cards; fails soft)
       │
       └─► SearchResponse
             - results: SearchHits (the entity's model; its neighbours on the
               graph-aware path, for Exercise and RevisedExercise only) and
               SearchCards (the text sweep's and the body fold's cards), each
               naming its kind
             - total / limit / offset (the page window; `total` = rows in this
               page — search is top-N, no match-set count; #555 ruled DROP)
             - search_time_ms (shown in the results header)
             - failed_domains (the kinds a sweep could not search; the page
               names them above the results)
```

### One Search, End to End (worked example)

What actually happens when you type **"python"**, set Type to **Tasks**, and
check **Ready to learn**. The Cypher below is assembled by
`faceted_search_raw` (`adapters/persistence/neo4j/_search_raw_mixin.py`) from
three sources — the ownership predicate (from `build_search_visibility_clause`,
per the domain's `SearchVisibility`), the text filter (from `search_fields`),
and the relationship-filter fragment (from
`adapters/persistence/neo4j/query/cypher/relationship_filter_fragments.py`,
quoted verbatim):

```cypher
// A plain label MATCH — no ownership pattern. Scoping is a WHERE predicate
// so that one clause builder serves every strategy and every visibility.
MATCH (entity:Task)

WHERE 1=1
  // 1. Ownership scoping: only YOUR tasks survive. $user_uid is a query
  //    parameter — user data is never spliced into the query text. Each
  //    relationship fragment below binds its OWN (user:User {uid: $user_uid});
  //    none depends on this predicate having bound one.
  AND (entity.user_uid = $user_uid)

  // 2. Text search over the domain's configured search_fields
  //    (title + description for Tasks). Case-insensitive substring match.
  AND (toLower(entity.title) CONTAINS $query_text
       OR toLower(entity.description) CONTAINS $query_text)

  // 3. "Ready to learn" = the task has NO prerequisite knowledge
  //    you haven't mastered yet. Double negative on purpose:
  //    "no prerequisite exists that is not mastered".
  AND NOT EXISTS {
      MATCH (entity)-[:REQUIRES_KNOWLEDGE]->(prereq:Entity)
      WHERE NOT EXISTS {
          MATCH (user:User {uid: $user_uid})-[:MASTERED]->(prereq)
      }
  }

// 4. Graph enrichment: one OPTIONAL MATCH per pattern in the domain's
//    DomainConfig.graph_enrichment_patterns. The Task config sets none, so a
//    Task search has no such clause; an Exercise search adds, for example:
//    OPTIONAL MATCH (entity)-[:REQUIRES_KNOWLEDGE]->(required_knowledge:Entity)
//    with collect(DISTINCT {required_knowledge_uid: ..., required_knowledge_title: ...})
//    in the RETURN.

RETURN entity
LIMIT $limit
```

Reading it as a founder: `MATCH` walks edges (the arrows ARE the
relationships), `EXISTS { ... }` asks "is there such a path?" without
returning it, and everything prefixed `$` is a parameter — the only way user
input ever reaches a query. Every relationship-filter checkbox on `/search`
maps to exactly one fragment like step 3; they are all in
`relationship_filter_fragments.py`, each a self-contained boolean anchored on
`(entity)`.

### Complementary Design

| System | Speed | Depth | Personalization |
|--------|-------|-------|-----------------|
| Simple Search | Fast | Property-only | Owner scope only |
| Graph-Aware | Moderate | Rich relationships | Query-time (`$user_uid` inside the Cypher) |
| MEGA-QUERY | N/A (background) | Complete state | Powers the intelligence services, not search |

---

## Pedagogical Tracking

### Learning State Progression

Users progress through knowledge content via Neo4j relationships on KU nodes:

```
NONE → VIEWED → IN_PROGRESS → MASTERED
```

### Relationship Types

| Relationship | Direction | Purpose |
|--------------|-----------|---------|
| `VIEWED` | `(User)-[:VIEWED]->(KU)` | User has seen this content |
| `IN_PROGRESS` | `(User)-[:IN_PROGRESS]->(KU)` | User is actively learning |
| `MASTERED` | `(User)-[:MASTERED]->(KU)` | User has acquired knowledge |

### Ku Learning State

Ku has native two-tier learning state on `KuBackend` (no PsService dependency):

```python
ku_uid = "ku.mind.attention"

# Two-tier learning state (Ku-native, via KuService -> KuBackend)
await ku_service.mark_as_studying(user_uid, ku_uid)   # IN_PROGRESS
await ku_service.mark_as_understood(user_uid, ku_uid)  # MASTERED (self-reported, score=0.7)
state = await ku_service.get_ku_learning_state(user_uid, ku_uid)  # {is_studying, is_understood}
```

PathStep has richer learning state via `PsMasteryService` (VIEWED, IN_PROGRESS, MASTERED, BOOKMARKED, MARKED_AS_READ).

### Learning Progress Filters

Three filters in `SearchRequest` let users find content by learning state:

| Filter | Field | Cypher Pattern |
|--------|-------|----------------|
| Not Yet Viewed | `not_yet_viewed=True` | `NOT EXISTS { (user)-[:VIEWED\|IN_PROGRESS\|MASTERED]->(entity) }` |
| In Progress | `viewed_not_mastered=True` | `EXISTS { VIEWED\|IN_PROGRESS } AND NOT EXISTS { MASTERED }` |
| Ready to Review | `ready_to_review=True` | `EXISTS { MASTERED }` whose `mastered_at` is at least 30 days ago |

Each is a fragment in `relationship_filter_fragments.py`, anchored on the searched `(entity)`.

### Learning State in Results

No search writes a learning state into a hit's `graph_context`. `graph_aware_faceted_search`
fills it from its domain's `graph_enrichment_patterns` alone: per pattern, the neighbours under
the pattern's context name (§ Domain-Specific Graph Search).

`learning_aware_search` (`core/services/neo4j_vector_search_service.py`) computes a learning
state per result: each `IndexHit` it answers holds
`learning_state` — `"mastered"`, `"in_progress"`, `"viewed"` or `"none"` — beside the boost it
applied. Inside `advanced_search`, `SearchRouter._create_match_reason` puts the state's label
("Already mastered", "Currently learning", "Previously viewed", "Not started") into the
result's `match_reason`, but no route sends `advanced_search` a learning-aware request:
`/api/search/unified`, its one route, binds no `enable_learning_aware`, and the `/search` page,
which runs `faceted_search`, offers no learning-aware control (§ Semantic Search → *Entry
point*). Its other callers, the user-context
hub's `daily_planning.py` and `learning_intelligence.py`, read each hit's entity (and
`learning_intelligence.py` its boosted `score`), never its `learning_state`. So no response
carries a result's learning state or its label.

### UI Badges

The `/search` result card's `_render_graph_context` (`ui/search/components.py`) draws a
learning badge from the context's `learning_state`:

| `learning_state` | Badge | Variant |
|------------------|-------|---------|
| `"mastered"` | ✅ Mastered | `BadgeT.success` |
| `"in_progress"` | 📖 Learning | `BadgeT.info` |
| `"viewed"` | 👁️ Viewed, with `(Nx)` when `view_count` is an int above 1 | `BadgeT.secondary` |
| absent, or any other value | *(no badge)* | — |

A hit's `graph_context` holds only neighbours, so no result carries that key (above), and the
card draws no learning badge.

The same renderer reads three context names, each a sequence of the neighbours
`graph_aware_faceted_search` found (`GraphNeighbour`s), and names them by their titles in the
badge's tooltip ("Unknown" for a neighbour that stores no text title — the backend reads a
title that is not text as none). A name that holds no sequence draws no badge. Each count reads
singular for one neighbour (`1 prerequisite`) and plural otherwise:

| Context name | Badge | Tooltip |
|--------------|-------|---------|
| `prerequisites` | `N prerequisites` (`BadgeT.outline`); with `prerequisites_met` `True`, `✓ N prerequisites met` (`BadgeT.success`), with `False`, `⚠ N prerequisites required` (`BadgeT.warning`) | the first three |
| `enables` | `→ Unlocks N topics` (`BadgeT.secondary`) | the first three |
| `supporting_goals` | `Supports N goals` (`BadgeT.primary`) | every one |

The prerequisites badge makes its met / required claim only for `True` or `False`; any other
value, or none, states the count alone. No search computes `prerequisites_met`, so a result's
prerequisites badge states the count and makes no claim. Of the three names only
`prerequisites` is generated by anything: the PathStep registry's `REQUIRES_STEP` pattern
(`generate_graph_enrichment("PathStep")`), which no config carries; `enables` and
`supporting_goals` are generated by nothing. The two configs that carry patterns, Exercise and RevisedExercise, produce names this box does not
read, and `/search` scopes its requests to the six Activity domains and Ku
(`scope_to_search_page`), whose configs set no patterns, or, by Type, to revised exercises,
whose card is its own (`_render_revision_card`, § Revised exercises on `/search`): the card
draws no context badge.
`tests/unit/ui/test_search_card_graph_context.py` holds what the card reads and which of its
names anything generates; `tests/integration/test_search_card_graph_context.py` renders the
card from two real searches: a PathStep search whose config, built in the test, carries the
registry's `prerequisites` pattern (one badge), and an Exercise search (no box).

Every badge sits inside the box's `bg-muted`. The unit test measures each badge the box can
draw, composited over the box as the browser draws it (theme tokens from
`static/css/input.css`, Tailwind's palette from the compiled `static/css/output.css`), in the
light and the dark theme, against AA for text (4.5:1). The `enables` and "viewed" badges take
`BadgeT.secondary` because `BadgeT.ghost`'s muted-foreground text is 4.34:1 on light muted.
The goals badge's `BadgeT.primary` is below AA there, 4.13:1 light and 3.50:1 dark; the test
holds it as a strict expected failure.

### Revised exercises on `/search`

The page searches revised exercises only when its **Type** is "Revised exercises"
(`SEARCH_PAGE_NAMED_ONLY`, `adapters/inbound/search_routes.py`); the search with no Type
stays the seven kinds. The search is `RevisedExerciseService`'s own faceted search, so it
answers a revision's owner (the teacher who sent it) and its addressee (the student,
`student_uid`) — `SearchVisibility.OWNER_OR_ADDRESSEE`, § Ownership Scoping. With nothing
typed the Type lists every revision the reader may read, newest first; a query narrows it,
matching the revision's `title` ("Revision N") and `instructions`, and the title of the
exercise it revises (`RevisedExerciseBackend._faceted_text_match`, one `EXISTS` in the same
statement).

**The card** (`_render_revision_card`, `ui/search/components.py`) is headed by the title of
the exercise the revision revises (the row's `revises_exercise` neighbour; the revision's own
title when that exercise is gone), then "Revision N · from <teacher>" to its student and
"Revision N · to <student>" to its teacher, then the instructions. Its badge names the
revision's state: "To do" / "Turned in" / "Closed: work approved" to the student, "Not turned
in" / "Turned in" / "Closed: you approved" to the teacher (the closed badge takes the outline
variant: the neutral one is 4.34:1 on light, below AA). The words are one table,
`REVISION_BADGE` (`ui/learning_loop/revision_badge.py`), which the revision page the card opens
draws its badge from too.

**One rule decides the state** — `build_revision_state`
(`adapters/persistence/neo4j/query/cypher/relationship_filter_fragments.py`), composed by every
reader: the card, both Progress choices, the user context's pending revisions
(`SUBMISSION_STATS_QUERY`), the review queue's Waiting view and the student page's Revision
Requested bucket (`_review_queue_tail`, for the `revision_requested` read only) and the revision page's standing read, through
`build_revision_standing` (the same arms, written once, yielding the entry the winning arm
matched). Its arms, in order: **turned in** — an entry whose
`user_uid` is the revision's `student_uid` fulfils it (`FULFILLS_REVISED_EXERCISE`, or
`FULFILLS_EXERCISE` when its exercise is gone; `build_addressee_turned_in`), whatever reviewer
that turn-in asks; **closed** — the revision's own approval stamp (`answer_approved_at`), which
the approval writes on each revision answering the entry it approves, in the statement that
writes `completed`; **turned in** — the addressee owns a later version of the revision's own
exercise (`original_exercise_uid`, the lineage the answered entry's `turn_in_exercise_uid`
names) handed in after the revision was sent (its `created_at`, an ISO string, later than the
revision's zoned datetime, both read through `datetime()`); otherwise **to do**. No arm reads
the entry the revision answers, so its state outlives that entry's delete (ADR-040 § A Revision
Outlives the Entry It Answers). The later version is sought by the addressee's uid and the
revision's exercise on the composite `user_entry_user_lineage_revision_idx`, the read naming
the index (`USING INDEX SEEK`), and each one found is held to his `OWNS` edge: the arm reads
his entries in that lineage, not everything he owns
(`tests/integration/test_revision_rule_reads_cost.py` holds each text that composes the rule,
the turn-in statement included, to reading no more for it as he owns more outside that
lineage). A turn-in
against it reads turned in even when the entry it answers is approved, since that arm comes
first. The turn-in door refuses one sent after an approval, but the state stands where a
turn-in asking no one is followed by an approval (it is no feedback request, so the approval's
check for a newer version handed in does not count it), where an approval lands while a turn-in
is in flight (ADR-040 § Turning In Against a Revision, the tie), and in data written before the
door's rule. A later version after an approval reads closed; a version handed in before the
revision was sent does not answer it. Anyone else's turn-in never counts: the turn-in door
refuses everyone but the addressee (`SharingBackend.query_user_can_use_exercise`), yet an entry
of the teacher's own can stand in the graph, and the hit's `graph_context["submissions"]` then
lists it; the card never reads it. The state is read in the search's own statement
(`RevisedExerciseBackend._faceted_row_facts`, returned as `row_facts` with the two names and
carried to the page as the hit's `row_facts`), and the state is never stored (every revision is written
`draft`): closed reads the approval's stamp, a fact, not the state.

**Progress** (All / To do / Turned in, form param `revision_state`) is the Type's one context
filter, shown and enabled only while the Type is revised exercises (`entityTypeFilters`,
header "Revision Filters"). It becomes `revision_to_do` / `revision_turned_in`, relationship
filters applied in the same statement (the rule's state is to do / turned in); a closed
revision is listed under All only, and no Progress word or address word names it; a word
outside the three is no filter, as the page's other facets treat an unknown value. The page's other controls apply to a revision as their
fragments read it: Sort orders it; Nous and its sub-topic are disabled by the Type; a Tag
answers none (a revision carries no tags); of the eleven learning-progress and graph
checkboxes, "Not yet seen" and "Ready to learn" pass every revision and the other nine answer
none; Semantic boost changes nothing.

**Cost on the keystroke path**: the Type sends one statement, and one more to record the
search when there is query text (`search.executed`); the search with no Type is unchanged.
**Empty**: the whole list (the Type, nothing else narrowing it) says "No revised exercises
yet."; a search with no query text never quotes one ("No results found"). A failed revision
search answers "Search error: …" (a search that names one kind answers its failure).
Pinned by `tests/integration/test_search_page_revisions.py` (the teacher's own turn-in
seeded), `tests/integration/test_revision_progress.py` (every case of the rule, each reader,
the Waiting view), `tests/integration/test_revision_rule_reads_cost.py` (what the rule reads)
and `tests/unit/test_search_page_revisions.py`.

### The search page's address

`GET /search` reads three names from its address (`read_page_address`,
`adapters/inbound/search_routes.py`): `entity_type` — a value of the Type list
(`ENTITY_TYPE_CHOICES`, `ui/search/components.py`; an input alias such as
`Revised-Exercise` reads as its Type); `revision_state` — `to_do` / `turned_in`, kept only
with the revised-exercise Type (with another Type or none it is no filter); `query` —
trimmed, cut at 200 (`SEARCH_PAGE_QUERY_MAX`, also the search box's `maxlength`, so the
query the results answer for is the one the address carries). The page draws them chosen and runs their
search itself, drawing its answer where the prompt would stand: the page's own reads are
10 statements, a Type adds the faceted statement (11), a Type and a query add the search
event too (12), a query alone adds the plain search (18: its seven kinds and the event). A
Type outside the list or a Progress word outside its two answers a bare 400
(`refuse_malformed`) — the links SKUEL writes and the address the page writes back never
carry one. The results fragment's own treatment of an unknown word is unchanged: it is no
filter there (§ UI Mapping, `SearchRequest.from_form_params`).

The Type select is bound with `x-model.fill`: `searchFilters` starts with an empty
`entityType`, and a plain `x-model` writes that over the server's choice on the first
frame (the select reading "All Types" over the chosen kind's results, Progress hidden);
`.fill` makes the component adopt the select's value. The address chooses a Type, never a
Nous — an address naming both draws the Type alone — so the two scope facets stay
mutually exclusive: the page can start in Type mode and reaches Nous mode only after its
Type is cleared.

Every answer `/search/results` draws in the results region carries `HX-Replace-Url` with the same three names
(`results_address`; a word the page would refuse is left out, so the address always reads
back): a reload and a bookmark draw what is on screen, and Back leaves the page in one
press (replace, not push). Sort and the other filters are neither written nor read. Three
links open the page on revised exercises (`REVISED_EXERCISES_SEARCH_HREF`,
`ui/search/links.py`): the GradeBook's "Your revisions", the revision page's "All your
revisions →" and the review queue's Waiting view's "Every revision you sent, turned in or
not →" — each shown to every reader of its page, with no count, so none adds a statement.
Pinned by `tests/integration/test_search_page_address.py` and
`tests/unit/test_search_page_address.py`. The bare page is opened by the chrome — the top
bar's search icon where the bar has room for it, its `/settings` row where it has not
(`ui/layouts/navbar.py`, pinned by `tests/unit/ui/test_navbar.py`) — and by the Page Not Found
page's "Search" button; a signed-out reader is sent to sign in first.

---

## Semantic Search

Semantic search integrates SKUEL's graph relationship infrastructure with vector search for context-aware and personalized results.

### Two Modes

**1. Semantic-Enhanced Search** — boosts results based on semantic relationships

```python
from core.models.search_request import SearchRequest

request = SearchRequest(
    query_text="python programming",
    enable_semantic_boost=True,
    context_uids=["ku.programming.python-basics", "ku.programming.functions"],
)
# SearchRouter calls: vector_search.semantic_enhanced_search(...)
```

**Algorithm:**
1. Initial vector search (fetch 2× limit for coverage)
2. For each result, query semantic relationships to `context_uids`
3. Calculate semantic boost: `boost = Σ(type_weight × confidence × strength) / count`
4. Combine: `final_score = vector_score × 0.7 + semantic_boost × 0.3`
5. Re-rank by enhanced score

**2. Learning-Aware Search** — personalizes based on user's learning progress

```python
from core.models.search_request import SearchRequest

request = SearchRequest(
    query_text="python programming",
    enable_learning_aware=True,
    user_uid="user_2b8e4d0a6c1f9573",
    prefer_unmastered=True,
)
# SearchRouter calls: vector_search.learning_aware_search(...)
```

**Boost strategy:**

| State | Multiplier | Rationale |
|-------|-----------|-----------|
| NOT_STARTED | +15% | Prioritize discovery |
| IN_PROGRESS | +10% | Currently learning — highly relevant |
| VIEWED | 0% | Seen but not active |
| MASTERED | −20% | Already known |

**Note:** the boost is applied for the labels a learner's VIEWED / IN_PROGRESS / MASTERED edges reach — `LEARNING_STATE_LABELS` (`Ku`, `PathStep`) in `neo4j_vector_search_service.py`. Any other label is searched without it; `Entity` (the whole corpus, every user's rows among it) is deliberately not accepted — a learning-aware caller names each hit as a unit of knowledge, so the hub's methods 1 and 5 search the `Ku` index.

**Note:** both modes query `{label.lower()}_embedding_idx` for whatever domain is in
scope (`NeoLabel.from_domain(entity_type)`), and only the labels in
`EmbeddingGeometry.INDEX_LABELS` have one. A domain outside it returns nothing and
falls through to standard search without saying so — see
[../roadmap/deferred-work.md](../roadmap/deferred-work.md) § Label-Generic Vector Rung
Has No Index for Most Domains. Both modes read as the request's user: Task and Goal
answer that user's own nodes (§ Ownership Scoping → *Entity index reads*).

**Entry point:** both modes run inside `SearchRouter.advanced_search()`, on a request
that sets `enable_learning_aware`, or `enable_semantic_boost` with `context_uids`
(`has_semantic_boost()` requires both). **No route sends `advanced_search` such a request:** the
`/api/search/unified` endpoint, `advanced_search`'s one route, binds no flag and no
`context_uids`, and the HTML `/search` page runs `faceted_search`, where the
Semantic-boost checkbox drives the body-chunk fold below. `faceted_search` reads neither
learning-aware field, so the page draws no Learning-aware or Prefer-new-content control and
`/search/results` binds neither: a link that carries one is answered as the same link
without it (`tests/unit/test_search_page_sends_what_its_search_reads.py`).

### Body-Chunk Semantic Layer (`/search` UI)

**What it reaches:** Ku/PS ENTITY vectors are frontmatter-only by design (ADR-074 —
title/summary/description); a lesson's **body prose** lives on `:ContentChunk` nodes
(the `chunks_body_content` ingestion configs).
Frontmatter text/faceted search cannot see that prose. The body-chunk layer is the one
`/search` path that does.

**How it works:** `SearchRouter.faceted_search` (THE `/search` HTML entry point) runs
its normal frontmatter/graph/faceted search, then — when the `enable_semantic_boost`
checkbox is on — folds in lesson-BODY hits:

1. Embed the query, search `:ContentChunk` via `find_similar_chunks_by_text`
   (`min_score = body_chunk_search_min_score`, default **0.68** in `VectorSearchConfig`,
   whose comment records how it was chosen: it admits a matched passage inside a long
   chunk and stays above the off-topic noise, so the empty state still holds for
   gibberish). The search is **scoped to the active facets** —
   `parent_filters = request.to_property_filters()` applies the same nous/level/…
   membership to the chunk's owning Entity that the frontmatter path applies, so a
   filtered `/search` (e.g. `nous=body`) never leaks lesson bodies from other topics.
2. Map each chunk to its owning Ku/PS Entity, **dedupe to the best-scoring chunk per
   parent** (a lesson is as relevant as its single most on-point passage), and drop
   parents already in the base results or outside the in-scope curriculum type.
3. Append the **PARENT** as a result card (`SearchCard`, never a raw chunk) — the matched
   passage becomes the card description; its `kind` is the parent's EntityType value so
   the card links through `entity_detail_href`.

Gated on the **raw** `enable_semantic_boost` flag (not `has_semantic_boost()`, which
also requires `context_uids`). Scope: a single Ku/PS domain search adds that type's
bodies; a cross-domain search adds the bodies of the curriculum domains **in the
request's own entity-type scope** — both for a Ku+PathStep request, Ku only on
`/search`, and none at all (no vector call) for a sweep carrying neither. A domain
excluded from the frontmatter results must not re-enter through the Digital layer.

**Tier discipline (ADR-043):** Digital-layer enhancement. `INTELLIGENCE_TIER=core` has
no vector service — the augmentation **fails soft** (never raises), so the Analog
frontmatter/faceted search stands alone as a complete search, not a degraded one.
`find_similar_chunks_by_text` unavailable / erroring / empty all leave the base results
unchanged.

It no longer fails soft *silently*: every exit stamps `SearchResponse.body_fold`
(`BodyFoldReport`, August 2026) with what the fold did — `NOT_ATTEMPTED` /
`UNAVAILABLE` / `FAILED` / `COMPLETED`, plus the passages that cleared the score floor
and the parent cards appended. Without it a chunk-blind response is indistinguishable
from a chunk-aware one that matched nothing, which is the state `/search` is in whenever
no passage clears 0.68. `COMPLETED` with zero candidates is the HEALTHY empty case —
`is_degraded()` is false for it and for `NOT_ATTEMPTED`.

**The fold appends; it never promotes.** Body parents are concatenated after every
frontmatter result, and a parent already present from frontmatter is deduped out of the
body list, keeping its frontmatter rank. So the single best-matching passage in the
corpus cannot lift its parent above a weaker title match.

**Code:** `SearchRouter._augment_with_body_chunks` /
`_aggregate_body_chunk_parents` (pure, DB-free dedup) /
`_chunk_hit_to_result` in `core/orchestrator/search_router.py`.

**Scoped Ask (RAG counterpart):** `SearchRouter.retrieve_scoped_chunks(request, …)`
is the chunk-level sibling of `faceted_search` — where the latter returns entity
cards, this returns the passages that ground an Askesis answer. Both take the same
`SearchRequest` and apply `to_property_filters()`, so **Ask and Find share one
facet→scope path**: a `nous` topic on the Askesis composer narrows the retrieved
passages exactly as it narrows `/search` cards. Askesis's `ContextRetriever` routes
`_find_similar_chunks` through this method (search_router post-wired in compose);
returns an `unavailable` error on the CORE tier (no vector service) so the caller
fails soft. `user_uid` is the **audience** — forwarded to the backend as
`viewer_uid`, it admits published curriculum passages plus the asking user's own
UserEntry notes and nobody else's (§ Ownership Scoping → *Body-chunk reads*).

### `SearchRequest` Semantic Fields

```python
enable_semantic_boost: bool = False     # Requires context_uids
context_uids: list[str] | None = None  # KU UIDs as context anchor
enable_learning_aware: bool = False     # Requires user_uid on request
prefer_unmastered: bool = True          # Set False for review mode
```

`has_semantic_boost()` returns True when `enable_semantic_boost=True` and `context_uids` is non-empty.
`has_learning_aware()` returns True when `enable_learning_aware=True`.

### Configuration (`VectorSearchConfig` in `unified_config.py`)

```python
from core.config.unified_config import VectorSearchConfig

config = VectorSearchConfig()

assert config.semantic_boost_weight == 0.3  # 30% semantic, 70% vector
assert config.semantic_boost_enabled is True

# Keyed by the namespaced semantic predicate (a reading in an edge's semantic_types),
# not by the coarse RelationshipName; an unlisted predicate weighs 0.5
assert config.get_relationship_weight("learn:requires_theoretical_understanding") == 1.0
assert config.get_relationship_weight("task:blocks_until_complete") == 1.0
assert config.get_relationship_weight("cross:applies_knowledge_to") == 0.8
assert config.get_relationship_weight("an:unlisted_predicate") == 0.5

assert config.learning_state_boost_mastered == -0.2  # -20%
assert config.learning_state_boost_in_progress == 0.1  # +10%
assert config.learning_state_boost_viewed == 0.0  # neutral
assert config.learning_state_boost_not_started == 0.15  # +15%
```

The full weight table is `_default_relationship_type_weights()` in the same module.

**Tuning guidance:**
- Raise `semantic_boost_weight` (0.4–0.5) if results feel too generic
- Lower (0.2) if results feel too narrow
- Disable (0.0) if semantic relationships aren't yet populated for a domain
- **Review mode:** set `prefer_unmastered=False` to invert learning state boosts

### Performance

Over a plain vector search of `limit`, semantic-enhanced search reads `2 × limit`
candidates and then runs one `get_semantic_relationships` query per candidate;
learning-aware search reads `2 × limit` candidates and one `get_learning_states_batch`
query for all of them; both re-rank in Python (`neo4j_vector_search_service.py`).

### Graceful Degradation

- `semantic_boost_enabled=False` → standard vector search
- `context_uids` empty → standard vector search
- Relationship query fails → 0.0 boost, no crash
- Learning state query fails → unmodified scores returned
- Search always returns results even if enhancement features fail

---

## Hybrid Fulltext + Vector Rung (curriculum text search, August 2026)

**What it is:** the text rung of `_execute_advanced_search`'s Strategy 3. Before it
runs the domain's `CONTAINS` search, an eligible domain gets
`Neo4jVectorSearchService.hybrid_search_with_metrics` — Lucene fulltext RRF-merged
with vector similarity. This is the first production reader of the 14
`*_fulltext_idx` indexes, which were synced every boot with no consumer until now
(rulings D1(c)/D2(i), 2026-08-16).

**Which surface it serves — read this before assuming:** `_execute_advanced_search`
is reached only from `SearchRouter.advanced_search()`, i.e. the **`/api/search/unified`
JSON endpoint**. The **`/search` HTML page runs `faceted_search`**, a different path
that still uses `CONTAINS`. So the rung is live in production, but the browser search
page is not yet one of its callers — extending it there is part of the D1(b)
follow-on.

**Why it matters — and what it does NOT buy** (corrected 2026-08-16; PR #1074 shipped an
overstated claim here). The rung buys **relevance ranking and vector recall**. It does
*not* buy case-insensitivity: Strategy 3's fallback is the service-layer
`SearchOperationsMixin.search` → `text_search` → `build_text_search_query`, whose
predicate is `toLower(n.{field}) CONTAINS toLower($query)` — already case-insensitive, as
is `faceted_search_raw`'s. Every text-search surface is therefore case-insensitive already.
The backend has no `search` method of its own (`EntitySearchOperations` declares `find_by`,
`count` and the search primitives; `search` is a service-layer name). Case-SENSITIVE `CONTAINS` remains in the
persistence layer as the `find_by(field__contains=...)` filter operator
(`query/cypher/crud_queries.py`) — a field filter on no search surface, and not what the
fulltext rung would replace.

Limits of the fulltext half:

- **It does not stem.** `_create_fulltext_index` emits no `OPTIONS`, so all 14 indexes
  (`FULLTEXT_INDEX_DEFINITIONS`) run Neo4j's default `standard-no-stop-words` analyzer:
  `run` does not match "Running". An `english` analyzer does stem, but
  `CREATE ... IF NOT EXISTS` matches on schema as well as name and silently skips an
  existing index, so switching analyzers needs an explicit DROP + recreate + reindex.
- **It matches whole tokens, so it loses substring hits.** `photosyn` and `synthesis` each
  return nothing against a "Photosynthesis explained" title that `CONTAINS` matches. This is
  why the fallback below fires on a *thin* result and not only an empty one — the early
  return on any hybrid hit, which dropped exactly these matches, was closed by
  `_backfill_with_contains` (#1077). Any NEW fulltext path must copy that shape rather than
  re-derive an empty-only fallback.

**Eligibility — all four, belt and braces:**

| Condition | Why |
|-----------|-----|
| `entity_type` in `{ku, path_step, learning_path}` | The explicit curriculum allowlist |
| `search_visibility is PUBLIC` (live read) | The rung calls `hybrid_search` with no reader: over an OWNER_ONLY domain that call is refused (§ Ownership Scoping → *Entity index reads*), so the rung would rank nothing there |
| `self._vector_search is not None` | FULL tier only — the vector half needs embeddings (D3) |
| non-empty `query_text` | Nothing to rank |

Both visibility halves are deliberate redundancy: the allowlist alone would not notice
a domain's `SearchVisibility` changing, and the live read alone would admit any PUBLIC
domain the arc never reviewed. **Exercise is not in the allowlist** — admitting it is
left to the D1(b) follow-on in `docs/roadmap/deferred-work.md`.

**Publication gating:** `VectorSearchBackend.query_fulltext_index` composes the same
audience as its vector twin (`_audience_clause`; for a shared label the publication
predicate) — hybrid search reads both doors, and an ungated fulltext half would
resurface drafts the vector half withholds. Registered in
`scripts/publication_gate_registry.py` and measured in both directions by
`test_publication_gate_output_invariant.py`.

**Score normalization:** an RRF score never exceeds `max_rrf_score` (below) while every
other rung emits ~0–1, and `UnifiedSearchResult.get_top_results` compares combined
scores ACROSS domains — so hybrid scores are divided onto 0–1 at the mapping point.
Without it, hybrid-ranked domains sink below `CONTAINS` domains in a mixed sweep.

The divisor is `Neo4jVectorSearchService.max_rrf_score` = **1/(k+1)** — the theoretical
ceiling, *not* the batch's own maximum. A document ranked first by both halves scores
`vector_weight/(k+1) + text_weight/(k+1)`, and the weights always sum to 1, so the
ceiling is the same for every label. Using each batch's max instead would give every
domain's best hit exactly 1.0: Ku, PathStep and LearningPath would tie at the top, the
merged order would fall to iteration order, and the difference between "ranked first by
both halves" and "ranked first by one" — twice the raw score — would be erased.

**Fallback and backfill:** ineligible, empty, or failed → `[]`, and Strategy 3 runs the
domain's `CONTAINS` search unchanged.

A *short* rung result is topped up rather than trusted alone. Only a **full page**
(`len(items) >= limit_per_domain`) short-circuits `CONTAINS`; anything less also runs it
and merges via `_backfill_with_contains`. This is not belt-and-braces — the two match
**differently**, so neither is strictly better: Lucene matches whole tokens, so a partial
word finds nothing where a substring scan finds the entity (`photosyn` → "Photosynthesis";
`run` → "Running technique"). Returning early on *any* hybrid hit therefore dropped every
substring-only match the rung happened not to rank, which is the rung making a working
search worse — the one thing it promised never to do.

Merge order is load-bearing: hybrid hits keep their rank and their lead, `CONTAINS` hits
fill the remaining budget deduped by `uid` (the hybrid copy wins — it carries the real
score and a derived `match_reason`). Backfilled items keep `relevance_score` 0.0, exactly
what a `CONTAINS` result has always scored, so recall is recovered without a substring
match outranking a relevance-ranked one in the cross-domain merge.

**Match attribution is derived, never assumed.** `hybrid_search` returns
`HybridSearchHit` (`core/ports/query_types.py`), which reports `matched_vector` /
`matched_fulltext` per result; the rung turns those into the `match_reason`
("Keyword + semantic match" / "Semantic match" / "Keyword match").
Do not collapse this back to a constant: the vector half is empty whenever a label
has no index or no backfilled embeddings yet, and a fixed "semantic" label would
claim machine understanding for a hit Lucene found on its own.

**Per-domain thresholds** come from `VectorSearchConfig.get_min_score_for_entity()`,
keyed on canonical `NeoLabel` spellings *and* `EntityType` values. Curriculum labels
sit at 0.75 (calibrated for text→entity queries) against a 0.70 generic default — a
label missing from that mapping silently searches at the default, which is how Ku and
PathStep ran at 0.70 before this arc.

**One embed per request, not per domain:** an unfiltered sweep runs the rung for all
three curriculum domains, and `EmbeddingsService.create_embedding` is uncached — so
`advanced_search` embeds the query once (`_embed_query_for_hybrid_rung`) and passes the
vector to each `hybrid_search` call. Adding a domain to the allowlist costs no extra
embedding. It returns `None` when the rung cannot fire at all, so nothing is paid for a
rung that will not run.

**Index naming:** `NeoLabel.fulltext_index_name()` is THE rule, shared by the schema
manager (creation) and the query side (lookup) so the two cannot drift. It snake-cases
multi-word labels — `PathStep` → `path_step_fulltext_idx`, which flat `label.lower()`
got wrong, silently matching no index at all.

**Lucene escaping:** `core/utils/lucene.py::escape_lucene_query` neutralizes user input at
the boundary. Syntax reaches the parser through **two** doors and both must be closed:

1. **Special characters** (`+ - && || ! ( ) { } [ ] ^ " ~ * ? : \ /`) — backslash-escaped.
   Unescaped, `C++ (advanced)` is a parse error rather than a search.
2. **Reserved boolean keywords** (bare uppercase `AND`/`OR`/`NOT`) — quoted. Left bare, a
   lone `AND` raises `ParseException` (which `_fulltext_search` turns into an empty result,
   silently degrading hybrid to vector-only), and `peace NOT war` *excludes* documents the
   user never asked to exclude. Lowercase `and` and words merely containing a keyword
   (`NOTE`, `android`) are deliberately untouched; `TO` is reserved only inside a range,
   which cannot form because `[`/`]` are already escaped.

---

## Search-Event Logging (Discovery Analytics Phase 1, July 2026)

Every EXTERNAL search through SearchRouter publishes a `search.executed` event
(`core/events/search_events.py`), persisted by `SearchEventRecorder`
(`core/services/search_event_recorder.py`) → `SearchEventBackend`
(`adapters/persistence/neo4j/search_event_backend.py`) as a `:SearchEvent`
node — the behavioral log behind content-gap analysis and the deferred
discovery-analytics phases.

- **One event per external search.** All three entry points publish —
  `faceted_search` (entry_point `faceted`), `intelligent_search`
  (`intelligent`), `advanced_search` (`advanced`). `intelligent_search`'s
  internal per-domain `faceted_search` fan-out passes `log_event=False` and
  never publishes.
- **A search that did not search everything it asked publishes nothing.** A
  search that failed — a named domain's failure, or a search over several kinds
  where every kind it searched failed — and a search over several kinds that names
  a failed kind (`failed_domains`) publish no event: their count would read an
  outage as missing content in the gap report.
- **Empty/filter-only queries are never logged** — no query text, no gap signal.
- **Fail-soft twice over:** the router's `_publish_search_event` helper never
  raises, and the event bus isolates handler errors — logging can never break
  or fail a search. `retrieve_scoped_chunks` (Askesis RAG) is not logged.
- **Tier-independent** (ADR-043 untouched): a plain graph write, active on
  CORE and FULL; the subscriber is an in-process event-bus handler, not a
  background worker.

**See:** `/docs/roadmap/DISCOVERY_ANALYTICS_ROADMAP.md` (node schema,
gap aggregation, deferred phases).

---

## A search over several kinds

A search that names one kind answers that kind or its failure (§ Request Flow). A
search over several kinds — `/search` with no Type (its seven kinds; revised exercises are
searched by Type alone), the library with
both types (`/explore/library`, `/explore/library/content`, `/api/explore/search` with no
`type`), `POST /api/search/unified`, `GET /api/search/intelligent` — answers the kinds
it could search, and names each kind whose search failed:

- **The router** (`KindTally` in `core/orchestrator/search_router.py`): a kind is
  *searched* when its search answered (rows or none) or failed. A kind refused by rule
  — the owner gate for a signed-out caller, a router holding no service — is neither
  searched nor named (`is_search_failure`). The failed kinds ride beside the rows as
  `failed_domains` (canonical `EntityType` values, sorted) on `SearchResponse` and on
  `UnifiedSearchResult`. When every kind it searched failed, the search answers the
  failure, whatever was refused beside them; when no kind was searched at all, it
  answers no rows and names nothing. The failure answered when every kind failed is
  one error: on the scored text sweep, which keeps each kind's own error inside
  `search_domains`, a DATABASE error naming every failed kind ("search failed for
  goal, habit, task"), whatever category the kinds' own errors had; on the faceted
  sweep, `intelligent_search` and `advanced_search`, the first failed kind's own error,
  in the order they searched. The semantic-boost body fold (FULL tier) folds in no
  lesson body of a kind the sweep could not search, so no card of a kind the page
  names as not searched arrives by that door.
- **`advanced_search`'s strategies**: a semantic pass or a hybrid rung that fails or
  finds nothing is not the kind's failure (the next strategy runs). The kind fails when
  its CONTAINS search, tag search, graph search or fallback text search fails; in
  Strategy 3 a CONTAINS failure with hybrid-rung rows in hand answers those rows (the
  kind is then counted as answered and not named).
- **The search page**: the failed kinds in the shared warning banner, announced
  politely (`role="status"`), above what was found (`#search-results
  #search-unsearched`: "Tasks could not be searched just now."). When the rest found
  nothing, the empty line is "Nothing found in the kinds that could be searched." in
  place of the advice to change the search. When every kind failed, the page's error
  banner.
- **The library**: the same banner at the head of the card grid
  (`#explore-grid #library-unsearched`), with **no Load more** — a page that names a
  failed kind is not the head of the whole list (the merged window moved without that
  kind's rows); a reload is the remedy. "Nothing found in the kinds that could be
  searched." in place of "No results match your search."; "Search is unavailable right
  now. Please try again." when every kind failed, the first page included ("No content
  yet" is a sound, empty catalog). Page two and beyond answer a failed or partial page
  with "More could not be loaded just now." and a Try again for the same offset, for
  one type as for both — never an empty answer, which would read as the end.
- **The JSON doors**: `failed_domains` on every 200 (an empty list when none); when every
  kind failed, the first kind's failure through `boundary_handler` — a 503 for a database
  failure, a 500 for a stored value the mapper refuses. No page calls either door.
- **The event**: none for a partial or a failed search (§ Search-Event Logging).

Held by `tests/unit/test_multi_kind_search_names_failed_kinds.py` and
`tests/integration/test_multi_kind_search_names_failed_kinds.py` (a real server
refusal for the partial case, no patch).

---

## NOUS Topic Integration

NOUS is the official grouping of Kus — the "magazine sections" of SKUEL's
curriculum (ruled 2026-07-06). Membership is authored in vault YAML as a
`nous:` list on Ku and PathStep frontmatter and stored as an array property:

| Property | Shape | Purpose |
|----------|-------|---------|
| `nous` | array of topic slugs, e.g. `["body", "self-awareness"]` | NOUS topic membership (multi-topic; empty = deliberately unassigned per the rawness principle) |

```python
from core.models.search_request import SearchRequest

# Search "breath" within the Body topic
request = SearchRequest(
    query_text="breath",
    nous="body",
)
```

The topic vocabulary is **derived from the graph, never hardcoded**: the
/search dropdown calls `KuService.list_nous_topics()` →
`list_all_categories()` (distinct `nous` values, arrays UNWOUND per element).
Each topic has an anchor Ku that self-assigns its own topic, so the derived
list is complete by construction.

Filtering is membership-aware end-to-end: `to_property_filters()` emits the
real `nous` property; `faceted_search_raw` renders scalar params with a
`CASE WHEN entity.nous IS :: LIST<ANY> THEN $v IN entity.nous ELSE ... END`
clause; `get_by_category` uses the `has` operator (exact on scalar category
fields, element membership on array fields). The cross-domain sweep routes
through per-domain `graph_aware_faceted_search` whenever property facets are
present, so "topic only, Type = All" filters correctly.

---

## Search Services Architecture

All search services extend `BaseService[Backend, Model]` with `DomainConfig`. Activity domains use `create_activity_domain_config()`; curriculum domains use `create_curriculum_domain_config()`; Exercise, RevisedExercise and UserEntry build `DomainConfig` directly. How a service declares and reads its config: [CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md](../patterns/CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md).

```python
from core.models.pathways.path_step import PathStep
from core.services.base_service import BaseService
from core.services.domain_config import create_curriculum_domain_config


class PsSearchService(BaseService["PsOperations", PathStep]):
    _config = create_curriculum_domain_config(
        model_class=PathStep,
        search_fields=("title", "intent", "description"),
        category_field="nous",  # NOUS topic membership (array — `has` semantics)
    )
    # All methods inherited: search(), graph_aware_faceted_search(),
    # get_by_status(), get_prerequisites(), get_enables(), ...
```

**Key per-domain methods:**

```python
from core.models.search_request import SearchRequest

# PS (Path Steps)
await ps_service.search.search("python basics", limit=50)
await ps_service.search.get_standalone_steps()  # staged, PLANNED

# LP (Learning Paths)
await lp_service.search.search("machine learning", limit=50)
await lp_service.search.get_aligned_with_goal("goal_0123456789abcdef")  # staged, PLANNED

# KU (Knowledge Units)
await ku_service.search.search("meditation", limit=50)
request = SearchRequest(query_text="meditation")
await ku_service.search.graph_aware_faceted_search(request, user_uid)
```

---

## Route Wiring

Search routes wire through `DomainRouteConfig` with the router as the primary
service:

```python
from adapters.inbound import search_routes
from adapters.inbound.route_factories import DomainRouteConfig
from adapters.inbound.search_routes import create_search_api_routes

# adapters/inbound/search_routes.py
SEARCH_CONFIG = DomainRouteConfig(
    domain_name="search",
    primary_service_attr="search_router",
    api_factory=create_search_api_routes,  # search_router: "SearchRouter"
    api_related_services={
        "ku_service": "ku",
        "intelligence_tier": "intelligence_tier",
        "user_service": "user",
    },
)

assert SEARCH_CONFIG == search_routes.SEARCH_CONFIG
```

The router itself is an application orchestrator
(`core/orchestrator/search_router.py`) built in compose with explicit typed
dependencies — one keyword parameter per routed domain plus
user/vector-search/event-bus, each read from the same-named `Services` field.

**Search HTTP endpoints (all in `search_routes.py`):**

| Route | Method | SearchRouter call |
|-------|--------|-------------------|
| `/search/results` | GET | `faceted_search(SearchRequest, user_uid)` |
| `/api/search/unified` | POST | `advanced_search(SearchRequest)` |
| `/api/search/intelligent` | GET | `intelligent_search(q, user_uid, limit)` — NL query with semantic filter extraction |

`/api/search/unified` reads `entity_types` as a comma-separated list: each word is any
spelling `EntityType.from_string` or `NonEntityDomain.from_string` reads (`ps`, `knowledge`,
`lp` included), and the router receives its canonical value. A word that names no type
(`tasks`, plural) is a 400 that names it, and no search runs; a blank list is the
cross-domain sweep (every searchable domain but UserEntry).

---

## SearchRequest Model

**For complete field documentation, see:** [SEARCH_MODELS.md](../reference/models/SEARCH_MODELS.md)

Key design: **query text is OPTIONAL** — filter-only search is valid, end to end. A facet alone (NOUS topic, entity-type scope, priority, relationship flag, ...) runs a real search; `/search/results` shows the blank-state prompt only when there is neither a query nor any filter (`has_any_criteria()` is False). The underlying Cypher wraps its text match in `if query_text`, so it is well-formed without a query and orders by the DomainConfig default; no embeddings/chunk path is involved (semantic boost stays independently gated and no-ops without query text).

| Field Group | Fields |
|-------------|--------|
| Core facets | `domain`, `sel_category`, `learning_level`, `content_type`, `educational_level` |
| NOUS facet | `nous` (topic slug — array-membership match), `source` |
| Status/priority | `status`, `priority` |
| Relationship filters | `ready_to_learn`, `builds_on_mastered`, `in_active_path`, `supports_goals`, `builds_on_habits`, `applied_in_tasks`, `aligned_with_principles`, `next_logical_step` |
| Pedagogical filters | `not_yet_viewed`, `viewed_not_mastered`, `ready_to_review` |
| Semantic fields | `enable_semantic_boost`, `context_uids`, `enable_learning_aware`, `prefer_unmastered` |
| Pagination | `limit`, `offset` |

**Key methods:**
- `from_form_params()` — classmethod that builds a `SearchRequest` from raw HTML form strings (handles empty→None, checkbox→bool, entity type parsing, extended_facets assembly)
- `to_property_filters()` — property → WHERE clauses
- `to_relationship_filters()` — captures the active relationship-filter flags as a frozen `RelationshipFilters` intent. The flag→Cypher mapping is authored **below the boundary** (ADR-044) in `adapters/persistence/neo4j/query/cypher/relationship_filter_fragments.py::build_relationship_filter_fragments` — `core/` holds no Cypher (SKUEL021)
- `has_any_criteria()` — blank-state gate: True when the request carries query text OR any result-defining filter (property facets, relationship/pedagogical flags, domain/entity-type scope, tags, graph traversal); False for a truly blank request or a bare enhancement toggle. The route shows the prompt iff this is False.
- `has_relationship_filters()` — mode routing (Simple vs Graph-Aware)
- `has_semantic_boost()` — semantic vector search routing
- `has_learning_aware()` — learning-aware vector search routing

---

## Domain-Specific Graph Search

A search result's neighbours (`SearchHit.graph_context`, a `GraphNeighbour` per neighbour) are
read by `graph_aware_faceted_search` from its domain's `DomainConfig.graph_enrichment_patterns`:
for each pattern, the title of every one-hop neighbour, under the pattern's context name. Two
configs set patterns; every other domain's results carry none:

| Domain | Graph Context Fields |
|--------|---------------------|
| Exercise | required_knowledge, submissions (incoming) |
| RevisedExercise | responds_to_feedback, revises_exercise, submissions (incoming, `FULFILLS_EXERCISE` or `FULFILLS_REVISED_EXERCISE`) |

The neighbours carry no ownership or publication wall: an Exercise result lists every
submission's title, whoever wrote it. `generate_graph_enrichment(label)` derives a domain's
patterns from the relationship registry; no config uses it, and the wall is the first step of
wiring any. Measured blockers and the paths that reach these two:
[Activity Links Arc — Registered Residuals](../roadmap/activity-links-registered-residuals.md) § Search enrichment.

---

## Personalization — What Actually Runs

Search personalization is **query-time, not ranking-time** on the `/search`
path: the per-user awareness lives inside the Cypher itself (the owner predicate
and the relationship-filter fragments referencing `$user_uid`; the neighbour
enrichment, set only by the Exercise and RevisedExercise configs, reads no user).
`faceted_search()` builds no `UserContext` and runs no ranking pass — that keeps
the search box fast.

Context-based scoring is staged. `intelligent_search()` and `advanced_search()`
call `SearchRouter._score_results()`, which applies the unified per-domain
scorers (next section), only when handed a `user_context`. Neither route passes
one (`GET /api/search/intelligent`, `POST /api/search/unified`), so
`SearchResultItem.priority_score` is 0.0 on every result a user sees — see
[priority-scoring-consumer.md](../roadmap/priority-scoring-consumer.md).

Two response fields are populated by `faceted_search()` itself, both
zero-extra-query by design (July 2026):

- **`facet_counts`** — `build_facet_counts()` (`core/models/search_request.py`)
  counts `entity_type` (each result's `kind`) and `nous` values across the
  RETURNED window. Window-scoped like `total` (#555), not a corpus count.
  The UI renders the entity-type breakdown as clickable chips in the results
  header (`_render_domain_breakdown`) when results span multiple types.
- **`capacity_warnings`** — `SearchRouter._peek_capacity_warnings()` reads
  the WARM `UserContext` cache only (`UserService.peek_cached_context` —
  cache-hit-only, never builds), then `UserContext.get_capacity_warnings()`
  produces at most `workload` (score ≥ 0.8) and `overdue_tasks` entries. The
  `workload` entry names the count the score was made from (`items_left_today`:
  the tasks due today or overdue, today's events not completed, the daily habits
  pending today): "You're near your daily capacity (4 items left today) …".
  A cold cache simply yields no warnings; pages that build the rich context
  (today, daily plan) warm it, and domain events invalidate it. The UI shows
  a slim advisory strip above the results (`_render_capacity_banner`).

---

## Priority Scoring — Unified Across 6 Activity Domains

**Staged — no production caller.** Nothing calls `get_prioritized`, and no route hands
`_score_results()` a context; the machinery is registered in `PLANNED_METHODS` and waits on a
surface — [priority-scoring-consumer.md](../roadmap/priority-scoring-consumer.md).

All 6 Activity Domain search services implement `get_prioritized(user_context)` by delegating to a single `score_<domain>(entity, context) -> PriorityScore` function in `core/models/search/scoring.py`. Each scorer composes the same shared component helpers (deadline proximity, priority level, goal alignment, streak protection, knowledge alignment, progress momentum, etc.) with domain-specific weights that sum to 1.0.

The same scorers back `SearchRouter._score_results()` — cross-domain search and per-domain prioritization go through one code path.

### Canonical Service Shape

Modelled on `GoalsSearchService.get_prioritized` (`core/services/goals/goals_search_service.py`):

```python
from core.models.enums import EntityStatus
from core.models.goal.goal import Goal
from core.models.search.scoring import score_goal
from core.services.base_service import BaseService
from core.services.user import UserContext
from core.services.whole_set_read import find_all_by
from core.utils.decorators import with_error_handling
from core.utils.result_simplified import Result
from core.utils.sort_functions import get_result_score


class GoalsSearchService(BaseService["GoalsOperations", Goal]):
    @with_error_handling("get_prioritized", error_type="database")
    async def get_prioritized(
        self, user_context: UserContext, limit: int = 10
    ) -> Result[list[Goal]]:
        # A ranking cut to `limit` must see the whole candidate set, not a 100-row page;
        # the read keeps only the domain's live entities (a Goal: ACTIVE)
        result = await find_all_by(
            self.backend,
            self.logger,
            "Goal prioritization",
            user_uid=user_context.user_uid,
            status=EntityStatus.ACTIVE.value,
        )
        if result.is_error:
            return Result.fail(result)

        goals = result.value
        scored = [(goal, score_goal(goal, user_context).total) for goal in goals]
        scored.sort(key=get_result_score, reverse=True)
        return Result.ok([goal for goal, _ in scored[:limit]])
```

### Component Weights by Domain

Each `score_<domain>` combines `ComponentScore`s with weights summing to 1.0. `PriorityScore.total` is the weighted sum; `PriorityScore.explain()` and `.components` expose the breakdown for debugging.

Each scorer states its components and weights inline in `core/models/search/scoring.py` — a `ComponentScore(component=ScoringComponent..., weight=...)` per component, under a `# <component> (weight: N)` comment. Read and tune them there.

### Shared Component Helpers

Called by the `score_<domain>` functions the table names (the calls in each scorer's body, `core/models/search/scoring.py`). Each returns a `ComponentScore` with normalized `[0.0, 1.0]` value + rationale string:

| Helper | Inputs | Used by |
|--------|--------|---------|
| `score_deadline_proximity(target_date)` | Target date, today, urgent/soon day thresholds | Task, Goal, Choice |
| `score_priority_level(priority)` | `Priority` member, or None | Task, Goal, Choice |
| `score_goal_alignment(goal_uid, context.active_goal_uids)` | Foreign key + active set | Task, Event |
| `score_streak_protection(habit_uid, context.habit_streaks, context.active_habit_uids)` | Habit UID + streak map | Habit |
| `score_progress_momentum(progress)` | Progress percentage | Goal |

### Config-Driven Temporal Queries (get_upcoming / get_overdue / get_active)

`TimeQueryMixin` provides `get_upcoming()`, `get_overdue()`, and `get_active()` using `DomainConfig` fields:

| Config Field | Default | Purpose |
|-------------|---------|---------|
| `date_field` | `"created_at"` | Column driving `get_upcoming` / `get_overdue` (e.g., `target_date` for Goals, `decision_deadline` for Choices) |
| `temporal_exclude_statuses` | `("completed", "failed", "cancelled", "archived")` | The 4 `EntityStatus.is_terminal()` values — excludes finished entities |
| `temporal_secondary_sort` | `None` | Optional secondary ORDER BY (e.g., Events use `"start_time"`) |

`completed_statuses` (default `()`) is not read by these three: it is what `get_user_items_in_range()` leaves out unless `include_completed` is set.

**Domains using base TimeQueryMixin (no override):** Tasks, Goals, Events, Choices
**Domains with custom override:** Habits (frequency-based windows), Principles (upcoming and overdue read the 90-day review threshold; `get_active` is the base read, ordered by strength)

The base implementation delegates to `upcoming()`, `overdue()`, `active()` on `UniversalNeo4jBackend._TemporalMixin`, which generate Cypher filtered by `temporal_exclude_statuses` and sorted by the domain's `date_field` (+ `temporal_secondary_sort` when set), and answer the domain's models.

### Frequency Window Scoring (Habits)

Habits use **backwards-looking** logic — instead of "how close is the deadline?", they ask "how long since last completion relative to recurrence frequency?"

#### Shared Helper

`get_frequency_window_days()` from `core/utils/timestamp_helpers.py`, backed by `FREQUENCY_WINDOWS_DAYS`:

```python
from core.utils.timestamp_helpers import get_frequency_window_days, FREQUENCY_WINDOWS_DAYS

FREQUENCY_WINDOWS_DAYS: dict[str, int] = {
    "daily": 1,
    "weekly": 7,
    "monthly": 30,
}

get_frequency_window_days("weekly")  # 7
get_frequency_window_days(None)      # 1 (default)
```

**Due:** `days_since_last_completion >= window_days`
**Overdue:** `days_since_last_completion > window_days`
**Never completed:** always due

Used by `_is_habit_due_in_window()`, `_is_habit_overdue()`, and `get_user_due_today()` (plus the `get_upcoming()`/`get_overdue()` overrides in `HabitsSearchService`).

**See:** `/docs/domains/habits.md` → "Frequency Window Logic" for full details.

### Key Files

| File | Purpose |
|------|---------|
| `core/models/search/scoring.py` | Unified `score_<domain>` functions + shared `ComponentScore` helpers (`score_deadline_proximity`, `score_priority_level`, `score_goal_alignment`, `score_streak_protection`, `score_progress_momentum`) and the `PriorityScore` dataclass |
| `core/orchestrator/search_router.py` | `SearchRouter._score_results()` consumes the same scorers for cross-domain ranking — only when a caller hands it a `user_context`, which no route does (staged) |
| `core/utils/timestamp_helpers.py` | `get_frequency_window_days()`, `FREQUENCY_WINDOWS_DAYS`, `week_bounds()`, `month_grid_bounds()`, `prev_month()`, `next_month()`, `prev_week()`, `next_week()` |
| `core/services/domain_config.py` | `date_field`, `temporal_exclude_statuses`, `temporal_secondary_sort`, `completed_statuses` config fields |
| `core/services/mixins/time_query_mixin.py` | `get_upcoming()`, `get_overdue()`, `get_active()` base implementations |
| `adapters/persistence/neo4j/universal_backend.py` | `upcoming()`, `overdue()`, `active()` on the shared `_TemporalMixin` |
| `core/services/habits/habits_search_service.py` | Habit-specific frequency-window logic using `get_frequency_window_days()` |

---

## UI Integration

⚠️ **There IS a translation layer, and it is `SearchRequest.from_form_params()`** — do not
read a control's `name` as a `SearchRequest` field. Each control's `name` matches a
**keyword of `from_form_params`**, which is what lets `ALL_FILTER_NAMES`
(`ui/search/components.py`) drive `hx-include` and lets `/search/results` forward the form
verbatim. That classmethod owns every coercion — empty-string→`None`, checkbox
string→`bool`, string→enum, and the **renames**. Add a filter by extending it, never by
adding a `SearchRequest` field named after the control.

The renames are the trap: `query` → `query_text`, `entity_type` (one string) →
`entity_types` (a parsed **one-element** list), `tags` (a CSV string) → `tags_contain` (a
list), and `frequency`/`event_type`/`urgency`/`strength` → entries in the
`extended_facets` dict rather than fields of their own.

⚠️ **The scope control carries ONE value, and that bounds what a facet can express.**
`from_form_params` sets `parsed_entity_types = [et]`, so a single dropdown row can never
mean "these three entity types". Any future grouped facet — one control standing for
several enum values — needs a different contract here, not a wider option list.

| Layer | Controls | Form param → what it becomes | Section that describes it |
|---|---|---|---|
| Primary | Type · Nous · Sub-topic · Sort | `entity_type`→`entity_types` · `nous` · `nous_subtopic` · `sort_order`→`SearchSortOrder` | § UI Mapping under *Simple Search* — the two scope facets and why they are mutually exclusive |
| Advanced — Learning Progress | Not Yet Viewed · In Progress · Ready to Review | `not_yet_viewed` · `viewed_not_mastered` · `ready_to_review`, checkbox strings → bools | § Learning Progress Filters |
| Advanced — Graph Relationships | 8 checkboxes | `ready_to_learn`, `builds_on_mastered`, … → bools | § UI Mapping under *Graph-Aware Search* |
| Advanced — Semantic Search | Semantic boost | `enable_semantic_boost` → bool | § Body-Chunk Semantic Layer; the page offers no learning-aware control (§ Semantic Search → *Entry point*) |
| Advanced — Tags | Tag facet | `tags` (CSV) → `tags_contain` (list) | § Ownership Scoping → *Facet vocabularies* (its vocabulary spans every domain the page returns, per-user scoped) |
| Advanced — Context (Tier 2) | status · priority, and per-type frequency · event type · urgency · strength; in knowledge mode SEL category · learning level · content type · educational level | `status`/`priority` and the four knowledge ones → same-named enum fields; the four domain-specific ones → `extended_facets` | § UI Mapping under *Simple Search* |

⚠️ **`ui/search/components.py` and `from_form_params` are the authority, not this table.**
The three sites encoding the type vocabulary (`_ENTITY_TYPE_OPTIONS`, `entityTypeFilters`
in `static/js/skuel.js`, and the sweep allowlist) derive from each other in
`tests/unit/test_search_page_scope.py`; a fourth hand-maintained list here is a copy that
goes stale, which is exactly what happened to the sidebar map this replaced — it named a
"Domain" and a "Source" dropdown the panel does not carry, and missed the sub-topic, tag
and educational-level controls it does.

---

## Best Practices

### When to Use Each Mode

| Scenario | Mode | Why |
|----------|------|-----|
| Quick text search | Simple | Fast, property-indexed |
| Filter by category or Nous section | Simple | Direct property match |
| Find prerequisites | Graph-Aware | Relationship traversal |
| Goal-aligned content | Graph-Aware | Cross-domain relationships |
| Find unread content | Graph-Aware | `NOT EXISTS` on VIEWED |
| Continue learning | Graph-Aware | `EXISTS` on IN_PROGRESS |
| Context-aware recommendations | Semantic | Relationship boosting |
| "What should I learn next?" | Learning-Aware | Progress-based ranking |
| Background batch operations | Standard vector | No extra graph overhead |

### Performance Considerations

- **Simple Search**: Use for high-volume, property-based queries
- **Graph-Aware**: Use when relationship context adds value — still one
  `faceted_search_raw` statement, the enrichment patterns inside it
- **Semantic search**: one `get_semantic_relationships` query per candidate (§ Semantic
  Search → Performance)
- **Learning-aware**: one `get_learning_states_batch` query for all candidates
- **MEGA-QUERY**: `get_rich_unified_context` builds it on a miss of the per-process
  `UserContextCache`, which serves the built context until its `cache_ttl_seconds` passes
  or an event about the user's state invalidates it; a direct
  `UserContextBuilder.build_rich` call runs it uncached

### Extending Search

1. **New property filter**: Add field to `SearchRequest`, update `to_property_filters()`
2. **New relationship filter**: Add a bool field + a `RelationshipFilters` field, update `has_relationship_filters()` and `to_relationship_filters()`, then add the Cypher fragment in `relationship_filter_fragments.py` (below the boundary)
3. **New searchable domain**: Add to `_SEARCHABLE_DOMAINS` and `_SERVICE_REGISTRY`, add a same-named constructor parameter on `SearchRouter` (wired in `compose.py` from the same-named `Services` field — the registry test enforces the chain), set `search_fields` on the domain's `DomainConfig`. For graph-aware search, also add a `_GRAPH_AWARE_DOMAINS` entry
4. **New semantic relationship type**: Add to `relationship_type_weights` in `VectorSearchConfig`

---

## Key Files

| Component | File | Purpose |
|-----------|------|---------|
| **SearchRouter** | `/core/orchestrator/search_router.py` | THE search orchestrator |
| **Routes** | `/adapters/inbound/search_routes.py` | HTTP handling with explicit DI |
| **Request Model** | `/core/models/search_request.py` | `SearchRequest`, `SearchResponse` |
| **Domain Search Services** | `/core/services/{domain}/{domain}_search_service.py` | Domain search logic |
| **Vector Search** | `/core/services/neo4j_vector_search_service.py` | `semantic_enhanced_search()`, `learning_aware_search()` (FULL tier only) |
| **Vector Config** | `/core/config/unified_config.py` | `VectorSearchConfig` |
| **Schema Manager** | `/adapters/persistence/neo4j/neo4j_schema_manager.py` | `sync_fulltext_indexes()` (always), `sync_vector_indexes()` (FULL tier only) |
| **UI Components** | `/ui/search/components.py` | Query box, filter bar (+ mobile drawer), result cards, top-N headline (no pagination — #555 ruled DROP) |
| **Query parsing & ranking** | `SearchQueryParser` (`/core/models/search/query_parser.py`) + `score_*` (`/core/models/search/scoring.py`) | Analog typed-filter (priority/status/domain) parse; `score_*` unified ranking applied by `SearchRouter._score_results` only when a caller supplies `user_context` (CORE tier) |
| **MEGA-QUERY** | `/adapters/persistence/neo4j/user_context_queries.py` | User state query |
| **Ku Learning State** | `KuBackend` in `/adapters/persistence/neo4j/backends/curriculum_backends.py` | IN_PROGRESS, MASTERED (Ku-native two-tier: Studying + Understood) |
| **PathStep Learning State** | `/core/services/ps/ps_mastery_service.py` | VIEWED/IN_PROGRESS/MASTERED/BOOKMARKED/MARKED_AS_READ |
| **Relationship Names** | `/core/models/relationship_names.py` | VIEWED, IN_PROGRESS, MASTERED |

---

## See Also

- [SEARCH_SERVICE_METHODS.md](../reference/SEARCH_SERVICE_METHODS.md) — Method catalog for search services
- [SEARCH_MODELS.md](../reference/models/SEARCH_MODELS.md) — Complete `SearchRequest`/`SearchResponse` documentation
- [search_service_pattern.md](../patterns/search_service_pattern.md) — How to implement domain search services
- [UNIFIED_USER_ARCHITECTURE.md](UNIFIED_USER_ARCHITECTURE.md) — UserContext and MEGA-QUERY
- [query_architecture.md](../patterns/query_architecture.md) — Query builders and patterns
