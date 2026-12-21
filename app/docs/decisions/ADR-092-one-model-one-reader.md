---
title: "ADR-092: One Model, One Reader (the DTO Tier Retires)"
updated: 2026-12-21
status: accepted
category: decisions
tags: [adr, decisions, architecture, type-system, dto, mapper, frozen-models, one-path-forward]
related: [ADR-035, ADR-044, ADR-053, ADR-065, ADR-066]
related_skills: [python, pydantic]
---

# ADR-092: One Model, One Reader (the DTO Tier Retires)

**Status:** Accepted — ruled by Mike 2026-12-15. **Implemented** (2026-12-20): the DTO tier is
retired. The work ran as ten stages (stage 6 in two pull requests); the Status column of the
[DTO Tier Retirement ledger](../roadmap/done/dto-tier-retirement.md#the-stages) names the pull request
of each. `InvoiceDTO` is the one DTO left ([D7](#d7-one-exception-invoicedto)).
**Date:** 2026-12-15
**Deciders:** MCF
**Decision Type:** ☑ Pattern/Practice
**Related ADRs:**
- Supersedes: [ADR-035](ADR-035-tier-selection-guidelines.md) (three-tier and two-tier pattern
  selection), whole. ADR-035 never weighed the design this record takes
  ([§ What ADR-035 weighed](#what-adr-035-weighed)).
- Related to: [ADR-044](ADR-044-neo4j-committed-architectural-choice.md) (the backend is the
  boundary, so the reading of a node happens below it);
  [ADR-066](ADR-066-typed-update-intents.md) (the typed `*UpdateIntent` write path, unchanged);
  [ADR-065](ADR-065-functional-inference-contract.md) (already superseded; its rule "never mutate a
  DTO" has no subject once no DTO exists);
  [ADR-053](ADR-053-groups-first-class-and-unified-sharing.md) (Group is first class without being
  an Entity, which [D6](#d6-a-stored-thing-outside-entity-follows-the-same-rule) keeps).

## Related Skills

For implementation guidance, see:
- [@python](../../.claude/skills/python/SKILL.md)
- [@pydantic](../../.claude/skills/pydantic/SKILL.md)

Both describe the Pydantic edge and the frozen core this record decides.

---

## Context

**What is the issue we're facing?**

An entity in SKUEL is declared twice. `Task` is a frozen dataclass. `TaskDTO` is a mutable twin
with the same fields. There are 25 such pairs, one per `EntityType`, plus three DTO base classes:
32 `*_dto.py` files and 4,222 lines in all.

A stored node is also read twice. The Neo4j mapper (`from_neo4j_node` in
`adapters/persistence/neo4j/neo4j_mapper.py`) builds the frozen model from the model's own
annotations. The DTO tier has a second reader that hand-lists the same facts (`enum_fields=[…]`,
`date_fields=[…]`, 31 such lists).

Measured on `main` at `83c5ed722` (2026-12-15):

- **Most conversions do nothing.** A service converts backend data through a DTO in 97 places. In
  69 of them the backend has already handed over what the mapper built. At 66 that is a finished
  model, and the converter's first branch returns it unchanged; at 3 it is a model or, for a uid
  that does not exist, `None`, which the converter refuses with a `TypeError`. mypy proves 53 of
  the 69; reading the source proves the other 16.
- **The rest are fed by reads that skip the mapper.** 27 call sites receive a node's property map,
  from about 30 backend reads and from the rich user context. One call site receives a DTO.
- **Writes do not use the tier.** Nothing under `adapters/persistence` calls a DTO's `to_dict`.
  Every write goes through the mapper's `to_neo4j_node` or `to_neo4j_patch`.
- **Few places build a DTO field by field.** The two generators and two event mixins write onto
  a DTO after building it: 18 attribute assignments and 14 `metadata` item writes, all in the
  code D5 moves (measured at stage 5; two were first counted).
- **The live probe agreed.** The whole integration tier was run with the converters instrumented
  (5,556 tests, 4,474 converter events). Of the 50 call sites it reaches, none behaved differently
  from its static classification.

So the two jobs ADR-035 gave the DTO tier, "database serialization" and mutability "for status
updates, field modifications", are already done by the mapper and by the frozen model.

**The second reader has cost real bugs.** Each of these was the mapper's rule missing from the DTO
path, and each fix copied the rule across:

- #1662 and #1663: three routes answered 500 because the DTO path left a driver `Time`, `Date` or
  `DateTime` unconverted.
- #1675: a stored report's `metadata` reached no reader. The DTO path left it as JSON text, so
  every `isinstance(dict)` guard on it was false.
- #1832: a leaf DTO had to be taught to refuse a type that is not its own, a rule the model
  already held.

Six test files are named for the DTO path. Two of them test nothing else; the other four also
hold a rule that outlives it, which moves before the file goes.

**The docs already describe the direct path.** `docs/patterns/three_tier_type_system.md` says of <!-- historical -->
itself that a Task create or read "moves between the Pydantic request, the frozen `Task` and the
node with no DTO", so its own diagrams "do not describe it".

**Mike's direction (2026-12-15):** "We do not need two ways of proceeding, SKUEL's values clearly
state one path forward."

### What ADR-035 weighed

ADR-035 ruled "ALL domains use DTOs for service layer operations". It weighed three alternatives:
three tiers everywhere; two tiers, meaning **Pydantic and a DTO with no domain model**; and
Pydantic only. It did not weigh Pydantic at the edge with a frozen model at the core and no DTO.
The reasons it gave for keeping the frozen tier (immutability, business logic kept off mutable
objects) argue for this design. This record supersedes ADR-035 without overturning a ruling that
was considered.

### What the sources say

- **The pattern's author.** Martin Fowler defines a Data Transfer Object as "An object that carries
  data between processes in order to reduce the number of method calls"
  ([Data Transfer Object](https://martinfowler.com/eaaCatalog/dataTransferObject.html)). On using
  one inside a single process ([LocalDTO](https://martinfowler.com/bliki/LocalDTO.html)): "DTOs are
  called Data Transfer Objects because their whole purpose is to shift data in expensive remote
  calls." "Not just do you not need them in a local context, they are actually harmful". "I don't
  think it's worth the cost of all of that data mapping." He quotes Randy Stafford's advice to
  "start with a locally invocable Service Layer whose method signatures deal in domain objects".
  SKUEL's DTOs never cross a process boundary.
- **Fowler's one exception** is "a significant mismatch" between two models. A node and a model do
  differ (enum values, temporal types, JSON text). The mapper bridges that with one function driven
  by the model's annotations. A parallel class hierarchy is not needed for it.
- **Python.** A dataclass describes itself: `fields()` "Returns a tuple of Field objects that
  define the fields for this dataclass", and `replace()` "Creates a new object of the same type as
  obj, replacing fields with values from changes"
  ([dataclasses](https://docs.python.org/3/library/dataclasses.html)). A mutable twin is not needed
  to change a frozen instance.
- **Neo4j.** The driver documents one conversion for its temporal types: "To convert between driver
  and native types, use the methods `.from_native()` and `.to_native()`"
  ([Data types](https://neo4j.com/docs/python-manual/current/data-types/)). With one reader that
  conversion is written once.
- **SKUEL's values** ([VALUES.md](../design-principles/VALUES.md)): "A layer that cannot say is
  removed." "A change that leaves SKUEL smaller and still working honours these values as much as
  one that adds."

---

## Decision

Pydantic validates at the edge. A frozen model is the one declaration of a stored thing. The
mapper is the one reader and the one writer between a model and a node. Nothing stands between
the edge and the model, or between the model and the node.

```
HTTP  →  Pydantic request  →  frozen model  →  mapper  →  node
node  →  mapper  →  frozen model  →  JSON boundary  →  HTTP
```

Each decision below is Mike's ruling of 2026-12-15.

### D1. A stored thing has one declaration: its frozen model

`Task`, `Ku`, `PathStep` and the other 22 entity models are the declarations. The 25 entity DTOs
and their three bases (`EntityDTO`, `UserOwnedDTO`, `CurriculumDTO`) are deleted, with everything
that exists only for them: `from_dto` and `to_dto` on every model, the DTO converters, `dto_class`
on `DomainConfig` and wherever else it is carried, and `DTOProtocol`.

**Why.** Two declarations of one thing drift. Every field added to a model had to be added to its
twin, and three kinds of field never were (the embedding fields on all 25, `visibility` on 12, and
the fields that are never stored).

### D2. The mapper is the one reader and the one writer

A stored node becomes a model in one place, `from_neo4j_node`. A model becomes a node, and a patch
becomes a set of properties, in `to_neo4j_node` and `to_neo4j_patch`. All three are in
`adapters/persistence/neo4j/neo4j_mapper.py`, below the boundary.

`core/` cannot import the mapper (SKUEL022; ADR-044), so the reading moves down: an adapter reads
the node and hands `core/` the model. No service imports the mapper, and no `core/ports` protocol
exists only to pass it through.

**Why.** One reader means each rule about a stored value (an enum's value, a driver temporal, JSON
text, a value the type refuses) is written once and holds for every read.

### D3. `core/` never receives a node's property map (the end state)

A **property map** is what a query returns for a whole node: a bare node, `properties(n)`, or an
`n {.*}` projection. When the arc closes, no backend read hands one to `core/`. A read that
touches a stored thing gives `core/` one of three results:

1. **the model**, built by the mapper in the adapter;
2. **a typed row that holds the model**, where the read also carries a score or graph context;
3. **a typed row of only the fields the service uses**, where the service never needed the whole
   thing.

A read that fits none of the three and has no caller is deleted, or registered as staged if the
capability behind it is planned.

Rows that were never a node's properties (counts, summaries, link facts) are not property maps
and stay as they are.

**Why this is wider than "no DTO".** A service that reads a node's map by hand is the same hazard
as the DTO reader: it meets driver temporals and JSON text with no rule to convert them. That is
what failed in #1662, #1663 and #1675. Removing the DTO classes while leaving those reads would
leave a second reader in place under another name. The row reads are the arc's last code stage,
because they do not block the deletion and their size is not yet measured.

### D4. Pydantic at the edge; nothing between a request and the model

A create builds the frozen model from the validated request. An update goes from the request to
its `*UpdateIntent` to the patch, as ADR-066 set out. The Pydantic request models and the typed
intents stay.

### D5. Code that builds a stored thing builds its model

The task and event generators build `Task` and `Event`. A changed copy is `dataclasses.replace`.
A route that answered a DTO answers the model, and `jsonable_content` is the JSON boundary for
both.

### D6. A stored thing outside `Entity` follows the same rule

`User`, `Group`, `Askesis`, `HabitCompletion`, `PrincipleReflection` and `AnalyticsSummary` each
keep their one frozen model, and their DTOs go. Before a DTO with no production caller is deleted,
the stage that removes it asks whether a caller should be built. The test: is there a capability
behind the class that nothing else carries? Each was considered on 2026-12-15; in every case the
frozen model already carries the capability, live or staged
([the per-class table](../roadmap/done/dto-tier-retirement.md#ruling-6-the-non-entity-dtos)).

**User, Group and Askesis stay outside `Entity`.** Having one frozen model read by the mapper is
the rule for every stored thing. Being an `Entity` means more: the `:Entity` label, an
`EntityType`, an owner through `:OWNS`, a status, a visibility, a content-origin tier, and a place
in search and in embedding. An Entity is something a user or the curriculum authors. A User is the
one who owns. A Group is a set of users that things are shared with. An `Askesis` record is one
user's settings for the assistant. Putting accounts under the `:Entity` label would put them under
every `:Entity` scan, and each scan would then need a rule to leave them out.

### D7. One exception: `InvoiceDTO`

`InvoiceDTO` (`core/models/finance/invoice.py`) stays. The invoice module takes no changes while
it waits to be deleted with the move of invoicing to ChargeKeep
([finance-billing-migration.md](../roadmap/finance-billing-migration.md)). It leaves with that
module, not in this arc. No other DTO survives the arc, and no new one is added.

### D8. What a read gains when it moves to the mapper

A read that moves from the DTO path to the mapper changes in four ways. Each is the intended
behaviour, and each is a change:

1. **Strictness.** The mapper raises `UnreadableStoredValueError` on a value it cannot read, and
   one bad node fails its list. In a field the DTO carries and parses, the DTO path refused each
   bad value stage 2's probe stored, and a node it refused failed its list there too; it does not
   refuse every bad value in those fields: it reads a date from a value's first ten characters,
   so a `due_date` stored as `2026-10-21 09:00:00` reads through the DTO and the mapper refuses
   it. The mapper also refuses in three places the DTO path read past: a bad value in a field the DTO does not carry
   (`embedding`, `embedding_updated_at`, and `visibility` for the 12 types of item 3, among
   others), an absent `uid` or `title`, and a bad value in five structured fields the DTO does
   not parse (`target_age_range`, `structured_learning_objectives`, `form_schema`,
   `scoring_rubric`, `form_data`). It refuses a plain field's value of another kind as well,
   which it did not check before: a `str` field reads only text, an `int` field an int that
   is not a bool (no float, `15.0` included), a `float` field an int or a float that is not a
   bool, kept as stored, and a `bool` field only a bool; a plain kind's collection items the
   same, and a `dict` item only a mapping. A leaf's `entity_type` reads only its own type: a
   stored member that names another kind (a `:Task` holding `'goal'`) is refused, naming the
   field and both kinds. The writers refuse the same values, and the vault
   door the one file that holds one. `./dev stored-value-census` on the live graph found no
   unreadable value on 2026-12-15, nor any value outside its kind on 2026-12-16, nor any
   `entity_type` naming another kind on 2026-12-20, and the
   integration graph census fails any test that writes one. The rich user context is the one read where a refused node does not fail its list. Its
   build reads every list at once, so the node is left out of its list and named in
   `UserContext.unread_rich_nodes` (kind, uid, title, the refusal), with the mapper's ERROR line.
   A node with an empty uid is left out the same way. The tasks, goals and principles planners pass over it, Askesis names a step it passed
   over, and the admin snapshot lists it.
2. **Vectors.** The result carries `embedding`, as `get` and `find_by` results already do. No
   response carries it: `jsonable_content` leaves it out. *Ended 2026-12-21 (the Entity-base
   arc's row 5): the vector left the model. It is node state, compared in the graph, and no
   read carries it, so the boundary has nothing to leave out.*
3. **`visibility`** is read from the node for the 12 types whose DTO never carried it. Through the
   DTO path they took the default.
4. **A failed read** is a `Result` from the backend, not an exception inside a service's
   conversion (`tests/unit/adapters/test_mapper_readers_answer_a_result.py` holds every
   model-building backend read to that).

One behaviour must stay the same. **`metadata`** reaches a reader parsed and frozen on both
paths: every DTO lists it among its dict fields, and the mapper decodes it by the model's
annotation. A read that moves keeps that, and its test says so.

---

## Not ruled by this ADR

- **Whether the vector belongs on the model.** Ruled the same day: it leaves the model in a
  follow-up on the `Entity` base, after this arc, when there is one reader to change and not two.
  In this arc, reads that move carry the vector.
- **Whether a request model and its intent can be derived from the model.** `due_date` is still
  declared in `Task`, `TaskCreateRequest`, `TaskUpdateRequest` and `TaskUpdateIntent`. This arc
  removes the fifth declaration, `TaskDTO`, and leaves the rest.
- **Nodes that are not entities** (insights, ingestion history, conversation turns, content
  chunks). Each already has a typed class in `core/` (`PersistedInsight`, `IngestionHistoryEntry`,
  `ConversationTurn`, `ContentChunk`), and for some a function in `core/` builds it from the
  property map today (`_insight_from_node`, `_turn_from_props`). The stage that takes the row
  reads decides whether D3 reaches them, which would move that reading into the adapter.
- **How D3 is held once it is true.** That stage also decides whether a check is added, and
  answers the four questions for it there.

---

## Alternatives Considered

### Alternative 1: Keep the three tiers (ADR-035's Pattern A)

**Why rejected:** the tier's two stated jobs are done elsewhere, 66 of its 97 conversions do
nothing (3 more only refuse the `None` a missing uid reads as), and its separate reader has caused
the three bugs above. It is a second way of
proceeding with no purpose of its own.

### Alternative 2: Delete the DTO classes and leave the reads that return property maps

The narrower rule: no DTO, with services still reading node maps by hand where a backend returns
them.

**Why rejected:** it removes the classes and keeps the hazard (D3). Mike ruled the wider rule into
this arc.

### Alternative 3: Let `core/` call the mapper

A service would convert a property map itself by importing the mapper, or through a port that
re-exports it.

**Why rejected:** it moves Neo4j's types above the boundary (SKUEL022, ADR-044). The adapter
already holds the entity class and can build the model where the node is read.

### Alternative 4: Pydantic models as the domain model

ADR-035's third alternative, rejected there because boundary validation and business logic are
separate concerns. Still rejected, for the same reason: the frozen dataclass carries the business
logic and the mapper reads it by its annotations.

### Alternative 5: Make User, Group and Askesis entities

**Why rejected:** see D6. None is authored content, and ADR-053 already made Group first class
without the `:Entity` label.

---

## Consequences

### Positive Consequences

- ✅ One declaration per stored thing and one reader. A rule about a stored value is written once.
- ✅ About 4,000 lines leave with the tier, plus the conversions, `dto_class` and the tests that
  kept the two readers in step.
- ✅ Unit-test fakes become honest. Today fakes in 12 unit test files hand a dict to 22 call sites
  where the real backend hands a model, and those tests pass only because the converter accepts
  anything.
- ✅ "Pydantic at the edges, pure Python at the core" names two things, and the code will hold two.

### Negative Consequences

- ⚠️ Eleven pull requests (stage 6 is two), several of them wide. The docs sweep alone reaches 53 files that cite the
  three-tier doc.
- ⚠️ Reads that move become stricter (D8.1). A node the DTO path read past (a bad value in a field
  the DTO does not carry or parse, a date it read from its first ten characters, a plain field's
  value of another kind, or an absent `uid` or `title`) fails the list it is in; in the rich user context it is left out of its list
  and named instead.
- ⚠️ List reads that move carry vectors (D8.2), 1,024 floats per entity, until the vector leaves
  the model. The first stage that moves a read measures size and time before and after. *It left
  on 2026-12-21; a node read still fetches the property from the server, which no model keeps.*
- ⚠️ Six orchestration routes change their response JSON from a DTO's shape to a model's. None has
  a caller in `ui/`, `static/js` or another route.

### Neutral Consequences

- ℹ️ The Pydantic request models, the `*UpdateIntent` patches (ADR-066) and the frozen models are
  unchanged.
- ℹ️ ADR-035's Pattern B (a DTO and no domain model) already describes no live domain. The invoice
  module is three-tier (`InvoicePure` beside `InvoiceDTO`), and D7 leaves it alone.

---

## Implementation

Ten stages, one pull request each except stage 6, which is two, each in a fresh context. Each
stage removes the old path from its own scope. The plan, its worklists and the progress ledger are
[DTO Tier Retirement](../roadmap/done/dto-tier-retirement.md); this table only names the stages.

| # | Stage | Decisions |
|---|-------|-----------|
| 0 | This ADR, the supersession notes and the roadmap ledger | all |
| 1 | Delete the conversions that are handed a finished model | D1 |
| 2 | The shared search, temporal and hierarchy reads return models | D2, D8 |
| 3 | The domain reads return models | D2, D8 |
| 4 | The rich user context holds models | D2, D8 |
| 5 | Builders build models; routes answer models | D5 |
| 6 | Delete the tier: production stops naming it (6a), then its code and its own tests go (6b) | D1 |
| 7 | The non-entity DTOs | D6, D7 |
| 8 | The row reads | D3 |
| 9 | The record: the three-tier doc, CLAUDE.md, the citing files and the skills | all |

The no-op deletions come first because 66 of the 69 change no behaviour and mypy proves most of
them; the other 3 answer a missing uid as not-found instead of raising. The
docs sweep comes last so that each doc is rewritten once, against the finished code.

---

## Records this ADR supersedes

Each record below carries a note at its head or beside the part superseded.

| Record | What it decided | What ADR-092 changes | Replaced by stage |
|---|---|---|---|
| [ADR-035](ADR-035-tier-selection-guidelines.md) — Three-Tier vs Two-Tier Pattern Selection | Every domain uses a DTO for service-layer operations; the frozen tier is optional | Every stored thing has one frozen model and no DTO (D1, D6); `InvoiceDTO` is the one exception (D7) | 1–7 |
| three_tier_type_system.md (deleted) | The three tiers, when to use each, and the conversions between them | Two things, not three. What still held moved to [MODEL_ARCHITECTURE.md](../architecture/MODEL_ARCHITECTURE.md), [API_VALIDATION_PATTERNS.md](../patterns/API_VALIDATION_PATTERNS.md) and [query_architecture.md](../patterns/query_architecture.md), and the doc was deleted | 9 |
| [functional-direction.md](../roadmap/functional-direction.md) § What is explicitly NOT in scope | "DTOs stay mutable … the question is closed pending a new ADR with concrete motivation" | This is that ADR. The mutable tier goes; the frozen core that roadmap describes is unchanged | 6 |
| `CLAUDE.md` § Type System | "Three tiers: Pydantic → DTOs → frozen dataclasses" | Rewritten in stage 9 to the rule this record decides | 9 |

---

## Changelog

| Date | Author | Change | Version |
|------|--------|--------|---------|
| 2026-12-15 | Mike + Claude Code | Accepted: D1–D8 from Mike's rulings of the day; supersession notes added to the records above, each live until its implementing stage | 1.0 |
| 2026-12-15 | Claude Code | D8 corrected: parsed, frozen `metadata` is behaviour a moved read keeps, not a change (the DTO path already decodes it) | 1.1 |
| 2026-12-15 | Claude Code | Context, Alternative 1 and Implementation corrected: 66 of the 69 no-op conversions do nothing; 3 were handed `None` for a missing uid and raised. Mike ruled those three answer not-found (stage 1) | 1.2 |
| 2026-12-15 | Claude Code | D8.1 and its Negative Consequence corrected (stage 2's probe, of fields): the DTO path already refused a bad value in a field it carries and parses; the mapper adds a refusal in three places, named in D8.1 | 1.3 |
| 2026-12-15 | Claude Code | D8.1 and its Negative Consequence narrowed (stage 3): the DTO path refused stage 2's probe values in the fields it parses, not every bad value there; it reads a date from a value's first ten characters, which the mapper refuses | 1.4 |
| 2026-12-15 | Claude Code | D8.1, its Negative Consequence and stage 4's row (stage 4): in the rich user context a refused node is left out of its list and named in `unread_rich_nodes`, not a failed list; the stage applies D8 | 1.5 |
| 2026-12-16 | Claude Code | D8.1 and its Negative Consequence (#1841, between stages 4 and 5): the mapper refuses a plain field's value of another kind, and a plain kind's collection item of another kind; an `int` in a `float` field reads as stored | 1.6 |
| 2026-12-16 | Claude Code | Context corrected (stage 5): the DTOs built field by field were written onto 32 times, in the two generators and two event mixins, not twice; stage 5 builds each model once (D5) | 1.7 |
| 2026-12-16 | Claude Code | Stage 6 split in two (6a, 6b), so eleven pull requests; Context and Positive Consequences corrected: two of the six tier test files test nothing else, and the other four hold a rule that outlives the tier | 1.8 |
| 2026-12-20 | Claude Code | Implemented (stage 9, the record): the Status line says so; the Related Skills line and the supersession table describe the finished arc and name where three_tier_type_system.md's rules moved | 1.9 |
| 2026-12-20 | Claude Code | D8.1 (#1878, the Entity-base groundwork's row 4): a leaf's stored `entity_type` naming another kind is the mapper's refusal, naming the field, where the model's construction raised a bare `ValueError`; the rich context's own check for it is gone | 1.10 |
| 2026-12-21 | Claude Code | D8.2 and its Negative Consequence ended (the Entity-base arc's row 5): `Entity` declares no embedding field; the vector is node state, ranked in the graph (`rank_owned_by_similarity`), and the JSON boundary's strip is deleted | 1.11 |
