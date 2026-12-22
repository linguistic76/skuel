---
title: "The Entity Base Without the Ku's Shape — Ledger"
updated: 2026-12-22
status: "done 2026-12-22 — eleven rows and row 3b, #1883–#1895; the stored-key script is Mike's to run"
registered: 2026-12-21
---

# The Entity Base Without the Ku's Shape — Ledger

**Status:** DONE, 2026-12-22. Mike asked for the plan and its building on 2026-12-21; one pull
request per row ([Working Through an Arc](../../development/ARC_WORKFLOW.md)), #1883 to #1895. [§ What the arc leaves](#what-the-arc-leaves) says what is his to run and what
the rows left open.
**Measured on:** `main` at `02fac7fdd`, 2026-12-21, and the live graph the same day (read-only).
Every figure below is dated and is a hypothesis: re-measure it before relying on it.

## Why this arc exists

On 2026-02-10 SKUEL decided "Everything is a Ku": one `Ku` model, one status list, one node label
([ADR-041](../../decisions/ADR-041-unified-ku-model.md)). Within two weeks that was taken apart. The
Ku base became `Entity`, each type got its own model, and on 2026-03-06 ADR-041's Phase 9 said it
in words: Entity is the universal base and Ku is one type of Entity.
[ADR-046](../../decisions/ADR-046-activity-domains-not-ku-subtypes.md) added that an Activity reaches
knowledge through graph edges, not by being a kind of it.

`Entity` was made by slimming and renaming the old Ku base, and some of the Ku's shape stayed on
it. The over-engineering review of 2026-12-15 found it at three depths: wording that calls every
type "knowledge", defaults and fields that only some types use, and one enum name (NonKuDomain)
that reads right only if everything else is a Ku. This arc removes that residue. It is the third
item of the review, after the values page ([VALUES.md](../../design-principles/VALUES.md)) and the
DTO tier ([its ledger](dto-tier-retirement.md)), and it follows
[the groundwork](entity-base-groundwork.md) that was built so a field could leave a type
without a vault sync deleting anything.

The values direct how each row is done: a change that leaves SKUEL smaller and still working
counts as much as one that adds, and a new check or script is asked the four questions before it
is written.

## What an Entity is

An Entity is a thing a user or the curriculum authors, or a record made for a user (a report, an
interaction). It has a type, a status and a visibility, and it is stored as an `:Entity` node
with its type's label. A Ku is one of the 25 types. A User owns Entities, a Group is a set of
users, and an Askesis record is a user's settings: each has a frozen model of its own and is no
Entity.

The sentence handed over from the DTO arc also gave every Entity "an owner" and "a place in
search". Neither holds for all 25: curriculum has no owner
([ADR-091](../../decisions/ADR-091-one-door-for-curriculum.md) S1), and search covers 12 types
([SEARCH_ARCHITECTURE.md](../../architecture/SEARCH_ARCHITECTURE.md)). They are left out.

## The rulings

| When | Mike's ruling |
|---|---|
| 2026-12-15 | "Everything is a Ku" is fine as a way of thinking. The design is that a Ku is an atomic unit of knowledge. |
| 2026-12-15 | The vector leaves the model in this work: "yes". (Row 5.) |
| 2026-12-15 | User, Group and Askesis stay outside `Entity`: "Yes". |
| 2026-12-16 | A Task carrying a `domain` is correct. A domain is a category. Each of the Activity Domains carries the field, and so does a Ku. |
| 2026-12-16 | The shared status list stays a separate question. It is not in this arc. |
| 2026-12-21 | "Make a plan to implement #3 and then implement the plan." |
| 2026-12-22 | "Let's go with your recommendations for the questions": the four below as recommended, and two more put to him that day. The five predicates left on the base with no caller are deleted (row 3b). The ten substance counters and their methods move from `Curriculum` to `PathStep` (row 9). |

Standing rulings the rows rest on: staged work is kept by default and retired only on evidence;
a value its model refuses fails the read
([ADR-092](../../decisions/ADR-092-one-model-one-reader.md) D8.1); a moved read keeps `main`'s
answer unless Mike ruled otherwise; the live graph is written only on his word.

## The questions, answered 2026-12-22

Mike took each recommendation as written ("Let's go with your recommendations for the
questions"). The questions stay here as asked; the recommendation of each is its ruling.

1. **What does an Activity hold when no category was chosen?** (Row 6.) Today `Entity.domain`
   defaults to `knowledge`, so a Task nobody categorised stores `domain: "knowledge"`. The enum
   already has a word for this (`Domain.is_subject_area()` calls `knowledge` "the `Entity`
   model's default when no subject was authored"). *Recommended:* no category is stored as no
   category (`domain` may be absent and reads as `None`); a category is one of the subject areas
   (`personal`, `health`, `tech` …); the `knowledge` stored on live Activity nodes by default is
   removed once, because no person chose it.
2. **How do stored keys leave the live graph when a field leaves a type?** (Rows 6 to 9.) A
   stored key that is no longer a field is read by nothing, and the stored-value census reports
   it. *Recommended:* each row that takes a field off a type ships a one-shot script with a dry
   run, in `scripts/migrations/`, that removes that key from that type's nodes; Mike runs it, or
   says the word for it to be run, after reading the dry run. No migration record and no boot
   guard: a leftover key breaks no read.
3. **What is the enum of domains outside `Entity` called?** (Row 4; it was named NonKuDomain.) Its docstring says what it means: "domains outside
   the Entity model hierarchy". *Recommended:* `NonEntityDomain`.
4. **Is `created_at` a required stored property?** (Row 10.) The model answers "now" for a node
   that stores none, so such a node reads as created at the moment of each read. Every live
   `:Entity` node stores both stamps (measured below). *Recommended:* yes for both `created_at`
   and `updated_at`: a create stamps them as it does today, and a stored node without one is
   refused by its read and named by the census, like any other required property.

Not asked here, because it reaches further than this arc: whether the `Domain` enum should be
split into subject areas and system areas. It is filed (see [§ Left out](#left-out-on-purpose)).

## The rows

| # | Row | What it does | Waits on | Status |
|---|---|---|---|---|
| 1 | The wording, the definition, two caller-less methods | `entity.py` and `EntityType` stop calling every type "knowledge"; the sentence above is written where the base is defined and in the architecture doc; `knowledge_relevance()` and `get_knowledge_uids()` are deleted. No behaviour change. Carries this ledger. | nothing | **done** (#1883; [§ Row 1](#row-1-the-wording-the-definition-two-caller-less-methods)) |
| 2 | The base names no type | `Entity.entity_type` loses its `EntityType.KU` default. A leaf still takes its type from its class header; a base class built with no type is refused, and so is a node with no stored `entity_type` read as `Entity`, where today it reads as a Ku. A census first: which reads go through a backend whose class is `Entity`. | nothing | **done** (#1884; [§ Row 2](#row-2-the-base-names-no-type)) |
| 3 | The base's methods that speak for one type | A table first: each method on `Entity`, who calls it, which types it is true of. Then the methods that are true of one type only leave the base. | nothing | **done** (#1885; [§ Row 3](#row-3-the-bases-methods-that-speak-for-one-type)) |
| 3b | The base's predicates nothing calls | `is_failed`, `is_draft`, `is_archived`, `has_tag()` and `matches_domain()` are deleted from `Entity`. | nothing (ruled 2026-12-22) | **done** (#1888; [§ Row 3b](#row-3b-the-bases-predicates-nothing-calls)) |
| 4 | The enum of domains outside `Entity` is renamed | NonKuDomain becomes `NonEntityDomain`: one mechanical rename across code, tests, docs and skills. | nothing (ruled 2026-12-22) | **done** (#1887; [§ Row 4](#row-4-the-enum-of-domains-outside-entity-is-renamed)) |
| 5 | The vector leaves the model | `embedding`, `embedding_model` and `embedding_updated_at` stop being fields. Similarity reads the vector by name where it is computed. Neo4j's vector-index documentation is read first. | nothing (ruled 2026-12-15) | **done** (#1886; [§ Row 5](#row-5-the-vector-leaves-the-model)) |
| 6 | `domain` with no default category | No category is stored as no category and reads as `None`; a one-shot script takes the default `knowledge` off the live nodes of a person's own content. | nothing (ruled 2026-12-22) | **done** (#1889; [§ Row 6](#row-6-domain-with-no-default-category)) |
| 7 | `content`, `summary`, `word_count` | A table first: per type, who writes each, who reads it, what is stored. Then each field is declared only on the types that use it; a one-shot script with a dry run takes the key off the other types' nodes. | nothing (ruled 2026-12-22) | **done** (#1890; [§ Row 7](#row-7-content-summary-word_count)) |
| 8 | `parent_entity_uid`, `created_by` | The same, for the two provenance fields. | nothing (ruled 2026-12-22) | **done** (#1892; [§ Row 8](#row-8-parent_entity_uid-created_by)) |
| 9 | The substance counters | `Curriculum` gives Exercise and LearningPath ten counters nothing credits, and Ku holds the same ten as node state. A table first, then the ten fields and their methods move to `PathStep`. | nothing (ruled 2026-12-22) | **done** (#1893; [§ Row 9](#row-9-the-substance-counters)) |
| 10 | `created_at` and `updated_at` | Both are required stored properties: a create stamps them, and a stored node without one is refused by its read and named by the census. | nothing (ruled 2026-12-22) | **done** (#1894; [§ Row 10](#row-10-created_at-and-updated_at)) |
| 11 | The record | The architecture docs and CLAUDE.md's model hierarchy say what the code now is; this ledger moves to `done/`. | nothing | **done** (#1895; [§ Row 11](#row-11-the-record)) |

A row whose Status says "open" and whose question is unanswered is skipped for the next row that
waits on nothing. Rows 6 to 9 are review-first: the session measures, writes its table here, and
puts any change in what a page or a file's sync answers to Mike before building it.

## Measured, 2026-12-21

**The code, on `02fac7fdd`.**

- 25 leaf classes: 13 extend `UserOwnedEntity`, three extend `Curriculum` (`PathStep`,
  `LearningPath`, `Exercise`), and nine extend `Entity` directly (`Ku`, `Resource`,
  `FormTemplate` and the six templates).
- `knowledge_relevance` and `get_knowledge_uids`: defined in `core/models/entity.py`, named
  nowhere else in code or tests (`git grep` of both names).
- `Entity(…)`, `Curriculum(…)` or `UserOwnedEntity(…)` written out: no production site; 36
  lines in 6 test files. But the mapper builds a bare `Entity` for a backend whose class is
  `Entity` (`activity_entity_backend` in `services_bootstrap/_backends.py`, `SharingBackend`),
  and `model_class=Entity` is named by 13 relationship configs and `ContentEnrichmentService`.
  Probed: `from_neo4j_node(props, Entity)` answers an `Entity` holding the node's stored type,
  and `EntityType.KU` when the node stores none. Which of those backends' generic reads a door
  reaches is row 2's census.
- Methods on `Entity` with no caller outside `core/models` (attribute reads in `core`,
  `adapters`, `ui`, `services_bootstrap`, `scripts`; tests in brackets): `is_processing` 0 (0),
  `is_failed` 0 (0), `is_shareable` 0 (0), `is_draft` 0 (0), `is_archived` 0 (0), `has_tag` 0
  (0), `matches_domain` 0 (0), `is_updated` 0 (1). The stubs `substance_score()` and
  `needs_review()` are called only on a `Curriculum` or a `Principle`, each of which defines its
  own. A count of attribute names is a ceiling: another class with a method of the same name is
  counted too.
- NonKuDomain (the enum's name then): 233 mentions in production code, 53 in tests, 49 in docs, 9 in skills and
  `CLAUDE.md`; 61 files.
- `entity.embedding` was read in two places in `core/` (`base_ai_service.py`,
  `curriculum_similarity.py`); `embedding_model` and `embedding_updated_at` were read by no model
  reader, only by the embedding writer's own Cypher. All three left the model in row 5.
- `parent_entity_uid` has one writer (`TeacherReviewService`, on a `RevisedExercise`) and one
  reader (`entity_to_response`, with `is_derived`). `created_by` is read by the activity report
  page and by `entity_to_response`.
- The vault door stores a note's body as `content` where the type's ingestion config extracts
  it, and as a `:Content` subtree plus `word_count` where the config chunks it
  (`core/services/ingestion/preparer.py`, `batch.py`, `unified_ingestion_service.py`).

**The live graph, read-only, 2026-12-21** (`:Entity` nodes per `entity_type`; a count is the
number of nodes holding the property at all, the bracket what it holds). No LifePath or
FormTemplate node exists.

| Type | Nodes | `domain` | `content` | `summary` | `word_count` | `parent_entity_uid` | `created_by` | `embedding` |
|---|---|---|---|---|---|---|---|---|
| task | 75 | 75 (`knowledge`) | 0 | 75 (all empty) | 75 (all 0) | 0 | 0 | 75 |
| event | 5 | 5 (`knowledge`) | 0 | 5 (empty) | 5 (0) | 0 | 0 | 5 |
| goal | 2 | 2 (`knowledge`) | 0 | 2 (empty) | 2 (0) | 0 | 0 | 2 |
| habit | 4 | 4 (`knowledge`) | 0 | 4 (empty) | 4 (0) | 0 | 0 | 4 |
| principle | 1 | 1 (`knowledge`) | 0 | 1 (empty) | 1 (0) | 0 | 0 | 1 |
| choice | 8 | 8 (`personal`) | 0 | 8 (empty) | 8 (0) | 0 | 0 | 8 |
| user_entry | 77 | 77 (`knowledge`) | 77 (39 with text) | 77 (empty) | 77 (39 above 0) | 0 | 54 | 34 |
| activity_report | 2 | 2 (`knowledge`) | 0 | 2 (empty) | 2 (0) | 0 | 1 | 0 |
| entry_report | 2 | 0 | 0 | 0 | 0 | 0 | 2 | 0 |
| revised_exercise | 1 | 1 (`knowledge`) | 0 | 1 (empty) | 1 (0) | 1 | 1 | 1 |
| interaction | 6 | 6 (`knowledge`) | 0 | 6 (empty) | 6 (0) | 0 | 0 | 0 |
| form_submission | 1 | 1 (`knowledge`) | 0 | 1 (empty) | 1 (0) | 0 | 0 | 0 |
| ku | 121 | 0 | 0 | 0 | 121 (33 above 0) | 0 | 0 | 121 |
| path_step | 25 | 12 (`personal`, `spiritual`) | 0 | 0 | 25 (22 above 0) | 0 | 0 | 25 |
| learning_path | 2 | 2 (`personal`) | 0 | 2 (with text) | 0 | 0 | 2 | 2 |
| exercise | 14 | 14 (`personal`) | 0 | 0 | 0 | 0 | 0 | 14 |
| resource | 14 | 0 | 14 (with text) | 0 | 0 | 0 | 0 | 14 |
| the six templates | 16 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Every one of the 376 nodes stores `created_at` and `updated_at`.

What the table says: a node written by the app's create path stores every default of the base
(an empty `summary`, a `word_count` of 0, `domain: "knowledge"`), and a node written by the
content-vault sync stores only what its file authored. `content` is held by two types, a
non-empty `summary` by one, a `word_count` above 0 by three, `parent_entity_uid` by one.

## Row 1: the wording, the definition, two caller-less methods

**What it changes.** No behaviour.

- `core/models/entity.py`: the module and class docstrings describe a base for every entity type,
  not "all knowledge types", and carry the definition of an Entity; the comment on `entity_type`
  says what the default is for without calling it "Ku-flavored".
- `knowledge_relevance()` and `get_knowledge_uids()` are deleted. They implemented the
  `KnowledgeCarrier` protocol of
  [ADR-027](../../decisions/ADR-027-knowledge-carrier-protocol.md), which was deleted with no
  consumer; they answered `1.0` and the entity's own uid for a Task as for a Ku.
- `core/models/enums/entity_enums.py`: the `EntityType` docstring describes each Activity type as
  what it is; `ContentOrigin` classifies entity types, not "KuTypes".
- Two request-model docstrings that describe a Choice and a Principle as "knowledge about".
- `docs/architecture/MODEL_ARCHITECTURE.md` and ADR-027's banner, where they repeat the wording.

**Not in this row:** the `EntityType.KU` default itself (row 2), any other method (row 3), any
field.

**Built, 2026-12-21 (#1883).** The census matched the plan it came from except in three places,
each corrected here: EntityDTO, Entity.from_dto and `three_tier_type_system.md` were already
gone with the DTO tier; `entity.py`'s field breakdown summed to 20 for 19 fields (Identity is 6
and Meta 4); and the definition handed over could not be written as given (see
[§ What an Entity is](#what-an-entity-is)). A fourth was found while preparing row 2: the plan
said only tests take the `EntityType.KU` default, and a backend whose class is `Entity` takes it
too (see [§ Measured](#measured-2026-12-21)). `KnowledgeCarrier` is named in one doc, ADR-027 (17
mentions), a superseded record. The two deleted names are not added to the stale-names table:
no doc teaches them. Gates: `./dev quality` passed; the unit tier 18,626 passed and 2 xfailed;
the integration tier ran in CI only.

## Row 2: the base names no type

**The census, 2026-12-21, on `beb9dbc5d`.**

- Two backends are built with `Entity` as their class (`services_bootstrap/_backends.py`):
  `activity_entity_backend` and `SharingBackend`. No backend is built with `UserOwnedEntity` or
  `Curriculum`.
- `SharingBackend`'s own reads build the leaf a node's stored type names (`_shared_entity`). The
  sharing services call none of its inherited generic reads (`get`, `get_many`, `find_by`, `list`:
  `grep` over `core/services/sharing/`, no hit).
- `activity_entity_backend` has one consumer, `ActivityKnowledgeIntelligenceService`, which reads
  through `backend.get` and `find_all_by`. Its four public methods are staged with no caller
  (`PLANNED_METHODS` in `scripts/detect_bloat.py`). So no door reaches a read that builds a bare
  `Entity` today.
- `model_class=Entity` on 13 relationship configs and on `ContentEnrichmentService` names a class
  and builds nothing from a node (that service's backend is the UserEntry one; the mismatch is
  the review's item 5).
- The stored-value census reads every `:Entity` node as each backend's class, `Entity` among
  them, so from this row on it names a node that stores no `entity_type`.
- The live graph, read-only: 376 `:Entity` nodes, none without a stored `entity_type`.

**What changed.** `Entity.entity_type` has no default. Built with no type, `Entity`,
`UserOwnedEntity` or `Curriculum` raises `TypeError`; given one, it holds it, as before. A leaf's
default is still set from its class header. A node with no stored `entity_type`, read as a class
that names no type, is refused by the mapper's existing rule for a required field
(`UnreadableStoredValueError`, field `entity_type`, "is absent, and the field requires a value")
where it read as a Ku. The mapper itself did not change.

**The one design point.** With a bare `entity_type: EntityType` on the base, MyPy and Pyright
both ask every leaf construction for `entity_type=`: neither sees the default a class header
sets (probed on a 60-line model of the pattern before the real class). The declaration
therefore sits under `if TYPE_CHECKING:` with a default no code evaluates
(`cast("EntityType", None)`), and the bare annotation under `else:`. A type checker so accepts
`Entity(uid=…, title=…)`, which Python refuses; no production code writes one.

**Tests.** A base built with no type is refused, holds the type it is given and declares no
default; every leaf still defaults to its own type; a typeless node read as a class that names
no type is refused, absent and null. Twelve fail on `main`'s `entity.py` (the controls pass on
both). 34 constructions of a base class in five test files now name a type; 31 unit tests
failed before they did. Gates: `./dev quality` passed; the unit tier and the whole integration
tier ran on the laptop (the per-test graph census reads `:Entity` nodes as `Entity`, so a seed
with no `entity_type` would now fail its test).

**Not in this row:** whether a read as `Entity` should build the leaf its stored type names, as
`_shared_entity` does by hand. Filed.

## Row 3: the base's methods that speak for one type

**The table, 2026-12-21, on `4d248e7f4`.** Every method and property `Entity` defined beside its
fields. "Uses" is every mention of the name as an attribute or a quoted string in `core`,
`adapters`, `ui`, `services_bootstrap`, `scripts` and `tests`, each line read. "Can be true of"
is read from `EntityType.valid_statuses()`.

| Member | Can be true of | Uses | Outcome |
|---|---|---|---|
| `substance_score()` (stub, 0.0) | `Curriculum`, which defines its own | none on a non-curriculum type but one test of the stub | **deleted** |
| `needs_review()` (stub, False) | `Curriculum` and `Principle`, each defining its own | the same test | **deleted** |
| `is_processing` | a UserEntry only | none | **deleted** |
| `is_shareable()` | no type as written | none | **deleted** |
| `is_failed` | Goal, Task, UserEntry | none | kept |
| `is_draft` | 19 types | none | kept |
| `is_archived` | 22 types | none | kept |
| `has_tag()` | every type | none | kept |
| `matches_domain()` | every type | none | kept (row 6 decides with `domain`) |
| `is_updated()` | every type | one test | kept |
| `is_completed` | 16 types | 24 production lines by name, on several classes | kept |
| `is_recent()`, `is_derived`, `is_user_owned` | every type | `entity_to_response` and tests | kept |

**What left, and why.** The two stubs answered for every type so that a caller need not ask what
it held. Nothing calls either on a type that lacks its own: MyPy and Pyright over every
first-party tree pass with them gone. `is_processing` could be true of one type in 25.
`is_shareable()` stated a rule that is not the rule: it said only a completed entity may be
shared, and `UnifiedSharingService` shares an activity when active or completed, curriculum
unless archived, and a UserEntry in any status unless it is private.

**What stayed.** A predicate that can be true of many types is not the Ku's shape, with or
without a caller. § 3 of the plan called `is_failed` submission-shaped; three types can fail.
The five kept predicates with no caller are filed as one question.

**Tests.** One test asserted the stubs' answers on a Task. It now asserts that the base and a
Task define neither method, that `Curriculum` defines both and `Principle` its own
`needs_review`, and that the base holds neither `is_processing` nor `is_shareable`; both new
tests fail on `main`'s `entity.py`. Gates: `./dev quality` passed; the unit tier 18,670 passed
and 2 xfailed; the integration tier ran in CI.

## Row 3b: the base's predicates nothing calls

Row 3 kept five predicates because each can be true of many types, and filed them as one
question: nothing calls them. Mike ruled 2026-12-22 that they go.

**Deleted from `Entity`:** `is_failed`, `is_draft`, `is_archived`, `has_tag()`,
`matches_domain()`. A grep of the tree for each name found the definition, one unrelated
`Transcription.is_failed`, and the three lines of `ENUM_ARCHITECTURE.md` that taught them; that
page now says a status other than completed is compared where it is needed.

**Kept:** `is_completed`, `is_recent()`, `is_updated()`, `is_derived`, `is_user_owned`. Each has
a caller, or was not part of the ruling (`is_updated()` has a test caller only; `is_derived`
goes with `parent_entity_uid` in row 8).

## Row 4: the enum of domains outside Entity is renamed

NonKuDomain is `NonEntityDomain` (ruled 2026-12-22). The enum's four members (finance, group,
calendar, learning) are the domains that are not `:Entity` nodes; its docstring already said
"outside the Entity model hierarchy".

**What changed.** The class name in 61 files (code, tests, docs, skills, `CLAUDE.md`,
`AGENTS.md`); `neo_labels.py`'s private mapping, one local in the ingestion detector, two test
names and four docstring phrases that carried the old word. No member, value or behaviour.
`GRAPH_CONTRACT.yaml` was regenerated and did not change. Phrases that mean "an entity that is
not a Ku" (a non-Ku lateral target, a non-Ku chunk parent) are left: they say what they mean.

**Held by.** `scripts/health/stale_names.py` lists the old name as renamed, so a doc code span
that brings it back is reported. One closed record in `done/` that planned this rename keeps
the old name under an allowance. Gates: `./dev quality` passed; the unit tier 18,719 passed,
2 xfailed.

## Row 5: the vector leaves the model

**What Neo4j's documentation says** (Cypher manual, read 2026-12-21). An embedding is a
property of the node. `vector.similarity.cosine(a, b)` takes two vectors or lists and answers a
`FLOAT` that "ranges from `0` and `1`". Its k-nearest-neighbours example is the exhaustive
search: "While this is typically significantly slower than using an index, it is exact rather
than approximate and does not require an existing index. This can be useful for one-off queries
on small datasets." So the vector is compared where it is stored, and a model never needs it.

**The census, on `60f3f91f7`.**

- Two Python readers of a model's vector: `BaseAIService._rank_similar_entities` (the tail of
  the six Activity `find_similar_*` methods, door `POST /api/{domain}/ai/similar`) and
  `rank_similar_curriculum` (PathStep, LearningPath). No reader of `embedding_model` or
  `embedding_updated_at` on a model.
- The Activity methods read the owner's whole set of models through `find_all_by`, each model
  carrying 1,024 floats, and ranked them in Python.
- Machinery that existed only because the fields were on the model: the JSON boundary's strip
  of the three from every answer (`_without_embedding_fields`, added 2026-11-07), and
  `without_embedding_props` in the UserEntry upsert.
- Only six labels have a vector index (`EmbeddingGeometry.INDEX_LABELS`); Habit, Event, Choice
  and Principle have none of their own. One user's nodes of one label are a small set.

**What changed.**

- `Entity` declares 16 fields. The five properties the embedding writer stores are node state
  (`EMBEDDING_OWNED_PROPERTIES` in `core/models/node_state.py`, registered on `Entity`).
- `rank_owned_by_similarity(user_uid, source_uid, limit, *, vector=None)` on the generic backend
  (`_UserEntityMixin`), declared on `OwnedSimilarityOperations`, which
  `EntitySearchOperations` extends. One statement: the source and each candidate are matched
  through `(:User)-[:OWNS]->`, scored with `vector.similarity.cosine`, answered as uids and
  scores. It answers `None` when the source stores no vector and there is something to rank;
  the service then embeds the source's text once and asks again.
- The six Activity methods lost their pool read. The curriculum methods read the source's
  stored vector from the graph (`Neo4jVectorSearchService.stored_vector`, which
  `find_similar_to_node` now shares) and query the label's index as before.
- The JSON boundary's strip and the upsert's strip are deleted. `prepare_batch_items` keeps
  its strip: a vault file's frontmatter can name one of the five.

**What a probe of the server found** (2026.11.0, the integration container).
`vector.similarity.cosine` refuses a zero vector and two vectors of different lengths, and the
refusal fails the whole statement. One such node would have failed every ranking for its
owner, where the Python ranking scored it 0.0. The statement leaves both out, and treats a
source that stores a zero vector as storing none. A test seeds both.

**From the first review (four findings, all taken).** A `limit` below 1 reached Cypher's
`LIMIT` and failed as a database error; the shared ranking refuses it as a validation failure.
A stored embedding that is no list of numbers raised from `stored_vector`; it is a failed
`Result`. A source's text embedded to an all-zero vector failed the statement; it is an
integration failure before the backend is asked again. The statement's parameter map states
its boundary.

**From the second review (two findings, both taken).** A `limit` above `QueryLimit.MAXIMUM` is
that cap: the pool read it replaced was bounded there, and a number past the server's integer
range failed the statement. A stored embedding that is a falsy scalar read as "no vector" and
would have embedded the source's text in its place; only an absent value or an empty list
does now, and any other non-vector fails the read.

**Tests.** `tests/integration/test_owned_similarity_ranking.py` seeds two users' tasks with
known vectors and holds the graph's ranking to the one Python computes from the same vectors
(`normalized_cosine_similarity`), order and scores to 1e-6; another user's nearer node, a goal,
a node with no vector, a short vector and a zero vector are left out; `find_similar_tasks`
answers that ranking and embeds only a source with no stored vector.
`tests/unit/models/test_entity_holds_no_vector.py` holds that no class declares one of the five
and every class registers all five. Sixteen unit tests and seven integration files that built
or read a model with a vector were rewritten; one test file (the boundary's strip) is deleted.
Gates: `./dev quality` passed; the unit tier 18,702 passed, 2 xfailed; the whole integration
tier ran on the laptop and in CI.

**Decided on Mike's behalf, his to reverse.** A node whose vector cannot be scored is left out
of a ranking, where it scored 0.0 and came last. ADR-092 D8.2 ("the result carries
`embedding`") is marked ended, which his ruling of 2026-12-15 implies.

**Not in this row.** A node read (`RETURN n`) still fetches the vector from the server; the
mapper drops it. Keeping it off the wire needs a projection in every read statement. Filed.
The vector index reads still call `db.index.vector.queryNodes`; the manual now prefers the
`SEARCH` clause. Filed.

## Row 6: `domain` with no default category

Ruled 2026-12-22 (question 1): no category is stored as no category and reads as `None`; a
category is one of the subject areas; the default `knowledge` comes off the live nodes once.

**The census, on `66a170a71`** (a trace of both test tiers, then the type checker).

- A model's `domain` is read by name in 22 places. Sixteen already guarded `None`, as if the
  field were optional. Six did not, and failed the type check once the field was typed
  `Domain | None`; each is fixed.
- A category is chosen at two doors only: a Goal's and a Choice's requests. Every other type
  got `knowledge` from the base. `UserEntryCreateRequest` declared a `domain` nothing read.
- The Goal form's select offered every member of `Domain` (24, with `knowledge` selected); the
  Choice form the same, with `personal` selected.

**What changed.**

- `Entity.domain: Domain | None = None`. A node with no `domain` reads `None`; an entity with
  none stores no `domain`.
- `Category` (`core/models/request_base.py`) is a `Domain` that is a subject area. The Goal and
  Choice create and update requests are typed with it and default to none; a system domain
  (`knowledge`, `tasks`, …) is a 400. `Domain.subject_areas()` lists what a category may be.
- The Goal and Choice forms show a "Category" select: "No category", then the subject areas
  (`category_select`).
- A grouping by category files an entity with none under `NO_CATEGORY_LABEL`
  (`"uncategorized"`): the choice metrics, the choice decision patterns, the knowledge metrics
  (which said `"UNKNOWN"`).
- `UserEntryCreateRequest.domain` is deleted.
- The vault door refuses a file whose `domain:` is a system domain, on every type
  (`validate_entity_data`). No file in either local vault authors one (28 files author a
  `domain:`, all subject areas).
- An entity with no category matches no learning path on category
  (`LpPosition.assess_goal_alignment` takes `None`; the bridge lends it no domain).
- On an edit form a stored value that is no category stays selected, labelled "(not a
  category)", so a save that leaves it alone is refused with the list. A stored `knowledge`
  shows as "No category".
- `scripts/migrations/entity_base_stored_keys_2026_12.py`: a census by default, `--confirm` to
  write. Its first entry removes `domain: "knowledge"` from every entity type: the word names
  a kind and no door accepts it. Rows 7 to 9 add their entries to the same script.

**What a page or a read answers differently.**

| Where | Before | After |
|---|---|---|
| A Task, Habit, Event, Principle, UserEntry or report in JSON | `"domain": "knowledge"` | `"domain": null` |
| A Goal created with no category | `knowledge` | none |
| A Choice created with no category | `personal` | none |
| A choice written as a DSL line with no `@energy(…)` | `personal` | none |
| A Ku, PathStep, LearningPath or Resource whose file authors no `domain` | reads `knowledge` | reads none |
| `POST` of a Goal or Choice with `domain=knowledge` (or any system domain) | accepted | 400 |
| A vault file with `domain: knowledge` (or any system domain) | stored | the file is refused against `domain`, with the list (`domain: none` clears a stored one) |
| Achieving a goal with no category | a "Next Level: Knowledge Goal" recommendation | no domain-progression recommendation; the other three strategies answer |
| Saving an edit of a Goal or Choice that stores a system domain other than `knowledge` | saved | refused until a category or "No category" is chosen |
| Learning alignment of an Activity against a learning path | an uncategorised activity and a path with no authored subject matched on `knowledge` (+0.4) | no match: neither has a category |
| Knowledge metrics' bucket for a step with no subject | `knowledge` | `uncategorized` |
| A PathStep with no `domain`, read by the step page's own reader (`get_step_with_knowledge`, `list_steps_raw`) | `personal`, injected by the reader | none, as the generic read answers |
| Principle metrics' bucket for a principle with no category | `knowledge` | `uncategorized` |
| The principle AI prompts, for a principle with no category | `knowledge` | `uncategorized` |
| The goals page's Category filter, for one category beside goals with none | shown (the default `knowledge` was the second value) | shown: one category narrows a list that holds goals with none |
| `GET /api/path-steps/domains` | every member of `Domain` | the subject areas |

**Decided on Mike's behalf, his to reverse.** The Choice's default `personal` goes with the
rule (no category chosen is none), at its request and at its DSL line; the eight live choices that store `personal` are left,
because `personal` is a subject area and nothing says who chose it. The script reads every
entity type, not only "Activity nodes": `knowledge` is a category on none. The vault door's
rule covers curriculum files too. `finance` and `learning` are system domains, so neither is a
category; a goal about money has `business` or none (filed as a question).

**The live graph.** Nothing was written. The census reads what the script would change; Mike
runs `--confirm` when he chooses. Until then a live Task reads `knowledge`, as before.

**Tests.** `tests/unit/models/test_entity_category.py` (96 cases: no class names a default; a
node with none reads none and one with a category reads its member; the four requests take
none, every subject area, and refuse four system domains; the select offers exactly "No
category" and the subject areas; a DSL choice line with no energy state has none; the vault
door refuses a system domain on a Goal, a Task and a Ku; no category matches no path; a stored
system domain stays selected on the edit form). `tests/integration/migrations/test_entity_base_stored_keys.py`
(the census counts by type and writes nothing; the removal leaves every subject area and every other property; a second run finds nothing; a Task
created through the production backend stores no `domain`).

## Row 7: `content`, `summary`, `word_count`

Ruled 2026-12-22 (question 2): each field is declared only on the types that use it; a
one-shot script with a dry run takes the key off the other types' nodes.

**The table, read on `bea1794ab`** (a trace of both test tiers for named reads and non-empty
writes, the sync's dict writes and the Cypher reads by hand, the live census of 2026-12-21 for
what is stored).

| Type | `content` | `summary` | `word_count` |
|---|---|---|---|
| UserEntry | **Used.** Written at every entry door; read by the entry page, the extraction pass, the report generator, the journal chat, the renderer, the sync's rename matching; embedded; a search field. Live: 39 of 77 hold text. | Read by the renderer and the recipient card. No writer. Live: 77 of 77 empty. | Counted from `content` when the entry is built. Read by the entry's API answer. Live: 39 above 0. |
| Resource | **Used.** The body of its vault file, kept on the node; read by the resource page and embedded. Live: 14 of 14. | A last fallback on the resource page; named in the embedding map. No writer. Live: 0. | Not stored. |
| PathStep | Not stored: the sync moves the body into the content chunks. Read in four places that never found a value. Live: 0 of 25. | Read by `get_summary`; named in the embedding map. No writer. Live: 0. | **Used.** Written by the sync; read by `PsService.get_step_stats`. Live: 22 of 25 above 0. |
| Ku | Not stored (chunked, as PathStep). Read by the explore page's reading-minutes estimate, which never found one. Live: 0 of 121. | Named in the embedding map. Not stored. | Written by the sync. No reader. Live: 33 of 121 above 0. |
| LearningPath | Not stored. | Authored by its vault file. Read by `get_summary`. Live: 2 of 2 with text. | Not stored. |
| The six Activities, FormSubmission, Interaction, ActivityReport, RevisedExercise | Not stored. | Stored empty on every node. No reader. | Stored 0 on every node. No reader. |
| Exercise, EntryReport, the six templates, FormTemplate, LifePath | Not stored. | Not stored. | Not stored. |

**What changed.**

- `Entity` declares none of the three (13 fields). `content` is a field of `UserEntry` and
  `Resource`; `summary` of `LearningPath` (`None` when its file authors none); `word_count` of
  `UserEntry` (which counts its own `content` when it is built), `PathStep` and `Ku`.
- Every type's `get_summary()` and `explain_existence()` read only fields the type holds.
- A read of one of the three on a type that never held it is gone: the Askesis bundle's
  curriculum text (it is the cited resources, as it was in effect), the step page's fallback
  to `step.content`, the explore page's reading-minutes read, the entry renderer's and the
  recipient card's `summary`, the report card's `report.content`.
- The embedding maps of PathStep, Ku and Resource no longer name `summary`. No vector's text
  changes: none of the three types stores one.
- `UserEntryUpdateRequest.summary` is deleted (no door sent it).
- `scripts/migrations/entity_base_stored_keys_2026_12.py` gains three entries. Each takes its
  key off the nodes of every type whose model does not declare it (the list is read from the
  models). The census prints, per type, how many nodes hold the key and how many of those hold
  more than an empty value.

**What a page or a read answers differently.**

| Where | Before | After |
|---|---|---|
| An entity in JSON, of a type that does not declare the field | `"content": null`, `"summary": ""`, `"word_count": 0` | the key is absent |
| A UserEntry's API answer | `content`, `summary` (always empty), `word_count` | `content`, `word_count` |
| A FormSubmission's API answer | the three, always empty | none of the three |
| A LearningPath whose file authors no `summary`, in JSON | `""` | `null` |
| `POST /api/exercises/report` | `"content": null` beside the report's uid | no `content` key (the page reloads and reads the report at its own door) |
| A node created by the app, of a type that does not declare them | stores `summary: ""` and `word_count: 0` | stores neither |
| A vault file that authors `summary:`, `content:` or `word_count:` on a type that does not declare it | stored | the file is refused against that field, as any key naming no field is |
| The search card of an entity with no description | the entity's `content` | the same, for the two types that hold one |
| Askesis' curriculum text, the step page, the explore page's reading minutes, an entry's Markdown, the recipient card | fell back to a value no node held | unchanged in effect: the fallback is gone |

No file in either local vault authors one of the three on a type that does not declare it:
two LearningPath files author `summary`, and seven PathStep files author `content:` in
frontmatter, which the sync moves into the content chunks as it does a body.

**Decided on Mike's behalf, his to reverse.** `summary` stays on LearningPath, where two live
paths hold text. `word_count` stays on Ku, which the sync writes and nothing reads yet, and on
UserEntry for its API answer. The script takes a key off a non-declaring type whatever it
holds; the census shows first how many hold more than an empty value (2026-12-21: none). The
report endpoint drops its `content` key, which only ever answered `null`.

**Left as it is, filed.** Three Cypher rows still read a `summary` no node holds and answer
`null` as before (the ready-to-learn and learning-recommendation rows of a Ku, the journal
metadata of an entry); the prerequisite-candidate row coalesces `summary` before
`description`. Whether Askesis' bundle should carry the lesson body is a question of its own.

**The live graph.** Nothing was written. Mike runs `--confirm` when he chooses; until then the
leftover keys are stored and read by nothing.

**Tests.** `tests/unit/models/test_entity_body_fields.py` (23 cases: the declaration table;
an entry's count; a Task node storing the three reads as a Task; a step, a Ku and a path read
what the sync stored; the vault door refuses a file authoring one on a type without it and
stores a path's summary and a resource's body; the entry's and the form submission's
answers; the curriculum text). `tests/integration/migrations/test_entity_base_stored_keys.py`
(the census counts each key on the types that do not declare it and writes nothing; the
removal leaves each key on the types that do; a created Task stores none of the four).

## Row 8: `parent_entity_uid`, `created_by`

Ruled 2026-12-22 (question 2), as row 7: each field is declared only on the types that use it.

**The table, read on `bea1794ab`** (the same trace and hand reads as row 7's).

| Type | `parent_entity_uid` | `created_by` |
|---|---|---|
| RevisedExercise | Set by `TeacherReviewService.request_revision` to the report it answers: the same uid as its `report_uid`. No reader. Live: 1 of 1. | Set to the teacher by the same call: the same uid as its `user_uid`. No reader. Live: 1. |
| ActivityReport | None. | Set to the admin who wrote it. **Read:** the report page's "From <name>"; the privacy audit's admin uid. Live: 1 of 2. |
| EntryReport | None. | Stamped by the review writers' statements: the same uid as `author_uid`. No reader. Live: 2 of 2. |
| UserEntry | None. | Set to the owner by `create_entry`. Read by the entry's API answer. Live: 54 of 77. |
| FormSubmission | None. | Set to the submitter by `submit_form`. Read by its API answer. |
| LearningPath | None. | Authored by its vault file (two files, `created_by: system`). No reader. Live: 2 of 2. |
| Every other type | Never set, never read. | Never set, never read. |

**What changed.**

- `Entity` declares neither (11 fields). `created_by` is a field of `UserEntry`,
  `FormSubmission`, `ActivityReport`, `EntryReport`, `RevisedExercise` and `LearningPath`;
  `parent_entity_uid` of `RevisedExercise`.
- `Entity.is_derived` is deleted: it read `parent_entity_uid`, and only the entry's API answer
  read it (always `false`). `EntityType.is_derived()`, the trait of a type, is untouched.
- An entry's and a form submission's API answer keep `created_by` and lose
  `parent_entity_uid` and `is_derived`.
- The stored-key script gains two entries: each key leaves the nodes of every type whose model
  does not declare it.
- Two comments and two tests said the Shared-with-me inbox resolves who shared a thing from
  `created_by`. It reads the entity's owner (`SharingBackend`, `entity.user_uid AS
  sharer_uid`); the comments now say what the field is.

**What a page or a read answers differently.**

| Where | Before | After |
|---|---|---|
| An entity in JSON, of a type that declares neither (a Task, a Ku, …) | `"parent_entity_uid": null`, `"created_by": null` | the keys are absent (a Task answers 35 keys, was 37) |
| A UserEntry's or a FormSubmission's API answer | `created_by`, `parent_entity_uid: null`, `is_derived: false` | `created_by` |
| A vault file that authors `created_by:` or `parent_entity_uid:` on a type that does not declare it | stored | the file is refused against that field. The two files that author `created_by` are LearningPath files, and store it as before. |

**Decided on Mike's behalf, his to reverse.** `created_by` stays on UserEntry and
FormSubmission, where it repeats the owner, because
[the staged peer-feedback direction](../feedback-loop-staged-directions.md) counts on every
user-authored writer stamping it. It stays on EntryReport and RevisedExercise, where it
repeats `author_uid` and `user_uid` and nothing reads it, and `parent_entity_uid` stays on
RevisedExercise, where it repeats `report_uid`: each is written today, so each is kept and
filed as a question, not retired here.

**The live graph.** Nothing was written. No live node of a type that declares neither holds
either key (census of 2026-12-21), so the two new entries are expected to find nothing.

**Tests.** `tests/unit/models/test_entity_provenance_fields.py` (12 cases: the declaration
table; no `is_derived` on the base; a Task node storing both reads as a Task; a revised
exercise reads both; a Task file authoring either is refused and a path file's `created_by`
is stored; the two API answers). `tests/integration/migrations/test_entity_base_stored_keys.py`
(the removal takes both off a Task and a Ku, the derivation off an entry, and leaves who wrote
an entry, a path and a revised exercise). Row 7's three review findings are fixed here: the
fixture's ownership comes from `EntityType.is_user_owned()`, the parametrized frontmatter is
`dict[str, str]`, and a seed comment says what the node holds.

## Row 9: the substance counters

Ruled 2026-12-22 (question 6): the ten counters and their methods move from `Curriculum` to
`PathStep`.

**The table, read on `4b4098e33`.** Ten names: five counts (`times_applied_in_tasks`,
`times_practiced_in_events`, `times_built_into_habits`, `times_reflected_in_entries`,
`choices_informed_count`) and the stamp of each one's latest credit.

| Type | Set | Read |
|---|---|---|
| PathStep | By `KuBackend.increment_substance` and its batch twin: a credit that names the step, or a Ku the step composes. | By the step's own methods (`substance_score()`, `needs_review()`, `get_substantiation_summary()` and five more), which no production code calls: [the staged counter arm](../per-node-substance-counters.md). |
| Ku | By the same two statements, on a credit that names the Ku. Node state: no model holds them. | In Cypher only. |
| LearningPath | Never: the increment matches `:Ku` or `:PathStep` and no other node. | Never. |
| Exercise | Never, for the same reason. | Never. |

**The live graph, read-only, 2026-12-22.** 38 of 121 Kus and 15 of 25 PathSteps hold a counter
(`times_applied_in_tasks` and `times_reflected_in_entries`, with their stamps). No node of any
other type holds one of the ten, nor either key of the score's cache.

**What changed.**

- The ten fields, the score's cache pair and the eleven methods that read them are declared
  on `PathStep`. `Curriculum` adds 12 fields to `Entity` (confidence and the learning
  metadata), and `LearningPath` and `Exercise` hold no counter and no substance method.
- `SUBSTANCE_COUNTERS` and `SUBSTANCE_TIMESTAMPS` stay where `Ku` and `PsService` read them
  (`core/models/curriculum.py`); a Ku registers them as node state, as before.
- The stored-key script gains no entry: the live graph holds none of the ten on a type that
  does not hold it. Its type selector now spares a key a type registers as node state
  (`types_not_holding`): listed with the old selector, a counter would have been taken off
  every Ku.

**What a page or a read answers differently.**

| Where | Before | After |
|---|---|---|
| A LearningPath or an Exercise in JSON | ten counters at 0 or `null`, and the two cache keys at `null` | the twelve keys are absent (a path answers 29 keys, was 41; an exercise 36, was 48) |
| A PathStep, in JSON or on a page | | unchanged |
| A vault file that authors a counter on a path or an exercise | stored | the file is refused against that field. No vault file authors one. |

**Left as it is.** The methods have no production caller and stay staged, by the 2026-08-21
ruling the case file records. The cache pair moves with the score it caches.

**Tests.** `tests/unit/test_curriculum_field_separation.py` (the ten are a step's fields and
no path's, exercise's or intermediate's; the methods are a step's), `test_node_state_registry.py`
(a credit is a PathStep field and Ku node state), `test_curriculum_ku_hierarchy.py` (the
substance cases build a step), and the migration test's
`test_a_key_a_type_holds_as_node_state_is_not_taken_off_it`.

## Row 10: `created_at` and `updated_at`

Ruled 2026-12-22 (question 4): both are required stored properties. A create stamps them as
before; a stored node without one is refused by its read and named by the census.

**How the field says it.** `Entity` keeps the two factories, because a model constructed for a
create holds the stamps the create writes and no create passes one. Each field also carries
`STAMPED_AT_CREATE_META` (`core/models/field_storage.py`): the mapper applies no default for a
field so marked, so a node that lacks the property, or holds a null there, raises
`UnreadableStoredValueError` ("is absent, and the field requires a value") like any other
required property, and `unreadable_fields` names it for the census. Taking the default off the
field was the other way to say it; every construction of an entity for a create would then
pass two stamps, and the marker leaves those sites as they are.

**The live graph, read-only, 2026-12-21.** All 376 `:Entity` nodes store both stamps. No live
read answers differently.

**What changed.**

- `_read_node_field` refuses an absent or null stamp. `with_create_stamps(props, cls)` sets the
  stamps a create will write on properties no node holds yet; the vault door's check that a
  prepared file's values can be read back (`batch_preparer._unsendable`) reads through it, since
  a prepared file carries no `created_at` (the upsert statement stamps it on create).
- **The vault door's node upsert stamps `created_at` when two files name one uid.** Both rows
  matched the node the first one created, the marker read as "matched" for both, and neither
  took the created branch: the node was stored with no `created_at`. The marker is now a token
  the call draws, and a node is created by the statement when it holds that token, so every
  row naming that uid reads it as created; the created branch merges (a created node holds only
  its uid and the marker, so the result for one row is the same), and `created_at` is written
  once (`bulk_upsert_backend.build_node_upsert_template`). A property of the marker's name that
  a node already stores is some other value: it reads as a match and is taken off. The owner
  gate reads the node's owners alone, never the marker.
- **No writer leaves a node without a stamp.** A patch or a vault file that holds a null for
  either stamp is refused before any statement runs (`UnstorableValueError`, against that
  field): a null in a `SET n += $props` takes the property off the node. The vault door's
  create branch writes `updated_at` as well as `created_at` when a row carries neither.
- The stored-value census, the graph-health poller (`check_stored_values`) and
  `./dev stored-value-census` name a node without a stamp, through the same read.

**What a page or a read answers differently.**

| Where | Before | After |
|---|---|---|
| A stored node with no `created_at` or no `updated_at` | read as created, or updated, at the moment of each read | refused by its read, as a node without a `title` is; named by the census |
| A model constructed for a create | stamped | unchanged |
| Two vault files naming one uid, synced together | the node holds no `created_at` | it holds one |
| A goal with no `created_at`, completed from the vault | `GoalAchieved` reports no duration | unchanged: the completion row reads only the fields the event uses, and answers none for a stamp the node lacks |

**The cost, which the recommendation had not priced.** The integration tier seeds most of its
entity nodes by raw Cypher, and the per-test census fails a test that leaves an unreadable node.
192 files under `tests/integration` and the shared helpers gained the two stamps on their seeds
(about 840 changed seed lines), and 47 unit files gained them on node dicts handed to the
mapper (`STAMPS`, `tests/helpers/stored_node.py`). Three seeds whose test reads a window from
`created_at` (habit adherence, life-path momentum) take a stamp before the window, not "now".

**Tests.** `tests/unit/adapters/test_mapper_reads_every_type.py` (each of the 25 types refuses
a node without either stamp; a null is refused as an absent one; the census read names each; a
model constructed for a create is stamped; properties no node holds yet take the create's
stamps), `tests/integration/test_graph_census_control.py` (a node seeded without its stamps
fails an unmarked test and is excused by the marker),
`test_vault_door_status_transitions.py` (two files naming one event leave a node holding both
files' values and a `created_at`; the goal with none is marked as the unreadable node it is),
and `test_node_write_reporting.py` (each node a bulk upsert creates from rows that carry no
stamp is read back as its model). The unit file also holds the refused patch.

## Row 11: the record

No behaviour. The docs and docstrings that still described the base as it was say what the
code is, each count read from the models:

- `ENTITY_TYPE_ARCHITECTURE.md`'s hierarchy: `Entity` has 11 fields (it said about 18),
  `UserOwnedEntity` adds 2 (`visibility` is the base's, with another default), `EntryReport`
  adds 9, `Resource` 8. CLAUDE.md's hierarchy says 8 for `Resource` too.
- `yaml-to-graph.md`: `Curriculum` adds 12 fields and holds no body or `domain`; a Ku has seven
  fields of its own.
- Model docstrings: `Ku` +7, `RevisedExercise` +13, `FormSubmission` +5, `TaskTemplate` +14;
  `entity.py`, `ku.py` and `task_template.py` no longer place the substance counters on
  `Curriculum`.
- This ledger moved to `done/`, with the five references to it (the index, ADR-027, ADR-037,
  ADR-074 and the stored-key script).

## What the arc leaves

**The base.** `Entity` declared 19 fields when the arc began and declares 11: `uid`, `title`,
`entity_type`, `domain`, `description`, `status`, `visibility`, `tags`, `created_at`,
`updated_at`, `metadata`. It names no type, holds no vector, and its methods are true of every
type. Each field that left is declared on the types that hold one.

**For Mike to run.** `scripts/migrations/entity_base_stored_keys_2026_12.py` takes five keys
(`content`, `summary`, `word_count`, `parent_entity_uid`, `created_by`) off the live nodes of
the types whose model no longer holds them, and the old default (`domain: knowledge`) off
every node that stores it. With no flag it prints the census and writes nothing; `--confirm`
removes and prints the census again, which must read 0. No read is broken while it has not
run. The five keys are skipped by the model's read and named as undeclared keys by the
stored-value census (`./dev stored-value-census`, and the graph-health poller's warning). The
old default is another matter: `domain` is still a field and `knowledge` still a member of its
enum, so the stored-value census reads it as a value like any other, and only the script's own
census counts it. A clean stored-value census does not say the script has run.

**Questions the rows raised and left.** Each is in the arc's to-do file with what was measured.

- Three stamps repeat another field and nothing reads them: `EntryReport.created_by`,
  `RevisedExercise.created_by`, `RevisedExercise.parent_entity_uid`. One live FormSubmission
  holds no `created_by`.
- `SUBSTANCE_COUNTERS` and `SUBSTANCE_TIMESTAMPS` live in `core/models/curriculum.py`, which no
  longer declares a counter; `Ku` and `PsService` read them there.
- The category door (`domain`) is on Goal's and Choice's forms only. It offers the subject
  areas (`Domain.subject_areas()`), which leave out `finance` and `learning` as system areas:
  a goal about money takes `business` or none. Whether that list is right is Mike's to say.
- The vault door's completion row answers no `created_at` for a goal whose node lacks one,
  where the model's read refuses that node (row 10).
- The vault door reports nothing when two files name one uid, and its prior-status read has no
  concurrent test (row 10).

**Not this arc's, and still open:** the shared status list, the `Domain` enum's two kinds of
member, the facades, and `UserContext`'s unread fields ([§ Left out, on purpose](#left-out-on-purpose)).

## Left out, on purpose

- **`EntityStatus`.** One status list of 14 serves all 25 types, and the status-guarded writes
  ([ADR-087](../../decisions/ADR-087-status-guarded-conditional-writes.md)) are built on it. Mike
  ruled on 2026-12-16 that it stays a separate question.
- **Splitting the `Domain` enum.** It holds system areas (`tasks`, `habits`, `finance`, `system`,
  `all`) beside subject areas (`tech`, `health`, `spiritual`). Search facets and the relationship
  registry read the system members. Row 6 changes the default and nothing else; the split is a
  design question of its own.
- **Kept, because it is not residue:** the universal `:Entity` label with a type label; the one
  generic backend; the `entity_type` discriminator; Ku as a leaf; `ku_type` as a Cypher parameter
  name where it names the Ku type.
- **The facades** (the review's item 5) and **`UserContext`'s unread fields** (item 4) are their
  own work.
