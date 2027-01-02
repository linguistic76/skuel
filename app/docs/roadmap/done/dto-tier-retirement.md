---
title: "DTO Tier Retirement — Plan & Ledger"
updated: 2027-01-02
status: "done"
registered: 2026-12-15
ruled: 2026-12-15
---

# DTO Tier Retirement — Plan & Ledger

**Status:** CLOSED 2026-12-20 — ruled by Mike 2026-12-15. Ten stages, one pull request each except
stage 6, which is two (6a and 6b), and stage 8, which is five (8a, 8b, 8c, 8d and 8e), each in a
**fresh context**. The **Status** column of [§ The stages](#the-stages) names each stage's pull
request. Nothing here is open: `InvoiceDTO` stays by ruling 6, and the vector leaves the model in
the Entity-base follow-up ADR-092 names, after this arc.
**Decision record:** [ADR-092 — One Model, One Reader](../../decisions/ADR-092-one-model-one-reader.md),
which supersedes ADR-035.
**Measured on:** `main` at `83c5ed722`, 2026-12-15. Every number here was measured once. Re-measure
before relying on one ([§ How to re-run the probes](#how-to-re-run-the-probes)).

---

## How to run a stage

1. Read this document and ADR-092.
2. Take the first stage in [§ The stages](#the-stages) whose Status is not merged.
3. **Census before editing.** The worklists in the appendix were true at `83c5ed722`. Line numbers
   move, and a stage that lands changes the next one's list. Re-run the probe the stage depends
   on, and read each site before changing it.
4. One Path Forward: the stage removes the old path from its own scope. No stage leaves a
   converter call that is known to do nothing.
5. In the same pull request, set the stage's Status here to its PR number, and correct anything in
   this document the census showed to be wrong.

## The finding

The direction holds, and re-measuring made the case stronger. Of 97 places where a service
converts backend data through a DTO, 69 are handed what the mapper built. 66 of them do nothing;
the other 3 stood between a missing uid, read as `None`, and the next line. The other 27
are fed by about 30 backend reads that return a node's property map, plus the rich context. No
probe found a call site that behaved differently from its classification.

The end state, from ADR-092:

```
HTTP  →  Pydantic request  →  frozen model  →  mapper  →  node
node  →  mapper  →  frozen model  →  JSON boundary  →  HTTP
```

What stays, on purpose: the Pydantic request models (the edge), the typed `*UpdateIntent` patches
(ADR-066), the frozen models. This arc removes one of an entity's five declarations, not all the
duplication: `due_date` is declared in `Task`, `TaskDTO`, `TaskCreateRequest`, `TaskUpdateRequest`
and `TaskUpdateIntent`. Whether request and intent can be derived is a later question; do not fold
it in.

## The stages

| # | Stage | What goes | Behaviour change | Size | Status |
|---|---|---|---|---|---|
| 0 | **The decision.** ADR-092 supersedes ADR-035; this plan and ledger | nothing in code | none | docs only | ✅ #1835 |
| 1 | **Delete the no-op conversions.** The 69 call sites, and the two extra converter copies. The one site handed a DTO (`user/user_context_service.py:555`) calls `Task.from_dto` directly until stage 5 removes the generator's DTOs. Then narrow the remaining converter to accept a property map only, so mypy refuses a model from here on | 69 calls, 2 methods (and the copy's 2 callers) | at 66 sites none. Three staged methods with no door (`track_choice_learning_outcomes`, `get_conflicting`, `miss_habit_event`) answer a uid that does not exist as not-found, where the converter raised (ruled by Mike). In tests: the 12 unit test files whose fakes returned dicts return models, as the backend does, and the converter's own tests drop the model and DTO cases ([§ Stage 1's census](#stage-1s-census)) | 39 source files, 20 test files | ✅ #1837 |
| 2 | **The shared reads return models.** The twelve `*_raw` reads in the search, temporal and hierarchy adapter mixins build models in the adapter; their ports and the three service mixins follow; `_raw` leaves their names | 15 conversions (the fifteenth is `habits_search_service.py:525`, also fed by `active_raw`) | yes: see [§ What changes when a read moves](#what-changes-when-a-read-moves) | 3 adapter mixins and the activity backend cluster, 3 port files, 3 service mixins ([§ Stage 2's census](#stage-2s-census)) | ✅ #1838 |
| 3 | **The domain reads return models.** Eleven domain reads, `get_events_on_date`, the three ActivityReport reads, the two sharing reads, and both `get_cited_resources` reads (the PathStep backend's, with its consumers Askesis and `PsService.get_cited_resources`, and the Ku backend's twin), on one typed row. The mixin's `_to_domain_models` and the list converter are deleted. `search_entry_content` is registered in `PLANNED_METHODS` | 11 conversions, 5 direct `from_dict` sites, 2 converter functions | yes, same kind; two reads narrowed, and one unreadable Resource now leaves the citations out ([§ Stage 3's census](#stage-3s-census)) | 6 adapter files, 13 service files, 7 port files, the orchestrator, a route file and 3 UI files | ✅ #1839 |
| 4 | **The rich context holds models.** `UserContextQueryExecutor` reads every item of the nine `entities_rich` kinds (the six activities, `learning_paths`, `path_steps`, and the `ku` window's Kus through the knowledge rows) as its model; a node the mapper refuses is in no list and is named in `UserContext.unread_rich_nodes`. Readers move from `entity["x"]` to `entity.x`. The Askesis step read (`askesis/context_retriever.py`, a `PathStepDTO.from_dict` over the step's rich-context map) moves with them. The `ku` list holds only Kus the knowledge statement read (see Constraints) | the last conversion, the last direct `from_dict` in `core/`, `dto_converters.py` | readers see enums and dates, not strings; five model defaults and the unread nodes ([§ Stage 4's census](#stage-4s-census)) | 31 source files, 42 test files | ✅ #1840 |
| 5 | **Builders build models.** The two generators and three `create_event` sites build `Task` / `Event`; the six orchestration handlers answer models | 19 DTO constructions, 3 `to_dto()`, 7 `from_dto` (the one stage 1 left at the DTO-fed site among them), 32 writes onto a built DTO | response JSON for six routes with no UI caller: each item gains three keys; nothing the generators produce changes ([§ Stage 5's census](#stage-5s-census)) | 9 source files, 7 test files | ✅ #1842 |
| 6a | **Production stops naming the tier.** `dto_class` leaves `DomainConfig` and its two factories, the 16 relationship configs, and every service, mixin and infrastructure helper that carried it, with `get_user_items_in_range_base`'s two unread class parameters. `ConversionHelpersMixin` and `ConversionOperations` go; the `user_uid` check they held moves, unchanged, into `CrudOperationsMixin`. The refusals that outlived their conversions go: `_ensure_configured_for_search`, `_ensure_conversion_classes` and `TimeQueryMixin`'s four. `DTOProtocol`, `DomainModelClassProtocol` and the `KnowledgeUnitDTO` alias go. The demo builds a `Task`, and every test fixture outside the tier's own tests that built a model through its DTO builds the model | the tier's names in 34 production files and 4 model files, and in 32 of the 65 test files that named it ([§ Stage 6's census](#stage-6s-census)) | none for a door or a page: each of the 46 `BaseService` subclasses has a model class, so no refusal that went could refuse one. The staged `PsGraphService.get_prerequisite_chain` answers its chain, where it answered a database error for any chain with a step in it | 84 source files, 58 test files, 12 docs; about 1,390 lines out, 640 in | #1843 |
| 6b | **Delete the tier.** The 28 entity DTO modules, `from_dto` / `to_dto` on every model, the protocols' DTO members, the entity half of `dto_helpers.py`, `GroupDTO`, the orphaned `UserProgress` and `Transcription` pairs, and the tier's tests, each rule they hold moved to its holder first ([§ What 6b deletes, and where each rule goes](#what-6b-deletes-and-where-each-rule-goes)) | 3,544 lines of DTO modules, plus the model methods, helpers and tests | none | wide, mechanical | #1845 |
| 7 | **The non-entity DTOs.** Nine classes, each by [ruling 6](#ruling-6-the-non-entity-dtos) (the tenth, `GroupDTO`, goes in 6b), then `dto_helpers.py`, the Askesis converters, `enum_fields_for` and the DTO halves of three tests ([§ Stage 7's census](#stage-7s-census)) | 9 classes, 7 modules (1,193 lines) | none for a door or a page: no door reaches the two Askesis creates, whose stored node now carries the model's `updated_at` | 25 source files, 13 test files; 2,228 lines out, 322 in | #1847 |
| 8a | **The census and the simple row reads.** Stage 8's census of every backend read that hands `core/` a node's property map ([§ Stage 8's census](#stage-8s-census)). The reads that are simple projections move: `search_by_alias`, `query_foundational_knowledge` and the staged `search_entry_content` build the model in the adapter; `query_relationships_by_type`, `discover_semantic_bridges`, the staged `infer_transitive_relationships`, `list_for_pathstep` and the two designation reads answer a typed row; `find_cross_domain_connections` loses the property map no reader read | 10 backend methods; `LifePathCoreService._parse_datetime_field` | yes, same kind (D8): the foundational read ranks PathSteps only, where a Ku could take a place in its limit; a bridge or an inference whose links hold no confidence is read where the service raised `TypeError`; a designation stamp that is not a moment fails the read. Nothing a page shows changes for a value the writers store | 21 source files, 6 test files; about 900 lines in, 270 out | #1848 |
| 8b | **The other remaining reads.** What [§ Stage 8's census](#stage-8s-census) leaves, but the post-write read, the search hub and the forms reads: the four insight reads and the two ingestion history reads build their models in the adapter; the staged `find_prerequisite_chain`, which both censuses missed, answers each end as its model; `traverse(include_properties=True)` and the two reads with no caller are deleted ([§ Stage 8b's census](#stage-8bs-census)) | 7 backend reads moved, 3 deleted | yes, same kind (D8): an ingestion history stamp is a `datetime`. Nothing a door stores or a page shows changes | 18 source files, 6 docs, 9 test files; about 670 lines in, 460 out | #1849 |
| 8c | **The vault door's post-write read.** `read_entity_fields` handed `core/` a property map per uid, which the lenient readers in `status_transitions.py` read. `read_post_write_rows` answers a typed row per entity, of only the fields its completion or reopen event reads, each read by the mapper's rule for that field. Built from a written table of every case `main`'s read answers, measured through the door ([§ Stage 8c's census](#stage-8cs-census)) | 1 read; 5 lenient readers and 2 field maps | yes, by ruling: a node holding a value the read refuses in a field its event reads, or no `user_uid`, loses that one event (logged at ERROR) where `main` published it from a guess; the batch's other events are published. Only another writer stores such a value. A goal status spelled as only the mapper reads it reopens. Nothing the door stores changes, and no event changes for a value the door stores (measured: the 34 answers that differ are each a shape only another writer stores) | 6 source files, 5 test files, 3 docs | #1850 |
| 8d | **The forms reads.** `FormSubmissionBackend.list_by_user` answers `FormSubmission` models and `get_submissions_for_template` a typed row (the model, and the user who owns it); the teacher's page stops parsing `form_data` by hand. First written as one stage with the search hub and split from it, as its kickoff allowed: the forms reads are ruled and small, the hub reaches about 58 test files. Built from a measured table of every case `main`'s reads answer ([§ Stage 8d's census](#stage-8ds-census)) | 2 reads; 3 doors | yes, by ruling: `GET /api/form-submissions` answers the model's fields (`form_data` an object, no vector, no undeclared property). By D8, and ruled 2026-12-20: a submission holding a value its model refuses fails its list where `main` listed it, and one with no `created_at` or a bare day in it is dated as the model reads it (no door stores either; the live graph holds none). Two more, made by this stage and fixed in it: the learner's forms page shows a failed read as one, and the submit door refuses an answer a JSON response cannot carry (`NaN`, a lone surrogate, nesting past the serializer's depth). No page changes for a submission a door stores | 8 source files, 5 test files, 2 docs | #1873 |
| 8e | **The search hub.** `query_vector_index` and `query_fulltext_index` answer `IndexHit` (the node as its model, and its score), `hybrid_search` `HybridSearchHit`, `faceted_search_raw` `FacetedRecord`; `SearchResultItem.entity` is an `Entity` and `SearchResponse.results` a list of `SearchHit \| SearchCard`. Not split from each other, since they meet in one type. Built from a measured table of every case `main`'s reads answer ([§ Stage 8e's census](#stage-8es-census)) | 3 reads and their consumers; `entity_type_value`, which they orphaned | yes, by ruling (2026-12-20): a node holding a value its model refuses fails its kind's search where `main` listed it (D8.1); the model's reading of five values (an upper-case enum, a PathStep's default minutes, an absent stamp sorting newest, `priority_score` unread, a bare day at midnight UTC); FULL `unified` answers 200 with the model's fields where `main` answered 500. One more, made by this stage and fixed in it: the vault door refuses a file holding, as JSON text, a value no JSON answer sends (`NaN` or an infinity, a lone surrogate, nesting past the serializer's depth), which read as the model made the search hub's answer 500. No page changes for a value a door stores but a PathStep's `15 min` | 32 source files, 61 test files, 14 docs | #1874 |
| 9 | **The record.** Delete `three_tier_type_system.md` after rehoming what is still true; rewrite the Type System section of `CLAUDE.md`; sweep the 53 citing files and the `pydantic` and `python` skills | the doc | none | docs, comments | #1875 |

### Why stage 1 comes first

66 of the 69 deletions change no behaviour, and mypy proves 53 of the 69 today; the other 3 answer
a missing uid as not-found ([§ Stage 1's census](#stage-1s-census)). Doing them first cuts the
worklist from 97 to 28 before any read changes, and it isolates the test-fake rewrite in a pull
request where a failure can only mean a fake was wrong. It also means no later stage starts with a
converter call that is known to do nothing.

### What changes when a read moves

Stages 2, 3 and 8. Four things change; decide and test each before the first read moves.

1. **Strictness.** `from_neo4j_node` raises `UnreadableStoredValueError` on a value it cannot
   read, and one bad node fails the list. The DTO path already raised on a bad value in a field
   the DTO carries and parses, and one bad node already failed its list there. The mapper also
   refuses what the DTO path read past: a bad value in a field the DTO does not carry, an absent
   `uid` or `title`, and a bad value in five structured fields the DTO does not parse (stage 2's
   probe, [§ Stage 2's census](#stage-2s-census)). The DTO path did not refuse every bad value in
   a field it parses: it reads a date from a value's first ten characters, so a `due_date` stored
   as `2026-10-21 09:00:00` reads through it and the mapper refuses it. Since #1841 the mapper
   also refuses a plain field's value of another kind (text in a number or `bool` field, a
   number in a text field, a float in an `int` field, a bool in a number field) and a
   collection item of another kind; an `int` in a `float` field reads as the int it is
   ([§ Stage 4's census](#stage-4s-census)). The live graph has no
   unreadable value today (`./dev stored-value-census`, 33 labels, no unreadable value, no
   undeclared key), and the integration census already fails any test that writes one. Run the
   census again before each stage that moves a read, with the vector check beside it: the census
   leaves `embedding` out, so read `valueType(n.embedding)` and `size(n.embedding)` per label as
   well ([§ How to re-run the probes](#how-to-re-run-the-probes)).
2. **Vectors.** The results carry `embedding` (1,024 floats, about 9 KB on the wire; a full page
   of 100 is about 0.9 MB from AuraDB), as `get` and `find_by` results already do.
   `jsonable_content` strips them from JSON. The two heaviest sites are `search` (295 live calls
   in the integration tier) and the calendar range read (309). **Stage 2 measures size and time
   before and after.** Mike ruled that the vector leaves the model in the Entity-base follow-up,
   not here.
3. **`visibility`** is read from the node for the 12 types whose DTO never carried it.
4. **A failed read** is a `Result` from the backend, not an exception inside the service
   (`tests/unit/adapters/test_mapper_readers_answer_a_result.py` holds every model-building
   backend read to that). Its category is the backend's SYSTEM failure, as for `get` and
   `find_by`; a read the service wrapped in `with_error_handling` answered DATABASE before, so
   its HTTP answer moves from 503 to 500 (stage 2's are listed in its census).

One thing must not change: **`metadata`** reaches a reader parsed and frozen (`mappingproxy`) on
both paths. Every DTO lists `metadata` in its `dict_fields`, so the DTO path already decodes the
stored JSON text. A read that moves keeps that, with a test that reads a stored `metadata` back.

The rich context already carries full property maps, vectors included: the MEGA-QUERY returns
`properties(task)` and its five siblings. Stage 4 adds no weight.

### What 6b deletes, and where each rule goes

After 6a no code outside `core/models` names an entity DTO, `dto_class`, `DTOProtocol` or the
conversion mixin, and no production code calls an entity's `from_dto` or `to_dto`. 6b deletes
what is left, in one pull request, and moves each rule the DTO path held to the holder named
below in the same diff. Re-run 6a's census first ([§ Stage 6's census](#stage-6s-census)); its
TESTS list is the test worklist below. Every name and count here was measured at 6a's head.

**Production code to delete.**

- **The DTO modules:** the 28 entity DTO modules, 3,544 lines. They are
  `core/models/entity_dto.py`, `core/models/user_owned_dto.py`, `core/models/curriculum_dto.py`,
  and every `*_dto.py` under `core/models/` except the four stage 7 owns
  (`askesis/askesis_dto.py`, `habit/completion_dto.py`, `principle/reflection_dto.py`,
  `user/user_dto.py`).
- **The model side:**
  - on `Entity` (`core/models/entity.py`): `from_dto`, `_from_dto`, `to_dto`, and `_ABSENT`,
    the sentinel `_from_dto` reads with;
  - the `from_dto` / `to_dto` pair on `Curriculum` and on each of the 25 leaves;
  - each model module's import of its DTO (27 modules), and `entity.py`'s and
    `entity_type_declaration.py`'s;
  - the package `__init__`s that re-export a DTO: `core/models/templates`, `forms`,
    `user_entry`, `interaction`.
- **The protocols, in `core/models/protocols/`:** `DomainModelProtocol`'s `from_dto` / `to_dto`
  members; the whole of `conversion_protocols.py` (`DTOConvertible` and `DomainModelConvertible`,
  which nothing uses); and their re-exports in `protocols/__init__.py`.
- **The DTO half of `core/models/entity_type_declaration.py`:** the rule
  `EntityDTO.__init_subclass__` applies.
- **The entity half of `core/models/dto_helpers.py`:** each function, and each
  `dto_from_dict` / `dto_to_dict` parameter, that only the entity DTOs reach. Census them against
  the users that stay. On the day those were:
  - `habit/completion_dto.py` and `principle/reflection_dto.py`: `dto_from_dict`, `dto_to_dict`;
  - `user/user_dto.py`: `dto_to_dict`, `ensure_dict_fields`, `parse_datetime_fields`;
  - `lifepath/lifepath_core_service.py`: `parse_datetime_field`;
  - `askesis.py`, `completion.py`, `reflection.py`: `domain_to_dto`;
  - `test_mapper_refuses_unreadable_values.py` and `test_search_visibility_scoping.py`:
    `parse_enum_field`.

  Whatever only the entity DTOs reach goes in 6b; the rest goes in stage 7.
- **Two offset helpers:** `offset_to_jsonable` and `jsonable_to_offset`
  (`core/models/templates/offset_helpers.py`).
  - Only the template DTOs use them, and one test, `test_activity_template_vault_door.py`, which
    reads a stored offset with `jsonable_to_offset`; read it through the mapper.
  - `authored_offset_to_jsonable` stays: the vault door uses it.
  - Its docstring and the preparer's `canonicalize_template_offsets` describe the vault-door
    offset as the same three-key shape "the DTO write path" stores. The preparer's also names a
    JSON API template door. Neither path exists. Correct both to the shape the mapper stores.
- **GroupDTO:** `GroupDTO`, `Group.from_dto` / `to_dto`, and the converter functions
  `group_pure_to_dto` and `group_dto_to_pure`. By [ruling 6](#ruling-6-the-non-entity-dtos) it
  goes with `dto_class`, which 6a removed.
- **Two pairs left without a caller:** `UserProgress.from_dto` / `to_dto` and
  `Transcription.from_dto` / `to_dto`. They exist to satisfy `DomainModelProtocol` and nothing
  calls them.
- **Three RENAMED values in `scripts/health/stale_names.py`** that point at a DTO:
  `JournalSubmissionDTO` and `JournalReportDTO` point at `UserEntryDTO`, and the `ku` import entry
  points at `KuDTO`. Adding the deleted DTO names to DELETED is stage 9's work
  ([§ For stage 9](#for-stage-9-what-must-find-a-home-before-the-three-tier-doc-is-deleted)).
- **Comments that describe the tier as live:**
  - `neo4j_mapper.py`: "an instance of another class (a DTO)";
  - `universal_backend.py`: "`DomainModelProtocol` (uid, created_at, to_dto, from_dto)";
  - `user_backend.py`'s module docstring, and the comment that repeats it in
    `services_bootstrap/_backends.py`;
  - `crud_queries.py`: "DTOs use `list[str]`";
  - `timestamp_helpers.py` and `type_converters.py`, which name DTO parsing;
  - the `_bound_entity_type` docstring in `detect_bloat.py`;
  - the comments in `entity.py`.
- **Two test doubles that exist only to satisfy the protocol's pair:** `MockDTO`, and
  `MockModel`'s `from_dto` / `to_dto`, in `tests/unit/test_base_service.py`.

**Left in place on purpose.**

- `Entity.__post_init__`'s fallback for `visibility=None`. Its comment justifies it only by
  "dict/DTO", and only a model built by hand reaches it. 6b decides whether it goes. (6b removed
  it: [§ Stage 6b's census](#stage-6bs-census).)
- `status_transitions._as_int`, which is stage 8's
  ([appendix A5](#a5-candidate-row-reads-stage-8)).

**The rules the DTO path held, and where each lives after 6b.** Each holder was probed at 6a's
head.

| Rule | Its holder after 6b | Its test after 6b |
|---|---|---|
| A user-owned entity has an owner (`_from_dto` refused a DTO with no `user_uid`) | the mapper: `UserOwnedEntity.user_uid` is required, and each of the 13 user-owned types refuses an absent or null `user_uid` with `UnreadableStoredValueError` | `test_mapper_refuses_unreadable_values.py` holds required fields in general, and one owner case: a Task with no `user_uid` (`no-owner`). **Add** one mapper test over the 13 types, absent and null |
| An absent or null `status` reads as the type's default (Task `draft`, Event `scheduled`, Habit `active`, Ku `completed`, …) | the mapper | held for all 25 types only by `test_dto_status_default.py::test_the_mapper_and_the_dto_path_read_one_status`. **Move** it to a mapper test over the 25 types, absent and null; the DTO half of the file dies |
| Stored list text reads as its items: a JSON list as its items, a lone JSON object as one item, `""` and null as none. Text that is not JSON is refused | the mapper (`_sequence_items`) | held only through `ensure_list_field` (two tests in `test_declared_types.py`). **Add** the lone-object, `""` and not-JSON cases as mapper reads |
| A record field reads as its records, and an item that is not one is refused | the mapper | the mapper path of `test_nested_values_round_trip.py` (every record field, 25 types) and `test_declared_types.py`. `test_from_dto_refuses_a_value_no_record_can_be_read_from` dies. The mapper also refuses its value, `milestones=["[", "{"]`, with "an item is a str, not a Milestone"; add that case to a mapper test if none holds it |
| A list becomes a tuple | nobody: only `_from_dto` did it | none. A model built directly takes the value it is given, and 6a's fixtures pass tuples |
| A leaf refuses another type's `entity_type` | the model | `TestFrozenTier::test_leaf_model_refuses_everything_but_its_own_member`; `TestDTOTier` dies |
| Dates, instants and enums parse from their stored form, and driver temporals convert | the mapper | `test_mapper_refuses_unreadable_values.py`, `test_persistence_instant_readers.py`, `test_rich_context_reader.py` (DriverDate, DriverTime, DriverDateTime), `test_declared_types.py`, and the integration door file below |
| `publication_state` reads as its enum on PathStep, LearningPath, Exercise and Ku; an absent one reads `published` | the mapper | held only through the DTO (`test_search_visibility_scoping.py::test_publication_state_survives_the_dto_round_trip`). **Move** it to a mapper read of the four types |
| These fields reach the model: a turn-in's `turn_in_revision`, a principle's `why_important`, a choice's `decision_context`, an event's and a choice's `completed_at`, and a Ku's `nous_subtopic` and `complexity` | the mapper | each file's DTO cases die. **Move** each case that has no mapper twin to a `from_neo4j_node` read: `test_turn_in_label.py`, `test_promoted_activity_columns.py`, `test_completion_fields.py`, `test_nous_subtopic.py`. `test_ku_complexity.py` holds both paths; its DTO half dies |
| The embedding fields are left out of a DTO | nobody: the model declares them and the mapper reads them | `test_dto_from_dict_embedding_filter.py` dies |
| The `create_*` factories' defaults (a uid, PRIVATE, the status) | nobody calls the factories in production; the model's own defaults | `test_model_clarity_invariants.py::test_visibility_defaults_are_real_typed_field_defaults`; `test_uid_generator.py`'s `task_dto_with_a_title` case dies |

**The test files, each with its fate.** 6a's census lists 33 files that still name an entity
DTO class or `dto_class`. Five more test the tier without naming one:
`test_dtos_have_no_update_path.py`, `test_dto_date_write_normalization.py`,
`test_dto_path_driver_temporals.py`, `test_nested_values_round_trip.py` and `test_base_service.py`.

- **Delete:**
  - `test_dtos_have_no_update_path.py` (the `stale_names` DELETED list already names
    `update_from`);
  - `test_dto_from_dict_embedding_filter.py`.
- **Move the rule, then delete the rest:** `test_dto_status_default.py` (the status rule above).
- **Rename and keep:**
  - `test_dto_date_write_normalization.py`: keep `TestDerivedDateFields` and
    `TestUpdateIntentDateNormalization`, which are update-intent rules, under a name such as
    `test_update_intent_date_fields.py`. Its other classes (`TestConvertDatesToIso`,
    `_DateOnlyDTO`, `TestDtoToDictDateNormalization`) test `convert_dates_to_iso` and
    `dto_to_dict`, and go or stay with those helpers (above).
  - `tests/integration/routes/test_dto_path_driver_temporals.py`: keep its three door tests,
    which are live mapper and JSON-boundary rules, under a new name. Its docstring wrongly says
    the reads go through the DTO.
- **Trim:** `test_dto_driver_temporals.py` loses the Event parity and serialization tests and
  the `parse_time_field` cases. Until stage 7 it keeps the `parse_date_field`,
  `parse_datetime_field` and `ensure_dict_field` cases, and the census over the DTOs that remain.
- **Drop the DTO cases, keep the rest:**
  - `test_entity_type_integrity.py`: `TestDTOTier` goes, `TestFrozenTier` stays;
  - `test_model_clarity_invariants.py`: the DTO equality and registration cases;
  - `test_nested_values_round_trip.py`: four of its five paths go, the mapper path stays;
  - `test_converters_leave_inputs_alone.py`: the class-map and `from_dto` cases, and the entity
    DTOs in its `from_dict` census (the non-entity DTOs stay in it until stage 7);
  - `test_entity_owns_nested_data.py`: the export cases;
  - `test_enum_named_fields.py`: the DTO classes in its census;
  - `test_declared_types.py`: one test;
  - `test_curriculum_ku_hierarchy.py`: the DTO round-trip class, and the DTO halves of its two
    "unauthored" tests;
  - after its rule moves: `test_search_visibility_scoping.py`, `test_turn_in_label.py`,
    `test_promoted_activity_columns.py`, `test_completion_fields.py`, `test_nous_subtopic.py`,
    `test_ku_complexity.py`;
  - `test_entity_type_status_coverage.py`: its `ActivityReportDTO` case;
  - `test_habit_keystone_is_identity.py` (`total_attempts`) and `test_principle_dormant.py`
    (`is_active`): each asserts that a field is on no DTO; the model half stays;
  - `test_uid_generator.py`: `task_dto_with_a_title`;
  - `test_activity_template_ingestion.py`: the DTO half of its offset parity test;
  - `test_base_service.py`: `MockDTO`, and `MockModel`'s pair.
- **Mostly the tier.** Read each, keep what tests the model, delete what tests the DTO:
  - `test_ku_three_tier.py`;
  - the six `tests/unit/models/test_*_template.py` files' DTO serialization tests;
  - `test_form_submission.py`, `test_form_template.py`, `test_user_entry.py`;
  - `test_resource_ku.py` (it dispatches through `Entity.from_dto`);
  - `test_submission_types_extension.py`.
- **Not the tier; these stay:**
  - `test_habits_completion_service.py`: `HabitCompletionDTO`, stage 7;
  - `test_finance_api_routes.py`: `InvoiceDTO`, D7;
  - `test_data_flow_walkthrough_doc.py`: it asserts the tier's absence.

## Rulings (Mike, 2026-12-15)

Do not re-litigate.

1. **Order: the no-op deletion comes first.**
2. **ADR-092 in stage 0, the doc sweep last.**
3. **The wider rule is in this arc, as its last code stage: `core/` never receives a node's
   property map.** The first recommendation was to leave the row reads out of the arc. Only its
   sequencing half held up: the reads should not sit mid-arc (they are independent of the
   deletion, and their size is unmeasured), but a service reading a node map by hand is the same
   hazard that caused #1662, #1663 and #1675, so the narrower claim would not have been true. The
   wider rule is ADR-092's end state (D3), with the row reads last (stage 8), tracked in this
   ledger. No live harm was found: the GET-route census passes with every route seeded.
4. **The rich context is done here** (stage 4).
5. **`search_entry_content` is staged.** It is registered in `PLANNED_METHODS` in stage 3.
   The same ruling first said the three superseded `*_raw` report reads are deleted. **Amended by
   Mike the same day: they stay.** The census behind the first wording read them as caller-less.
   They are not: each holds its query and is called by its entry-named twin in the same file
   ([§ Where a service still receives a node's property map](#where-a-service-still-receives-a-nodes-property-map)).
   They return rows, not a node's properties, so this arc has no claim on them, and the design
   that joins an exercise waiting for a learner to an entry waiting for a report will reshape
   them ([Assigned Exercises After ADR-091](../assigned-exercises-after-adr-091.md)).
6. **A DTO with no production caller: first consider whether a production caller should be
   built.** His words: "if they have no production caller, consider if a production caller should
   be built." Considered for each, [below](#ruling-6-the-non-entity-dtos).
7. **User, Group and Askesis stay outside `Entity`.** Each keeps one frozen model (ADR-092 D6).

Also ruled that day:

- **The vector leaves the model in the Entity-base follow-up, not in this arc.**
- **The six orchestration routes answer models.** The routes that answer `TaskDTO`
  (`/goals/generate-tasks`, `/goals/task-templates`, `/goals/generate-tasks-all`,
  `/goals/critical-tasks`) and the two that answer `EventDTO` (`schedule_events`,
  `event_templates`) have no caller in `ui/`, `static/js` or another route. Five test files reach
  them and follow.
- **`three_tier_type_system.md` is deleted at the end of the arc, not rewritten.** Mike: "there
  really is no three tier system after this".

Ruled 2026-12-18, for stage 8c:

- **The post-write read refuses per entity, not per batch.** Mike: "yes let's go with your
  recommendation". A node whose field the event reads holds a value the read refuses: that one
  entity's event is not published, logged at ERROR, and the rest of the batch's events are. The
  row reads only the fields the event uses, so a stray value in another field does not stop the
  event. A node with no `user_uid` is refused the same way
  ([§ Stage 8c's census](#stage-8cs-census), rows C1–C6 and F2).
- **An aware `completed_at` and a day string in a moment field keep `main`'s answers**:
  `occurred_at` naive on the stored clock, and the day widened in the owner's zone (rows A1–A3,
  B4). A native `Date` there is a value the mapper refuses, so the ruling above takes it (C1).

Ruled 2026-12-18, after stage 8c merged:

- **A completion at the calendar's edge costs its own event, not the batch's.** Asked: should a
  day such as `completion_date: 9999-12-31`, which makes the event builder raise, cost only its
  own event as a refused value does? Mike: "let's go with your recommendations here." The
  builder answers that entity beside the events it built; the door names it at ERROR and
  publishes the rest; the stamp clear, the reopens and the sync's remaining post-write passes
  run ([§ Stage 8c's census](#stage-8cs-census), row A12).

Ruled 2026-12-18, for the forms reads (stage 8d):

- **`GET /api/form-submissions` answers `FormSubmission` models.** Asked in 8b's session: moving
  the two forms reads to models changes that route's JSON (`form_data` an object where it was the
  stored JSON text, the model's fields, no embedding), and the teacher's submissions list would
  read a typed row (the model plus the submitter's uid and name) and stop parsing `form_data` by
  hand. Mike: "yes let's go with your recommendation." Built in 8d
  ([§ Stage 8d's census](#stage-8ds-census)). The question said no page's output changes. That
  holds for every submission a door stores; the census names the stored shapes for which it does
  not.

Ruled 2026-12-20, for those shapes (stage 8d), both asked with the measured rows:

- **One form submission its model refuses fails its list.** Asked: fail the list and say so,
  as every list read has since stage 2 (ADR-092 D8.1), or leave that one submission out, log
  it at ERROR and list the rest (8c's answer for events)? Recommended: fail. No door stores
  such a value, the live graph's census is clean, and `main` lists a row it cannot open.
- **A form submission with no `created_at`, or a bare day in it, is dated as the model reads
  it**: the moment of the read, and midnight UTC shown in the viewer's zone. Asked: accept this
  where `main`'s lists showed no date and the day as written? Recommended: accept. No door
  stores either, the live graph holds neither, and the detail pages already read them so.

  Mike, to both: "yes, go with your recommendations on both"
  ([§ Stage 8d's census](#stage-8ds-census), rows C1–C4).

Ruled 2026-12-20, for the search hub (stage 8e), the three asked with the measured rows:

- **A node its kind's model refuses fails that kind's search** (ADR-092 D8.1), on the faceted
  read and on both index reads, and each consumer's failure branch is left as `main` has it
  (the intelligent search's 500 for a one-kind query, the related fragment and the hybrid
  search reading a failure as nothing found). The other answers were 8c's (leave the node out,
  named at ERROR) and keeping `main`'s answer by not reading that node as its model.
- **The model's reading of five values is accepted**: an upper-case `complexity` or
  `learning_level` shown as the member's value; a PathStep with no `estimated_time_minutes`
  shown as `15 min`; an absent `created_at` or `updated_at` sorting as newest; `priority_score`
  no longer read from the node; a bare day sorting at midnight UTC. Keeping `main`'s display
  would mean search reading those fields itself beside the mapper.
- **FULL `unified` answers 200 with the model's fields** where `main` answered 500, and **the
  vault door refuses a file holding, in a field stored as JSON text, a value a JSON answer
  cannot send** (`NaN` or an infinity, a lone surrogate, nesting past the serializer's depth),
  as #1873's submit door does: with the model, such a node with no embedding makes FULL
  one-kind `unified` answer 500 where `main` answered 200.

  Mike: "Let's go with your recommendations for all three questions"
  ([§ Stage 8e's census](#stage-8es-census)).

### Ruling 6: the non-entity DTOs

The test applied: is there a capability behind the class that nothing else carries? In every case
the capability is live or staged and is carried by the frozen model; the DTO is a second
declaration of it, so no caller is owed.

| DTO | The capability behind it | Carried today by | Verdict |
|---|---|---|---|
| `UserDTO`, `UserPreferencesDTO` | reading and writing an account | `User` through the mapper; `User` has no `to_dto` / `from_dto` at all | no caller to build; delete |
| `PrincipleReflectionDTO` | a reflection on a principle | live: `PrinciplesService` and `principles_api.py` over `UniversalNeo4jBackend[PrincipleReflection]` | no caller to build; delete |
| `AskesisCreateDTO`, `AskesisUpdateDTO` | creating and changing a user's Askesis settings | staged: `create_askesis` / `update_askesis` are in `PLANNED_METHODS` and do call these, through helper functions | the capability stays staged; its methods build `Askesis` and the patch from the request |
| `AskesisDTO` | the default Askesis record | `get_or_create_for_user`, which has no caller in production (measured in stage 7: only its own file's `get_user_askesis` and a protocol name it, and nothing calls `get_user_askesis`) | build `Askesis` |
| `HabitCompletionDTO` | recording a completion | live; built and converted on the next line, twice | build `HabitCompletion` |
| `GroupDTO` | none of its own; it was `GroupService`'s `dto_class` (it lives beside `Group` in `core/models/group/group.py`) | `Group` | goes with `dto_class`: 6a removed it as the `dto_class`, and 6b deletes it with `Group.from_dto` / `to_dto` and the converters `group_pure_to_dto` and `group_dto_to_pure` |
| `AnalyticsSummaryDTO` | a generated analytics report | live: built in `analytics_service.py:394` and converted on the next statement by `dto_to_summary` | build `AnalyticsSummary` |
| `SearchResultDTO` | a cross-domain search result | `SearchResponse` (`core/models/search_request.py`); the DTO is one re-export with no reader | no caller to build; delete |
| `InvoiceDTO` | invoices | the invoice module takes no changes while it waits for ChargeKeep | stays; ADR-092 D7 names it as the one exception |

## Constraints

- **`core/` cannot import the mapper** (SKUEL022; ADR-044: the boundary is the backend). So the
  reading moves down: the adapter hands `core/` a model. Never a mapper import in a service, and
  never a core port that just re-exports the mapper.
- **The MEGA-QUERY's `entities_rich` items** are property maps built in Cypher by
  `UserContextQueryExecutor` (an adapter). That is where they can become models.
- **Not every `entities_rich` item comes from the query executor.**
  `UserContextPopulator.populate_ku_window_entities` (`core/services/user/user_context_populator.py`)
  builds the `ku` list in Python from the knowledge rows. Before stage 4 it used `{"uid": uid}`
  when an engaged node had no row there, a map that cannot be a `Ku` (no `title`). Stage 4
  settled it: the window lists only the Kus the knowledge statement read, each the row's model, so
  a mastered or viewed node with no knowledge row is no item
  (`tests/unit/services/user/test_ku_window_lists_only_kus.py`).
- **The PathStep backend's `get_cited_resources` has two consumers.** Askesis
  (`askesis/context_retriever.py:889`) and `PsService.get_cited_resources` (`ps_service.py:715`),
  which copies each resource map and adds the citation's `locator`. Both move together in stage 3,
  on a typed row that holds the `Resource` and the locator. The Ku backend's method of the same
  name is a separate read; stage 3 moved it onto the same row, because the resource chip both
  pages render takes one input.
- **`unified_sharing_service.py`** reads an entity of any type. The mapper needs the class:
  `ENTITY_TYPE_CLASS_MAP[entity_type]` (`core/models/entity_types.py`), applied in the adapter.
- `./dev quality` holds mypy at 0 errors. The static probe turns every no-op into a type error,
  which makes it a worklist.
- **Twelve property-map call sites are reached by no integration test** (marked in
  [appendix A1](#a1-the-27-call-sites-handed-a-property-map-and-the-1-handed-a-dto)). When the
  read behind one moves to the mapper, the move brings a test with it.
- Disk on the development laptop was 97% full on the day. Run integration tests one file at a
  time and clear stopped testcontainers.

## What was measured

### Against the first estimate

| | First estimate (`80e53d7c9`) | Measured (`83c5ed722`) |
|---|---|---|
| Converter call sites | about 103 | **97** (census by AST) |
| Handed a finished model (no-op) | 53 proven, about 50 unknown | **69**: 53 by mypy, 16 by reading the source; 3 of them a model or `None` ([§ Stage 1's census](#stage-1s-census)) |
| Handed a property map | 6 seen live | **27** (12 by mypy, 15 by reading), 15 of them seen live |
| Handed a DTO | 0 seen | **1** (`user/user_context_service.py:555`, fed by the task generator) |
| Live probe coverage | GET routes, 11 seeds, 630 events | **whole integration tier**: 5,556 tests, 4,474 converter events, POST flows included |
| Sites where live disagreed with static | not measured | **0** of the 50 sites the tier reaches |
| Converter implementations | 1 | **3**: `dto_converters.py`, plus own copies in `base_analytics_service.py:173` and `relationships/unified_relationship_service.py:203` that build `dto_class(**data)` with no parsing. Live, both received only models (43 and 32 calls) |
| Routes answering a DTO | 4 (`TaskDTO`) | **6**: also `schedule_events` and `event_templates` answer `EventDTO` |
| Rich context | one call site | one conversion, but `entities_rich[…]["entity"]` is a property map read as a dict in **about 24 files** |
| `dto_class` plumbing | `DomainConfig` and its readers | also `core/models/relationship_registry.py` (a `dto_class` per domain) and `core/models/protocols/conversion_protocols.py` |
| `visibility` missing from DTOs | 11 types | **12** |
| Live graph, read by the mapper's rule | not run | **clean**: `./dev stored-value-census`, 33 labels, no unreadable value, no undeclared key |
| Unit fakes that hand a dict where the backend hands a model | "many" | **22 no-op sites, 12 test files** |

Unchanged between the two: 32 `*_dto.py` files, 4,222 lines; six direct `XDTO.from_dict(` sites in
`core/`; `embedding*` on no DTO. Both counted two attribute assignments on a DTO; stage 5's census
found 32 writes onto a built DTO ([§ Stage 5's census](#stage-5s-census)).

Two limits. 47 of the 97 call sites are reached by no integration test (all six in
`habits/habits_planning_service.py`, for example). For the 35 no-op sites among them (32 proven by
mypy) that does not matter; two of the 35 are among the three that read `None` for a missing uid,
and each of the three has a unit test for that path. For the 12 property-map sites it does (see
Constraints).

### The backend already returns models

`_CrudMixin` builds every entity with `from_neo4j_node(record["n"], self.entity_class)`
(`adapters/persistence/neo4j/_crud_mixin.py`; 45 `from_neo4j_node(` calls across `adapters/`).
Until stage 1, services then called `self._to_domain_model(x, TaskDTO, Task)`, whose first branch
was `if isinstance(data, model_class): return data` (`core/utils/dto_converters.py`, deleted in
stage 4). Stage 1 deleted those calls and the branch.

### Where a service still receives a node's property map

**Twelve `*_raw` backend methods return entity nodes** that a service pushes through the DTO
(stage 2). Each lives in an adapter mixin that holds `self.entity_class`, so it can build the
model itself:

| Adapter mixin | Methods | Service caller |
|---|---|---|
| `_search_raw_mixin.py` | `text_search_raw`, `relationship_traversal_raw`, `graph_aware_search_raw`, `array_any_match_raw`, `array_contains_raw` | `mixins/search_operations_mixin.py` |
| `_temporal_mixin.py` | `user_activity_range_raw`, `upcoming_raw`, `overdue_raw`, `active_raw` | `mixins/time_query_mixin.py`, `habits/habits_search_service.py` |
| `_hierarchy_mixin.py` | `get_children_raw`, `get_parent_raw`, `get_hierarchy_raw` | `mixins/hierarchy_read_mixin.py` |

They return `[record["n"] for record in data]` or `result.data()` rows: plain property dicts, with
driver temporal types still in them. `core/ports` declares the raw methods (31 `_raw(` mentions),
so each signature change is a port change too. `_organizes_mixin.py` defines a read with the
same name, `get_hierarchy_raw`, that is not one of the twelve (A5). Stage 2 moved the twelve:
each builds its model in the adapter, and `_raw` has left their names
([§ Stage 2's census](#stage-2s-census)).

**Eleven more, not named `_raw`, do the same from the domain backends** (stage 3; each returns
`list[Neo4jProperties]`): `get_pending_choices`, `get_choices_needing_decision`,
`get_events_in_range`, `get_recurring_events`, `get_active_habits_prioritized`,
`get_principles_due_for_review`, `get_principles_needing_review`,
`get_related_principles_by_traversal`, `get_principles_by_category`, `get_assigned_tasks`,
`get_exercise_entries_for_user`.

**The other eighteen `*_raw` methods are not the DTO's business:**

- rows, used as dicts: `distinct_values_raw`, `faceted_search_raw` (rows carrying an `entity` map
  plus graph context; stage 8 looks at it), `hierarchy_query_raw`, `get_domain_context_raw`, the
  two learning-state reads, and seven reads in `_user_entry_report_query_mixin.py` consumed by
  `report/report_relationship_service.py`;
- already models despite the name: `get_steps_raw`, `list_steps_raw` (`Result[list[PathStep]]`);
- older names, each still called: `get_pending_submissions_raw`, `get_report_summary_raw` and
  `get_submission_chain_raw` hold the queries, and their one caller each is the entry-named
  method beside them in `_user_entry_report_query_mixin.py` (`get_pending_entries_raw`,
  `get_entry_report_summary_raw`, `get_entry_chain_raw`), which `ReportRelationshipService`
  calls. They stay as they are (ruling 5).

**The rich context** (stage 4): `core/services/user/rich_context.py` turned a MEGA-QUERY
`entities_rich` item into a model through `to_domain_model(dict, dto_class, model_class)`. Since
stage 4 the query executor reads each item as its model
(`adapters/persistence/neo4j/rich_context_reader.py`).

### What the DTO path loses that the mapper keeps

Field sets compared for all 25 types (model fields minus DTO fields; no DTO has a field its model
lacks):

- `embedding`, `embedding_model`, `embedding_updated_at`: on no DTO. An entity read through the
  DTO path has no vector; one read through the mapper has it.
- `visibility`: on no DTO of the 12 types that are not user-owned. Read through the DTO path they
  take the default.
- The rest are fields that are never stored (projections and edge carriers on Task, Event, Habit:
  `contributes_to_goal_uid(s)`, `reinforces_habit_uid`, `success_rate`, `supports_goal_uid`).

### Where a DTO is used to build (stage 5)

- `core/services/goal_task_generator.py`: nine `TaskDTO.create_task(...)`; it then does
  `Task.from_dto(dto)` + `replace(...)` and creates through the Tasks door, and returns `TaskDTO`s
  to its routes (`adapters/inbound/orchestration_routes.py`).
- `core/services/habit_event_scheduler.py`: seven `EventDTO(...)`.
- `EventDTO.create_event(...)`: `events/_orchestration_mixin.py:325`,
  `events/_scheduling_mixin.py:161`, `events/events_habit_integration_service.py:466`.
- Writes onto a built DTO: 32, not the two first counted (`events/_orchestration_mixin.py:341`,
  `events/_scheduling_mixin.py:173`). The two generators set fields and `metadata` items after
  construction too ([§ Stage 5's census](#stage-5s-census)). Each can be a constructor argument or
  a `dataclasses.replace`.
- `.to_dto()` outside `core/models`: three calls in the two generators, three in
  `adapters/inbound/finance_api.py` (`InvoiceDTO`, which stays).

### The plumbing that exists only for the tier (stage 6)

- 32 `*_dto.py` files, 4,222 lines. 25 are entity DTOs (one per `EntityType`) plus `EntityDTO`,
  `UserOwnedDTO`, `CurriculumDTO`.
- `core/models/dto_helpers.py` (616 lines): `dto_from_dict`, `dto_to_dict`, `domain_to_dto` and
  their parsers. Outside `core/models`, `dto_from_dict` has one user and the other two none.
- `core/utils/dto_converters.py` is deleted (stage 4, with its last caller; its list twin went in
  stage 3 with the mixin's `_to_domain_models` and its `ConversionOperations` declaration, the
  singular in stage 2). `ConversionHelpersMixin` and `ConversionOperations` held only
  `_validate_required_user_uid` until 6a deleted them and moved the method into
  `CrudOperationsMixin`.
- `dto_class` (6a removed every one): the `DomainConfig` field, set by the six activity domain
  configs and by 14 services' own configs; the 16 relationship configs; and the readers, the
  three service mixins (`search_operations_mixin.py`, `time_query_mixin.py`,
  `hierarchy_read_mixin.py`), `base_service.py`, `unified_relationship_service.py`,
  `learning_alignment_bridge.py` and `semantic_relationship_linker.py`. A list measured at
  `83c5ed722` also named `base_analytics_service.py`, `core/ports/base_service_interface.py` and
  `core/models/protocols/conversion_protocols.py`. None of the three reads `dto_class`: the first
  named the relationship service's DTO type parameter, the second the `DTO` type variable
  `ConversionOperations` took, the third shows `dto_class` in a docstring example.
- `Entity.from_dto` / `_from_dto` / `to_dto` and each leaf's pair; `DTOProtocol` and the
  `from_dto` / `to_dto` members of `DomainModelProtocol`
  (`core/models/protocols/domain_model_protocol.py`); the DTO half of
  `core/models/entity_type_declaration.py` and `enum_field_registry.py`.
- Since stage 4 no module calls a converter (twelve before stage 1, one before stage 4). The one
  direct `DTO.from_dict` left in a first-party tree is the demo's, named in the stage row.
- Read by nothing since stage 1, and removed in 6a: `LearningAlignmentBridge.service` and
  `.dto_class`; `UnifiedRelationshipService._dto_class` and its `dto_class` property;
  `SemanticRelationshipLinker.dto_class`. `UnifiedRelationshipService._model_class` stays: the
  no-config fallback of `config_lookup_label` reads it. So does the bridge's refusal of a
  service with no `model_class`.
- Left by stage 2, each a refusal that outlived its conversion, and removed in 6a:
  `SearchOperationsMixin._ensure_configured_for_search()` (nine calls) and
  `HierarchyReadMixin._ensure_conversion_classes()` refused a service with no `dto_class` or
  `model_class` and returned the pair, which the moved search reads and the three hierarchy reads
  no longer unpacked; `TimeQueryMixin`'s four refusals (three on `self._dto_class is None`, one
  through a local copy; the first count said three); and `get_user_items_in_range_base`'s
  `dto_class` and `model_class` parameters, read by nothing.
- `DomainModelClassProtocol` (`core/models/protocols/domain_model_protocol.py`): exported, used
  by nothing; deleted in 6a with `DTOProtocol`.
- Docs that named the converter: stage 4 took it out of `docs/patterns/three_tier_type_system.md`
  and the `python` and `neo4j-cypher-patterns` skills when it deleted it. Stage 3 rewrote the four that named the
  mixin's conversion method (`core/services/mixins/README.md`, `SERVICE_TOPOLOGY.md`,
  `SERVICE_CONSOLIDATION_PATTERNS.md`, `protocol_architecture.md`).
  `docs/technical_debt/MYPY_BACKEND_LIMITATIONS.md` is wrong already: its § 3 example has a
  backend `get` call `_to_domain_model`, a method no backend has (they read with `from_neo4j_node`,
  typed `-> T`), and its error counts were measured before mypy reached 0.

### Tests

- 77 test files name an entity DTO class; 238 lines call `.to_dto()`, `.from_dto(` or
  `XDTO.from_dict(`.
- Six files are named for the tier:
  `tests/unit/models/test_dto_date_write_normalization.py`,
  `tests/unit/models/test_dto_driver_temporals.py`,
  `tests/unit/models/test_dto_status_default.py`,
  `tests/unit/models/test_dtos_have_no_update_path.py`,
  `tests/unit/test_dto_from_dict_embedding_filter.py`,
  `tests/integration/routes/test_dto_path_driver_temporals.py`. Stage 6's census found that only
  two of them test the tier and nothing else. The other four also hold a rule that outlives it:
  a mapper rule, an update-intent rule, or a helper the non-entity DTOs still use. 6b's list gives
  each file its fate ([§ What 6b deletes, and where each rule goes](#what-6b-deletes-and-where-each-rule-goes)).
- Many unit-test fakes hand a service a property dict where the real backend hands a model. They
  pass today only because the converter accepts anything. Once it is gone they return models, as
  the backend does ([appendix A4](#a4-unit-test-files-whose-fakes-hand-a-dict-to-a-no-op-site-stage-1)).
  Other test files call a converter directly. Two of them assert the branches stage 1 removes:
  `tests/unit/models/test_converters_leave_inputs_alone.py` and
  `tests/unit/test_base_service_refactoring.py` require that a model passes through and that a DTO
  is converted. Stage 1 removes those assertions with the branches and keeps the dict-input
  cases, which go with the converter in stage 6. Census the rest at stage 1's start
  (`grep -rl 'to_domain_model\|dto_from_dict' tests`). The heaviest
  `from_dict` users are the tier's own tests (`test_entity_type_integrity.py`,
  `test_nested_values_round_trip.py`, `test_converters_leave_inputs_alone.py`).

### For stage 9: what must find a home before the three-tier doc is deleted

- Obsolete: ADR-035's rule, the doc's diagrams, its "When to Use Each Tier", its "Tier 2" section,
  `DTOProtocol`, the conversion round-trip tests.
- Still true; check each has another home, else move it: the Pydantic request-model rules
  (`API_VALIDATION_PATTERNS.md`), the typed write boundary (ADR-066,
  [update-intents.md](update-intents.md)), frozen dataclass dynamic defaults, `entity_type`
  declared on the class header, the User exception (which stops being an exception).
- Size on the day: 53 files cite `three_tier_type_system.md` (25 of them `.py`), 37 code files say
  "three-tier" or "Tier 2", and three skills cite the doc.
- **Added by stage 6a.** These docs and skills name what 6a removed: `dto_class`, `_dto_class`,
  `ConversionHelpersMixin`, `ConversionOperations` and `DTOProtocol`. Each sample that passes
  `dto_class=` now raises `TypeError`.
  - `CLAUDE.md`: the BaseService line "**6 Mixins:** ConversionHelpers, CRUD, …" (there are
    five), and the DomainConfig line that lists `dto_class` first.
  - `docs/patterns/CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md` says "Every sample on this page
    runs as written". Its samples pass `dto_class=`. Its field table marks `dto_class` required.
    It says `__init__` copies three fields; it copies two.
  - `docs/guides/BASESERVICE_QUICK_START.md`, four sites: the mixin tree's
    `ConversionHelpersMixin` line, two `dto_class=` samples, and the `ConversionOperations`
    protocol-check sample.
  - `docs/architecture/SERVICE_TOPOLOGY.md`: the mixin tree, which names `ConversionHelpersMixin`
    as the row readers' foundation, and two `dto_class: TaskDTO` samples.
  - `docs/patterns/protocol_architecture.md`: the `ConversionHelpersMixin` →
    `ConversionOperations` sample.
  - `docs/patterns/LEARNING_ALIGNMENT_BRIDGE.md`: it says the bridge derives `dto_class` from the
    service's config; the bridge reads only `model_class`.
  - Samples with `dto_class=` or `_dto_class` in eight more docs:
    `docs/patterns/search_service_pattern.md`, `SERVICE_CONSOLIDATION_PATTERNS.md`,
    `error_handling_decorators.md`, `docs/architecture/SEARCH_ARCHITECTURE.md`,
    `CURRICULUM_GROUPING_PATTERNS.md`, `RELATIONSHIPS_ARCHITECTURE.md` (§ the config's fields),
    `docs/domains/ku.md` and `lp.md`.
  - The same in five skill files: `activity-domains/COMMON_PATTERNS.md`,
    `curriculum-domains/ARCHITECTURE_DIFFERENCES.md` and `PATTERNS.md`, and
    `skuel-search-architecture/SKILL.md` and `PATTERNS.md`.
  - Records: ADR-023, ADR-024, ADR-025, ADR-026 and ADR-031 (whose mixin table names
    `_dto_class: type[DTOProtocol]`), `docs/investigations/PROTOCOL_MIXIN_ALIGNMENT_SOLUTIONS.md`,
    and three files under `docs/migrations/`. Decide whether each takes a note or is left as
    history.
  - After 6b: add the deleted DTO names to `scripts/health/stale_names.py`'s DELETED list.
- **Added by stage 6b.** What the deletion made false and 6b did not correct:
  - 59 tracked Markdown files name a deleted entity DTO, `_from_dto`, `read_as`,
    `record_fields`, `conversion_protocols` or a deleted helper: 12 under `docs/decisions/`, 8
    each under `docs/patterns/` and `docs/architecture/`, 11 in `.claude/skills/`, the rest in
    `docs/roadmap/`, `docs/domains/`, `docs/migrations/` and two more.
  - `three_tier_type_system.md` § the nested-value paragraph describes `read_as` and
    `Entity._from_dto` as the readers, and its line naming `test_dto_status_default.py` points at
    a deleted test.
  - ADR-040 says "Pydantic request → GroupDTO → Group".
  - `docs/migrations/EMBEDDING_INFRASTRUCTURE_ALIGNMENT_2026-02-01.md` names the deleted
    `test_dto_from_dict_embedding_filter.py`.
  - Four `.py` files cite `three_tier_type_system.md`: `core/models/enum_field_registry.py`,
    `core/ports/query_types.py`, `scripts/docs_discover.py` and `scripts/health/stale_names.py`.
  - Test docstrings that tell a fix's history through a deleted DTO:
    `test_activity_create_validation_reach.py` (`GoalDTO`, `HabitDTO`),
    `test_choice_create_path_parity.py` (`ChoiceDTO.create_choice`), `test_task_create_edges.py`
    and `tests/integration/test_task_create_edge_roundtrip.py` (`TaskDTO`). Each states the
    invariant once rewritten.
  - The names for `stale_names` DELETED: the 28 entity DTO classes, `KnowledgeUnitDTO`,
    `GroupDTO`, `group_pure_to_dto`, `group_dto_to_pure`, `conversion_protocols`,
    `DTOConvertible`, `DomainModelConvertible`, `read_as`, `record_fields`,
    `offset_to_jsonable`, `jsonable_to_offset`, `parse_time_field(s)`, `ensure_list_field(s)`,
    `read_json_text`, `convert_dates_to_iso`, `convert_datetimes_to_iso`,
    `from_interaction_dto`.
- **Added by stage 7.** What the deletion made false and stage 7 did not correct:
  - 11 tracked Markdown files name a deleted class, module or helper:
    `docs/architecture/ANALYTICS_ARCHITECTURE.md` (§ `AnalyticsSummaryDTO`),
    `docs/architecture/MODEL_ARCHITECTURE.md` (the `dto_from_dict` / `enum_fields_for` line, the
    `user/` and `askesis/` rows, the `dto_helpers.py` row), `docs/patterns/UNIFIED_INGESTION_GUIDE.md`
    (`parse_enum_field`), `docs/patterns/DOMAIN_PATTERNS_CATALOG.md` (`domain_to_dto`),
    `docs/patterns/three_tier_type_system.md`, `docs/roadmap/request-models-no-door-reads.md`
    (`UserDTO`), `docs/roadmap/done/utc-instants-arc.md` (`dto_helpers`, three lines),
    `docs/decisions/ADR-037-embedding-infrastructure-separation.md`,
    `docs/migrations/EMBEDDING_INFRASTRUCTURE_ALIGNMENT_2026-02-01.md`,
    `docs/roadmap/done/submission-sharing-arc.md` (`dto_helpers.py:110-129`, history) and
    `.claude/skills/neo4j-cypher-patterns/PATTERNS.md`.
  - `tests/integration/routes/test_data_flow_walkthrough_doc.py` asserts the walkthrough reaches
    neither `core/models/task/task_dto.py` nor `core/models/dto_helpers.py`; both are deleted, so
    the assertion holds of nothing.
  - Module docstrings still describe tiers in files stage 7 did not edit:
    `core/models/askesis/askesis_request.py` ("Tier 1 - External") among them; the sweep's
    "three-tier" / "Tier 2" grep finds them.
  - The names for `stale_names` DELETED: `UserDTO`, `UserPreferencesDTO`,
    `PrincipleReflectionDTO`, `AskesisDTO`, `AskesisCreateDTO`, `AskesisUpdateDTO`,
    `HabitCompletionDTO`, `AnalyticsSummaryDTO`, `SearchResultDTO`, `dto_helpers`,
    `askesis_converters`, `search_models`, `domain_to_dto`, `dto_from_dict`, `dto_to_dict`,
    `parse_enum_field`, `parse_date_field(s)`, `parse_datetime_fields`, `ensure_dict_field(s)`,
    `convert_enums_to_values`, `enum_fields_for`, `dto_to_summary`, `summary_to_dto`,
    `askesis_create_request_to_dto`, `askesis_update_request_to_dto`,
    `create_askesis_dto_from_create_dto`, `askesis_update_changes`, `parse_datetime_field` (the
    private copy in `LifePathCoreService`'s module went in stage 8a).
- **Added by stage 8b.**
  - ADR-092's open question on the nodes that are not entities is answered in
    [§ Stage 8b's census](#stage-8bs-census): the rule reaches them.
  - `docs/migrations/PROTOCOL_MIXIN_ALIGNMENT_COMPLETE_2026-01-29.md` names `traverse`'s
    `include_properties` (history).
  - `docs/patterns/INSIGHT_ACTION_TRACKING.md`'s `get_insight_history` sample shows the store
    running the Cypher and calling `PersistedInsight.from_dict` on the node; the backend builds
    the insight since 8b.
  - The names for `stale_names` DELETED: `get_batch_cross_domain_context`, `HierarchyContextRaw`,
    `_insight_from_node`, `get_hierarchy_raw` (stage 2 renamed the hierarchy mixin's read of that
    name; 8b deleted `_OrganizesMixin`'s).
- **Added by stage 8c.**
  - The names for `stale_names` DELETED: `read_entity_fields`, `EVENT_SOURCE_FIELDS`,
    `REOPEN_EVENT_SOURCE_FIELDS`, and `status_transitions`' `_to_native`, `_as_date`,
    `_as_datetime`, `_as_int`, `_is_working_status` and `_stamp_of`.
  - `docs/roadmap/done/utc-instants-arc.md` names `status_transitions._as_datetime` four times and
    `_as_date` once, each in its record of what the arc found or a PR did; its PR 5 record points
    at the reader's name now, `_on_stored_clock`, for the arc's PR 8.
- **Added by stage 8d.**
  - The names for `stale_names` DELETED: `_rows_with_submitter`, and
    `get_submissions_for_template_for_teacher` (a method two docstrings and
    `OWNERSHIP_VERIFICATION.md` named that no class had; all three now name
    `get_submissions_for_template`).
- **Added by stage 8e.**
  - The names for `stale_names` DELETED: `get_dict_score`, `entity_type_value` and
    `get_entity_type_value` (their one runtime caller stamped the `_domain` key 8e deletes), and
    the search rows' keys `_domain`, `_score`, `_match_reason`, `_graph_context` and `_row_facts`.
  - ADR-056 (lines 106 and 117) names `_domain` routing keys, and
    `docs/roadmap/done/activity-links-arc.md` names `_graph_context`: each a record of its time.

### Stage 1's census

Measured on `main` at `096d7c51c`, and corrections to the figures above.

- **Call sites.** The AST census found 102 converter calls in `core/`: the 97 service sites, 3
  calls inside the converter and the mixin, and 2 that A2 did not list, the callers of
  `UnifiedRelationshipService._context_to_domain_model` (`relationships/_intelligence_mixin.py:329`,
  `relationships/unified_relationship_service.py:888`). Both were handed the backend's model
  (`backend.list` / `backend.get`) and went with the copy. None were in `adapters/`, `ui/`,
  `services_bootstrap/` or `scripts/`. After the stage: 30, the 27 property-map sites and the 3
  internal calls.
- **Which copy each site reached.** By method resolution, the `BaseAnalyticsService` copy served
  exactly the six `analysis["entity"]` sites (goals `_analytics_mixin.py`, habits
  `_behavioral_signals_mixin.py`), the relationship copy its two callers, and the mixin every other
  site. The relationship copy's `ValueError` for a missing class could not be reached:
  `DomainRelationshipConfig` requires both classes and every registry entry sets them.
- **The static probe** reproduced 66 errors: 53 model sites, 12 property-map sites and the
  mixin's protocol pin (`conversion_helpers_mixin.py:135`). `semantic_relationship_linker.py`
  reports at line 297 (A2's 296 is where the call starts).
- **Test fakes.** The twelve A4 files held. Two more test files were wrong in ways A4 could not
  see. `test_hierarchy_read_mixin.py` handed the three `*_raw` hierarchy reads finished models
  where the backend hands property maps (the converter's model branch passed them). And five
  files built fixtures through `from_dto` with enum values as plain strings
  (`Task.from_dto(TaskDTO(priority=Priority.HIGH.value, ...))`), a model no read builds; the dict
  round trip in the fake had turned them back into enums. Each now holds the enum, as the DTO's
  own annotation says. No assertion changed outside the converter's own tests.
- **Three of the 69 were handed a model or `None`.** `choices/choices_learning_service.py:262`
  (`track_choice_learning_outcomes`), `events/events_search_service.py:252` (`get_conflicting`) and
  `events/events_habit_integration_service.py:413` (`miss_habit_event`) read `backend.get`, which
  answers `Ok(None)` for a uid that does not exist (`adapters/persistence/neo4j/_crud_mixin.py:343`).
  There the converter refused `None` with a `TypeError`: it reached the caller of the two
  undecorated methods, and `get_conflicting`'s `@with_error_handling` answered it as a database
  failure. Mike ruled the answer: each now returns `Errors.not_found` for a missing entity. The
  three are staged with no door (`get_conflicting` and `miss_habit_event` are in `PLANNED_METHODS`;
  `track_choice_learning_outcomes` is called only through the `ChoicesService` delegation). In
  `miss_habit_event` the `None` is the re-read after the guarded write, which fails on a missing
  uid itself, so it is reached only when the event is deleted between the two statements. A unit
  test for each `None` path fails on the pre-guard code (two `TypeError`s, one database-category
  failure) and passes with the guard. No other site among the 69 has the converter standing
  between an `Optional` and the next line: every other single-entity feed is `get_or_fail`, a
  guarded `get`, `update` / `create` (both fail on a missing uid), a guarded write's entity, or a
  list.
- **The grep for test callers** (`to_domain_model\|dto_from_dict`) also matches three files that
  call `dto_from_dict` and no converter (`test_search_visibility_scoping.py`,
  `test_ku_three_tier.py`, `test_dto_from_dict_embedding_filter.py`).

### Stage 2's census

Measured on `main` at `2249ca540`.

- **Call sites.** 30 converter calls in `core/` before: the 27 property-map sites of A1 and the 3
  internal calls. 15 after: the 11 stage 3 sites, the rich context's, and the 3 internal calls.
  The 15 that went are the A1 rows fed by the twelve reads. (Stage 3's AST census counts 14 after,
  not 15: two internal calls, the mixin's and the list converter's, since the singular went.)
- **Files.** The ports are in 3 files, not 1: `base_protocols.py` (the nine search and temporal
  reads and `HierarchyOperations`), `domain_protocols.py` (the six activity protocols name their
  model in `HierarchyOperations[…]`) and `backend_operations_typing.py` (a table row). The
  adapter side is 3 mixins, not 4, plus `backends/activity_backends.py`, whose six classes name
  their model in `_HierarchyMixin[…]`.
- **One name, two reads.** The table above gave `get_hierarchy_raw` two definitions. The one in
  `_organizes_mixin.py` (on the PathStep and UserEntry backends) is a different read: ORGANIZES
  context over `:Entity` nodes of any type, with no caller and no port. Its rows are records
  (`ancestor` with its `depth`, `child`, `sibling`), which its `HierarchyContextRaw` annotation
  does not describe. It keeps its name, body and annotation, and is listed in A5.
  `HierarchyContextRaw` is now used by it alone. The shared reads answer a new TypedDict,
  `HierarchyContext[T]`, rather than a reused `HierarchyContextRaw`, because the organizes read's
  rows are not one class's models.
- **Names.** The twelve bare names were free on all 129 adapter classes (`get_hierarchy` is a
  service method, a different layer). The rename changed 128 mentions in 19 test files and the 15
  call sites. In `core/ports`, `_raw(` mentions went from 31 to 19: the row reads, and
  `get_steps_raw` / `list_steps_raw`, which already answer models (§ above).
- **Strictness, probed (D8.1).** Each of the 25 types with a DTO, read through both paths, with
  every model field once absent and once holding one wrong value of its kind: a census of fields,
  not of values. 127 disagreements, each "the DTO path reads, the mapper refuses", none the other
  way:
  - an absent `uid` (25) or `title` (25);
  - a bad value in a field the DTO does not carry: `embedding` (25), `embedding_updated_at` (25),
    `visibility` (12), `_substance_cache_timestamp` (3), `contributes_to_goal_uids` (2);
  - a bad value in a structured field the DTO carries and does not parse: `target_age_range` (3),
    `structured_learning_objectives` (3), `form_schema` (2), `scoring_rubric` (1), `form_data` (1).

  In a field the DTO carries and parses, both paths refused the probe's bad value. `./dev
  stored-value-census` on the live graph on the day: 33 labels, no unreadable value, no
  undeclared key.
- **An absent uid or title in a test seed.** The graph census reads the shared test graph after
  each integration test with the mapper's required-field rule, and fails an unmarked test that
  leaves a node without one. The tests marked to leave one are the census's own tests
  (`test_graph_census_control.py`, `test_stored_value_census.py`), which call no moved read; the
  other markers' reasons each name a bad value. Two things it does not see: a
  node written and deleted inside one test, and a test on its own container
  (`test_graph_data_version_guard.py`, which calls no read). A string search of the raw-Cypher
  `CREATE` / `MERGE` in `tests/` finds 90 statements with no `title` literal; most pass the title
  as a parameter, so it does not stand alone.
- **A failed read (D8.4).** Before, an unreadable node answered DATABASE (503 at the boundary) on
  `search`, `get_by_relationship`, `search_connected_to`, `search_by_tags`,
  `search_array_field`, the three hierarchy reads and the Habits `get_active`, each wrapped in
  `with_error_handling`; SYSTEM (500) on the range read, which caught the refusal itself; and it
  raised out of `TimeQueryMixin`'s `get_upcoming`, `get_overdue` and `get_active`, which have no
  decorator, nor do the facades that delegate to them. After, all fifteen answer the backend's
  SYSTEM failure (`@safe_backend_operation`). The range read's own "Unreadable stored" log line
  went with its catch; the mapper still logs its structured "Unreadable stored value" line. The
  string was in no file under `monitoring/`, `docs/` or `tests/` (the StoredValueUnreadable alert
  reads the census gauge). The integration test pins two of the paths, a decorated read and an
  undecorated one: on `main` the first answered DATABASE and the second raised `ValueError`.
- **The other three changes, each pinned by a test that failed on `main`**
  (`tests/integration/test_shared_reads_return_models.py`): a search result carries `embedding`
  and its JSON answer does not; a Ku stored PRIVATE reads PRIVATE, where the DTO path gave PUBLIC;
  a Ku with a stray `visibility` fails the search as a SYSTEM `Result`, where the DTO path
  returned both Kus. Two more tests pass on both sides: the three reads A1 marks never reached
  (`search_array_field`, `get_overdue`, `TimeQueryMixin.get_active`) answer the user's entities
  through the service, and a stored `metadata` comes back parsed and frozen.
- **Size and time** (a testcontainer, 100 tasks of one user, each with a 1,024-float vector; 5
  warm-up calls, then 40 timed):

  | Read | Median before → after | p95 before → after | In memory, 100 results |
  |---|---|---|---|
  | `search` | 144.3 → 166.2 ms | 159.0 → 202.5 ms | 0.21 → 3.49 MB |
  | `get_user_items_in_range` | 145.9 → 165.0 ms | 174.8 → 181.8 ms | 0.21 → 3.49 MB |

  The wire did not change: both builders `RETURN n`, so the rows already carried the vector for
  all 100 before; the DTO dropped it. The added memory is the vectors as Python floats, about
  33 KB a result.
- **Entity-model services.** `ContentEnrichmentService` and the nine `UnifiedRelationshipService`s
  hold a backend whose class is `Entity`; none reaches a moved read today. If a caller were added,
  two things would differ from the DTO path: the results would be `Entity`, a narrower class than
  the domain model, and `get_by_relationship` would refuse a target of another type rather than
  read it as the domain's DTO.

### Stage 3's census

Measured on `main` at `f2e0b2ec9`.

- **Call sites.** 14 converter calls in `core/` before (the 11 A1 rows fed by the eleven domain
  reads, the rich context's, the mixin's and the list converter's) and 6 direct `DTO.from_dict`
  calls (A3). After: 1 converter call (the rich context's) and 1 `from_dict` (the Askesis step
  read, stage 4). `ConversionHelpersMixin._to_domain_models`, its `ConversionOperations`
  declaration and `to_domain_models` are deleted; `ConversionOperations` takes no type parameter.
- **The brief and this ledger, against the code.** The Askesis step read does not move: it reads
  the rich context's step map, not a backend read, so it moves with the rich context (stage 4;
  the stage table and A3 say so now). The Ku backend's `get_cited_resources` moved here, not in
  stage 8, because the resource chip has one input. `PsService.get_cited_resources` added
  `locator` to a copy of each map; the row carries it now.
- **Two reads narrowed, each tested red on `main`.** `get_recurring_events` matched every node
  holding a `recurrence_pattern` (`MATCH (e:Entity)`): on the live graph, 4 habits and 3 habit
  templates and no event. Read as events, a habit failed the read for its owner through both
  paths. It now matches `entity_type: 'event'`, as its siblings do. `get_principles_by_category`
  matched `p.category`, a key no principle stores, so the category fallback of
  `get_related_principles` answered nothing; it now matches `principle_category`. Both related-
  principles reads now answer only the source principle's owner's principles: the traversal
  followed a `RELATED_TO` edge to another user's principle, and the category read matched every
  user's. `get_related_principles` answers a failed traversal as the failure; before, the
  category read stood in for it.
- **Failure category (D8.4), each pinned by a test that failed on `main`.** Before, a node the
  read could not read answered:
  - DATABASE (503 at the boundary) on `get_pending`, `get_needing_decision`, `get_in_range`,
    `get_recurring`, `get_conflicting`, the Habits `get_prioritized`, the Principles
    `get_overdue`, `get_needing_review` and `get_related_principles`, and
    `get_user_assigned_tasks` (each wrapped in `with_error_handling(error_type="database")`);
  - VALIDATION (400) on `list_exercise_entries` (`with_error_handling`, its default category);
  - an exception out of the service on the Principles `get_upcoming` and the three report reads
    (`get_for_user`, `latest_for_period` / `find_by_period`, `get_history`), which have no
    decorator;
  - on the two sharing reads, an exception for a bad value in a field `EntityDTO` parses, and the
    entity read with its default for one it does not carry (`visibility`);
  - nothing on the two cited-resources pages, which received maps and rendered what was stored;
    Askesis left the one Resource out and cited the rest.

  After, every one answers the backend's SYSTEM failure (`@safe_backend_operation` on each of the
  nineteen backend reads; a failed `Result` passes through `with_error_handling` unchanged).
  `tests/unit/adapters/test_mapper_readers_answer_a_result.py` names eighteen of the nineteen if
  their decorator is removed. It misses the Ku backend's `get_cited_resources`, whose mapper call
  is in a helper imported from `_knowledge_context_mixin.py` (the census reads helpers in a
  method's own file only); the integration test holds that read.
- **Which doors show a failed read, and how.** Shown as an error: `/profile/shared` and its list
  fragment (the load-failed banner), the Share panel fragment and the share and unshare API (each
  propagates the failure). Shown as the empty state: the groups hub's shared-entries preview and
  `/groups/{uid}`, which render a failed read as no entries, and the staged privacy summary
  (`get_privacy_summary`, no route), which lists no shares. The PathStep and Ku pages render
  without their resources section, as they did for a failed read before.
- **A behaviour that changed on a live door.** One Resource the mapper refuses fails the
  cited-resources read: the PathStep and Ku pages show no resources, and Askesis cites nothing for
  that bundle, where before the pages rendered the stored values and Askesis left the one out.
  Guidance is still answered (`tests/unit/test_askesis_bundle_stored_shape.py`). The live graph
  holds 16 `CITES_RESOURCE` edges (10 from path steps, 6 from Kus, none with a `locator`) and no
  Resource the mapper refuses.
- **Parity (a pytest probe over a testcontainer: each moved type stored with every field
  populated, read through both paths).** The DTO path dropped `embedding`, `embedding_model` and
  `embedding_updated_at` on all eight types (Choice, Event, Habit, Principle, Task, UserEntry,
  ActivityReport, Resource) and read `visibility` as its default on Resource. Through the sharing
  reads, `EntityDTO` read `tags` as a list and `metadata` as a dict; the model holds a tuple and a
  `mappingproxy`. No field read differently otherwise. The cards read `title`, `description`,
  `uid` and `entity_type`, which hold the same values.
- **The live graph** (read-only, on the day): `./dev stored-value-census` found no unreadable
  value and no undeclared key in 33 labels; every stored `embedding` on the 13 labels holding one
  is a list of 1,024 floats. 4 user entries and 1 revised exercise are share targets.
- **A locator stored as a number.** Edge ingestion stores an unquoted `locator: 42` as a number.
  The typed row reads it as its text, `"42"`, as the chip showed it before; a strict string read
  would have failed the whole citation list.
- **Tests.** `tests/integration/test_domain_reads_return_models.py` (17 tests; 16 red on `main`,
  and the numeric-locator test red before the row read a number as text):
  every moved read answers models through the service the app calls, with the vector, the node's
  `visibility` and a parsed, frozen `metadata`; a refused node fails each kind of read as SYSTEM.
  Unit fakes of the moved reads hand models; the sharing and report assembly tests read through
  the real backend over a stubbed query.

### Stage 4's census

Measured on `main` at `67c13e5ae`.

- **Call sites.** Before: one converter call in `core/` (`user/rich_context.py:73`,
  `rich_entity_to_model`) and one direct `DTO.from_dict` (`askesis/context_retriever.py:726`,
  `PathStepDTO`). After: none in `core/`, `adapters/`, `ui/` or `services_bootstrap/`; the one
  left in a first-party tree is the demo's `TaskDTO.from_dict` (stage 6).
  `core/utils/dto_converters.py` is deleted, with `get_model_from_rich_context`, the step-building
  `_build_path_step` and the hand parsers its readers needed.
- **Nine kinds.** The statements hand a node map in nine places, each a `properties(n)` in
  `user_context_queries.py`: the six activity kinds' `entity`, the knowledge rows' `ku`, the
  learning paths' `path` and the path steps' `step`. `read_rich_context_nodes`
  (`adapters/persistence/neo4j/rich_context_reader.py`) reads each once, in place, after the
  merge, so `entities_rich["learning_paths"]` and `["path_steps"]` hold the same objects as
  `enrolled_paths_rich` and `active_path_steps_rich`, and the `ku` window lists the knowledge rows'
  models. No statement's text changed. `EntitiesRich` (a TypedDict with the nine literal keys) and
  `RichEntityItem[T]` type the field, so `entities_rich.get("tasks", [])` is a list of `Task`
  items; the PR adds no cast and no `# type: ignore` (two went from the deleted readers).
- **Readers.** A key census (each string-literal read of a rich node map, checked against the
  model field's shape) listed 92 reads in 11 files, beside 230 that read the same on a model; a
  recorder that wrapped the node maps over the unit suite found 39 reading lines. 29 `core/`
  files changed, `dto_converters.py` deleted among them. Four readers parsed a stored string by hand and are typed reads now:
  `_alignment_trend` and `_alignment_level_to_score` in the principles planner read the
  principle's `alignment_history` and `current_alignment`; the progress report's
  `_progress_history` and `_alignment_history` are deleted, and it reads the goal's
  `progress_history` (through `goals/progress_history.py`'s `progress_entries`) and the
  principle's `alignment_history`. Their tests seed real history
  (`tests/unit/services/test_principle_attention_reads_history.py`, which gives the same four
  answers on `main` when fed main's stored map, and the report's counter tests), and the door
  probe below seeds goal progress and principle assessments through the app's own doors.
- **A node the mapper refuses** is in no list, and the build succeeds. It is named once in
  `UserContext.unread_rich_nodes` (`UnreadRichNode`, declared in `core/ports/query_types.py`:
  kind, uid, title, the refusal's words, its place in its list), with the mapper's ERROR line. A
  node whose uid is the empty string is refused there too ("has no uid"): the mapper reads `""` as a
  uid, and main's readers skipped any item with a falsy uid. The tasks and goals planners pass over
  an active uid only when it is named there; one missing for any other reason still fails the call
  (`tests/unit/services/test_planners_pass_over_unread_nodes.py`). Askesis names a passed-over
  step ranked ahead of its choice with the same sentence as before, fed by the unit fixture and by
  a real refusal in `tests/integration/test_rich_context_holds_models.py`. The admin snapshot lists
  each unread node under `unread_nodes` (kind, uid, title, reason). No learner-facing door gains a
  notice. The refused node's row is not read either, so a dependency read off it is absent. A
  node whose stored `entity_type` reads, by the mapper's own rule, as another type (a `:Task`
  holding `'goal'`, which the model refuses at construction) is refused the same way (live:
  none). The principles planner passes over an unread principle in attention, today's
  principles and practice opportunities, and the snapshot lists only the unread nodes of the
  domains it was asked for, its knowledge domain counting no unread Ku
  (`tests/unit/services/test_principles_planner_passes_over_unread.py`).
  `_build_path_step`'s per-step safety net went with the function: a defect in the mapper (not a
  refusal) fails `execute_mega_query` as DATABASE (`with_error_handling(error_type="database")`),
  as every other mapper read fails.
- **Which doors showed an unreadable node before, and list nothing after.** Measured with a door
  probe (a testcontainer, one learner per scenario seeded through the app's HTTP doors and the
  content vault, 48 doors: the Insights cards, `/today`, `/insights`, the context API routes, the
  sidebar badges, the personal header, the Ku and PathStep fragments, Askesis, the admin snapshot
  and the progress report's content and prompt). With an active task stored with
  `priority='urgent-ish'` or `status='pondering'`, `main` showed it raw: the admin snapshot (its
  `status: "pondering"`), Askesis `get_learning_context`, the progress report's content and LLM
  prompt (`Write one feeling down [pondering]`), `rich_entity_titles` and the Askesis entity
  extractor's title match. Its dependency was read too: `/api/context/dashboard` `blocked_count`,
  `/api/context/health` and `/api/context/analysis` `blocked_items_count`, and
  `/api/context/prediction/future-state` counted it as blocked (1), and the `/api/sidebar/badges`
  tasks badge was "warning". After, none of them lists it: the counts are 0, the badge is
  "healthy", and the admin snapshot names it under `unread_nodes`. With a step in progress stored
  with `learning_level='expert-ish'`, `main` listed it in the snapshot's path steps, the progress
  report's `ls_details` and the entity extractor; after, those list nothing and the snapshot names
  it. Askesis refused it on both sides. A step stored with `status='stalled'` is left out by the
  statement itself on both sides. Held by
  `test_a_refused_tasks_dependency_is_not_read_so_nothing_counts_it_blocked` and the file's other
  tests.
- **The model's defaults, each a visible change ruled acceptable.**
  - (i) A Ku with no stored `domain` reads as `knowledge`, as every backend read of a Ku already
    answers. Live: 121 of 121 Kus store no `domain`. The report line `- Breath Awareness: 90%`
    reads `- Breath Awareness (knowledge): 90%`, and the snapshot's `"domain": ""` reads
    `"knowledge"`.
  - (ii) The `ku` window lists only Kus the knowledge statement read. The one `VIEWED` writer
    (`_learning_state_mixin.py:144`) writes onto a PathStep, which `main` listed as `{"uid": uid}`.
    The report stops counting a viewed step as a KU in progress (`KUs in progress: 1` reads `0`) and
    its untitled line `- : 0%` goes. An in-progress Ku that is not counted is a separate find.
  - (iv) An absent `created_at` or `updated_at` reads as the model's default, now. Live: no
    activity node lacks either. In the unit seeds, 45 of the 63 rows in
    `test_progress_report_generator.py` lacked `created_at` and 61 lacked `updated_at`; the seeds
    now carry both, as do the other report tests' (one stored map per row, read through the
    reader).
  - (v) A step in progress with no stored `estimated_time_minutes` reads as the model's 15 in the
    daily plan and the next-step time, where the two readers used 30 and 60. The PathStep page and
    a backend `get` of the same step answer 15 on both sides, so the plan now agrees with the page.
    Live: 4 of 25 PathSteps lack the field, 0 of the 2 in progress. The learn-next card's `~60 min`
    reads `~15 min`.
  - Also read as defaults, shown on no door the probe reached: a PathStep's absent `status` as
    `draft` (live: none absent), a Ku's absent `status` as `completed` (live: 121 of 121 absent), a
    Goal's absent `progress_percentage` as `0.0` (live: none absent).
- **D8's four.** Strictness: as above, a refused node is left out and named, not a failed build
  (ADR-092 D8.1, corrected). Vectors: the node maps already carried `embedding` (`properties(n)`),
  and the models keep it. `visibility` is read from the node. A failed build is a `Result`.
- **Size and time** (a testcontainer: 100 tasks, 20 goals, 20 habits, 30 events, 10 principles,
  10 choices, 50 Kus each with a 1,024-float vector, 3 paths, 10 steps in progress; 40 timed
  builds after warm-up): median 113.96 → 133.11 ms, p95 148.86 → 165.35 ms; the built context
  2,785,575 → 2,588,478 bytes in memory (the models are smaller than the maps they replace).
- **The live graph** (read-only, on the day): `./dev stored-value-census` found no unreadable
  value in 33 labels; no `:Entity` node has an empty uid; no activity node lacks `created_at` or
  `updated_at`; none of the 53 numeric model fields of the nine kinds holds a stored value that is
  not a number.
- **Tests.** Red on `main`, green after: `tests/integration/test_rich_context_holds_models.py`
  (7 of its 8; the Askesis sentence passes on both),
  `tests/unit/services/user/test_ku_window_lists_only_kus.py` (3 of 4; the mastered-Ku case passes
  on both), and by absence on `main` (the reader, the type or the field did not exist):
  `tests/unit/adapters/test_rich_context_reader.py`,
  `tests/unit/services/test_planners_pass_over_unread_nodes.py`, the new tests in
  `test_askesis_bundle_stored_shape.py`, `test_activity_report_service.py` and
  `test_rich_context_statement_merge.py`. Red on the PR's first head, green after review:
  `test_principles_planner_passes_over_unread.py` (4 of 5), the misfiled-type reader test and the
  snapshot's domain filter; on its second head, the stored-alias reader test, the snapshot's
  unread Ku and an event whose end time carries an offset (`test_hub_method_three_answers.py`;
  the mapper reads it as an aware time, which `_is_still_ahead` now places on its instant).
  Twenty-four mutation controls (fifteen of the source, nine of the test data) each turned a
  test red.
- **The mapper checks a scalar's kind** (filed from stage 1, closed by #1841 between stages 4 and
  5). A plain field reads only a value of its kind: `str` (and a `NewType` over it) only text,
  `int` an int that is not a bool (no float, `15.0` included), `float` an int or a float that is
  not a bool, kept as stored (an int stays an int), `bool` only a bool; the items of a `tuple`,
  `list` or `set` of a plain kind the same, and a `dict` item only a mapping. The refusal names
  both in words: `'duration_minutes' holds '45', which that field cannot read (it holds text,
  not a whole number)`. The rule is in the mapper's one per-field read, so the writers, the
  vault doors, the stored-value census, the poller and the integration graph census gain it
  from there. Before it, the content-vault and personal-vault syncs stored a quoted number as a
  string (a step's `estimated_time_minutes: "30"`, a task's `duration_minutes: "45"`, a goal's
  `progress_percentage: "40"`), `to_neo4j_node` and `to_neo4j_patch` refused none of them, and a
  task file whose `tags` mixed a number with text failed its whole personal-vault batch at
  Neo4j. Both stage-4 regressions are closed: `GET /insights/hub/learn-next` answers for a step
  in progress whose minutes are stored as text, and a rich node storing a number in `content`
  is left out and named, not a failed build
  (`tests/integration/test_a_stored_wrong_kind_scalar_is_refused.py`); the vault doors refuse
  the one file (`tests/integration/test_vault_refuses_a_wrong_kind_scalar.py`); the read and
  write rules per kind are `tests/unit/adapters/test_mapper_refuses_unreadable_values.py` and
  `test_write_gate_refuses_unstorable_values.py`. On the live graph (read-only, on the day) no
  value of 3,823 in 33 labels, nor any of 1,777 list items, is outside its kind; one `int` sits
  in a `float` field (`GoalTemplate.target_value`) and reads as before. What the rule does not
  reach:
  - **The goal statements' division.** `user_context_queries.py` divides
    `coalesce(goal.progress_percentage, 0.0) / 100.0` in Cypher, so a goal node holding its
    progress as text, stored before #1841 or by raw Cypher, still fails its owner's rich context
    as DATABASE; the stored-value census and the poller name such a node.
  - **Raw-Cypher SETs of plain node fields**, outside the mapper, each writing a parameter,
    another node's value or a literal of the field's kind: `_adaptive_mixin.py`
    (`times_practiced_in_events`), `_user_entry_lifecycle_mixin.py` (`turn_in_exercise_uid`,
    `turn_in_exercise_title`, `turn_in_revision`, `title`), `exercise_backends.py` (the revised
    exercise's `uid`, `revision_number`, `submission_uid`, `student_uid`, `title`),
    `collab_backends.py` (the default group's `name`, `description`, `is_active`),
    `misc_backends.py` (`annotation_mode`, `user_annotation`, `user_revision`), `user_backend.py`
    (`is_active`, `display_name`, `password_hash`, and `is_valid` on the account's sessions),
    `session_backend.py` (`is_valid`, `password_hash`), `lifepath_backend.py`
    (`vision_statement`) and `embeddings_backend.py` (`embedding_model`).

### Stage 5's census

Measured on `main` at `c9e9e8a01`.

- **Sites.** Before: 19 DTO constructions (nine `TaskDTO.create_task` in `goal_task_generator.py`,
  seven `EventDTO(...)` in `habit_event_scheduler.py`, three `EventDTO.create_event` in
  `events/_orchestration_mixin.py`, `events/_scheduling_mixin.py` and
  `events/events_habit_integration_service.py`), 3 `to_dto()` (the two generators' create paths),
  7 `from_dto` (each of those sites, `habit_event_scheduler.py` twice, and the one stage 1 left in
  `user/user_context_service.py`), and 32 writes onto a built DTO: 18 attribute assignments (7 in
  the task generator, 9 in the scheduler, the 2 in the event mixins) and 14 `metadata` item writes
  (11 and 3). The census by AST over `core`, `adapters`, `ui`, `services_bootstrap` and `scripts`
  found no other `TaskDTO` or `EventDTO` construction outside `core/models` but the demo's.
  After: none. Each site builds its `Task` or `Event` once, with `uid=UIDGenerator.generate_random_uid(…)`
  and every field and `metadata` item it sets as a constructor argument; a changed copy is
  `dataclasses.replace` (the scheduler's re-timing, the generators' link fields). Outside
  `core/models` and `tests/`, `TaskDTO` and `EventDTO` are named only as the two domain configs'
  `dto_class`, in examples of a domain config (`DomainConfig`'s docstrings, the mixins README) and
  in the demo (stage 6).
- **Source files: 9, not 6.** The six, plus `core/ports/service_protocols.py` (the two generator
  ports answered DTOs), `user/user_context_service.py` (its `Task.from_dto` goes; it passes the
  generator's tasks through) and `core/models/task/task.py`: `get_task_urgency` took
  `Task | TaskDTO` for the generator, and takes `Task`. **Test files: 7**: the two create-door unit
  tests, the scheduling-strategy test (its event is an `Event`, which the re-timing cannot assign
  to), the urgency-order test (its DTO cases go), the data-flow walkthrough's doc test (its
  section says where `TaskDTO` is named), and a rename in two integration tests.
- **What each site hands its door, and answers.** A harness, run on both trees with the clock
  frozen and uids from a counter, drove all 19 sites through 33 scenarios with fake doors that
  answer what the real doors answer (the mapper's read of the node they would write, after the
  Task door's creation rule), and compared every model each site handed its door and every item
  each method answered, field by field with each value's type: 4,314 door fields and 8,147
  answered fields, no difference. With real uids each of the 271 has the `{prefix}_{16 hex}`
  shape. `to_neo4j_node` refused none on either tree, so no site handed a door a value of the wrong
  kind. Four source mutations and three of the harness each turned it red.
- **What the round trip did that a build does not.** `from_dto` turned `tags` and
  `attendee_emails` from lists into tuples (a build passes tuples; the context-aware create door
  passes `tuple(request.tags)`), and gave the fields a DTO lacks their model defaults. Freezing
  `metadata` is `Entity.__post_init__`, on both paths. None of the four in [§ What changes when a
  read moves](#what-changes-when-a-read-moves) reaches a build: the doors wrote a model and read
  it back on both trees, the answered model's `embedding` is empty and left out of JSON, and the
  Task and Event DTOs carried `visibility`.
- **The six routes' JSON.** Measured over a real graph on both trees (a seeded goal with
  milestones, required knowledge and a supporting habit; a habit with an evening slot; one with
  none): the same statuses, item counts, titles, priorities, dates, times and stored edges. Each
  item gains three keys, `contributes_to_goal_uid: null`, `contributes_to_goal_uids: []` and
  `reinforces_habit_uid: null`: the model's create-input fields, which a model read back from the
  graph holds at their defaults, so an auto-created item answers them empty although its edges
  exist. No key is removed, no value at a shared key changes, and `embedding*` is on neither side
  (`jsonable_content` leaves it out of a model). `POST /api/context/goal/tasks`, which already
  answered `Task`, answers the same JSON.

### Stage 6's census

Measured on `main` at `a09c87d52`. The stage's review split it in two. 6a takes the tier's names
out of production, and out of every test that does not test the tier itself. 6b deletes the tier
([§ What 6b deletes, and where each rule goes](#what-6b-deletes-and-where-each-rule-goes)).

- **Sites.** An AST census of every `.py` file looked for a name, attribute, import, definition,
  argument or keyword that names one of these:
  - one of the 28 entity DTO classes, or the `KnowledgeUnitDTO` alias;
  - `dto_class` or `_dto_class`;
  - `DTOProtocol`, `ConversionHelpersMixin` or `ConversionOperations`.

  | | Before | After |
  |---|---|---|
  | Production files, outside `tests/` and `core/models/` | 34 | 0 |
  | Files under `core/models/` naming anything but an entity DTO | 4 | 0 |
  | Test files | 65 | 33 |

  The four under `core/models/` were `calendar_optimization.py`'s alias,
  `relationship_registry.py`'s 16 `dto_class` entries, and `DTOProtocol` in two files under
  `protocols/`. The 33 test files left are on 6b's list, with five more the census cannot see. The census leaves out `dto_helpers.py`, where
  `dto_class` is `domain_to_dto`'s own name for the class it builds, not the config field.
- **Docstrings and comments.** The census does not see them, so they were read by grep for the
  word.
  - The production comments and docstrings that described the DTO path as live, or as the
    alternative to what the code does, were corrected; the ones that told the history of a fix
    now state what the code does.
  - The comments 6b's deletions make wrong are in its list.
  - The docs and skills are stage 9's
    ([§ For stage 9](#for-stage-9-what-must-find-a-home-before-the-three-tier-doc-is-deleted)).
- **No service answers anything new.** Every refusal that went refused a service with no
  `dto_class` or no `model_class`.
  - On `main` each of the 46 `BaseService` subclasses had both. 45 had them through a
    `DomainConfig`. `UnifiedRelationshipService` had them from its relationship config, and each
    of the 16 relationship configs named both.
  - On the head each subclass has its model class.
  - So no configured service could be refused by the 9 `_ensure_configured_for_search` calls, the
    3 `_ensure_conversion_classes` calls or `TimeQueryMixin`'s 4 refusals.
  - `LearningAlignmentBridge` keeps its refusal of a service with no `model_class`.
- **The owner check.** `_validate_required_user_uid` moved into `CrudOperationsMixin`
  byte-for-byte. Its two tests in `test_base_service.py` are unchanged and pass. Its six callers
  are the Activity create paths.
- **The fixtures.** Seventeen test files built a model through its DTO, or handed a DTO where the
  backend hands a model: 14 unit files and 3 integration files. They now build the model, and
  pass a tuple wherever `_from_dto` turned a list into one.
  - **Unit fixtures, checked on `main`'s source.** Every fixture that converted was built both
    ways, and every field was compared.
    - The 19 nested `Model.from_dto(ModelDTO(…))` calls, rewritten by script: 106 executed calls
      of 40 to 51 fields each. No field differed except clock reads less than a second apart.
    - The two-statement helpers of the habit and principle search tests: 23 calls.
    - The task core service's fixture shapes: 29 checks.
    - The task-service, habit and dependency-scheduling helpers, and the bare principle: 10
      builds.
    - One difference was found. `Habit.success_rate` is a projection that is never stored, so a
      habit read back through its DTO had none. The completion test's stored habit now says so
      (`replace(…, success_rate=None)`).
  - **Unit fakes that lied about the type.** In three files a DTO stood in for the model the
    backend answers: `test_ku_graph_service.py`, `test_ku_semantic_service.py` and
    `test_calendar_optimization_service.py`. They hand the model, which found the bug below.
  - **Integration fixtures, compared as stored nodes.** Each test handed its DTO to
    `backend.create`. 12 builds were compared as the node `to_neo4j_node` writes.
    - The model stores every property the DTO stored, with the same value.
    - It also stores the fields the DTO lacked. For Goal, Task and Event these are only null
      embedding keys, which Neo4j does not store.
    - For a LearningPath or PathStep the model also stores `visibility`. Where a `CurriculumDTO`
      stood for a PathStep, it also stores `mastery_threshold` and the empty list fields.
    - So the rewritten fixtures store what the app's own model path stores.
- **One staged bug, found by the honest fakes.** `PsGraphService.get_prerequisite_chain`
  (`PLANNED_METHODS`) put each step through `dataclasses.asdict`. That deep-copies, and a frozen
  model holds its `metadata` as a `mappingproxy`, which cannot be copied. So every chain with a
  step in it answered a database error; the old fake hid this by handing DTOs. Each step is now a
  shallow mapping of its fields. The test is red on `main`'s source ("cannot pickle
  'mappingproxy' object") and green on the head.
- **What still names a DTO after 6a.**
  - `core/models`, the tier itself.
  - The 33 test files.
  - The non-entity DTOs that stage 7 owns, and `InvoiceDTO` (D7).
  - The comments in 6b's list.
  - The docs and skills that § For stage 9 names.

### Stage 6b's census

Measured on `main` at `b212969f1` and on the head.

- **Sites.** An AST census of every `.py` file (the recipe in
  [§ How to re-run the probes](#how-to-re-run-the-probes), with 6b's name set):

  | | `main` | Head |
  |---|---|---|
  | Files naming the tier, its helpers or its protocols (production / test) | 102 (66 / 36) | 0 |
  | Files defining or calling an entity's `from_dto` / `to_dto` (production / test) | 58 (32 / 26) | 0 |
  | Files passing a deleted `dto_from_dict` / `dto_to_dict` parameter | 30 | 0 |

  The 36 test files are 6a's 33 and three that name a deleted helper rather than a DTO:
  `test_offset_helpers.py`, `test_activity_template_vault_door.py` (`jsonable_to_offset`) and
  `test_dto_date_write_normalization.py` (`convert_dates_to_iso`). The non-entity models' pairs,
  `InvoiceDTO` and the nine stage-7 DTOs are outside the count.
- **What the census corrected in this ledger.**
  - `Interaction.from_interaction_dto` existed, had no caller, and was not listed. It went with
    the pair.
  - `declared_types.read_as` and `record_fields`, with their seven helpers, were read only by
    `Entity._from_dto` and by tests. They went with it. `declared_types.py` keeps `field_types`
    and `without_none` (the mapper's) and `plain_data_fields` / `copy_plain_data`
    (`Entity.__post_init__`'s).
  - `templates/offset_helpers.py`'s `offset_to_jsonable` / `jsonable_to_offset` were the
    template DTOs' readers. They went; the vault door's `authored_offset_to_jsonable` stays.
  - `dto_helpers.py` keeps what the stage-7 DTOs, `domain_to_dto` and
    `LifePathCoreService.parse_datetime_field` use. `dto_from_dict` keeps `enum_fields`,
    `date_fields`, `datetime_fields` and `dict_fields`; `dto_to_dict` keeps `enum_fields`.
  - The user-owned types are 13, as the rules table says.
- **The visibility fallback went.** A pytest plugin wrapping `Entity.__post_init__` recorded every
  construction with `visibility=None` over `tests/unit` (18,140 tests): two, both in the test that
  asserted the fallback. In production only `UserEntryService` passes `visibility`, never `None`,
  and the mapper reads a stored null as the class's default. That read is now held for all 25
  types.
- **The moved rules** are in `tests/unit/adapters/test_mapper_reads_every_type.py`: status,
  visibility, owner, `publication_state` and the sequence forms, for every type. Each was red
  under a mutation of its holder: the status default (18 cases), the owner given a default (26),
  the lone-object read (2), the two `publication_state` defaults (6 and 2), the user-owned
  visibility default (26). The other DTO cases became `from_neo4j_node` reads in the files that
  held them (alignment history, a turn-in's revision, `why_important`, `decision_context`,
  `completed_at`, `nous_subtopic`, `complexity`, the templates' offsets, forms, resources).
- **Where the mapper answers differently from the DTO** (measured; live reads were already the
  mapper's, so nothing a door stores or shows changed):
  - offset text that is not JSON is refused (the DTO read it as `None`);
  - an empty `form_data` is stored as null and reads back `None` (the DTO stored `"{}"`);
  - `EntryReport.subject_uid` is read from a read's projection and never stored (the DTO kept it
    through its own round trip).

### Stage 7's census

Measured on `main` at `41a3a3d00` and on the head.

- **Sites.** The AST walk of [§ How to re-run the probes](#how-to-re-run-the-probes) (stage 7's
  name set) found 71 file sections on `main` (50 production, 21 test) and none on the head. A
  string grep over every tracked `.py` file leaves one hit: a negative assertion in
  `tests/integration/routes/test_data_flow_walkthrough_doc.py` naming two deleted paths (stage 9).
  The kickoff's site table matched, but for three things it did not list:
  - `search_models.py` held only `SearchResultDTO`, so the module went whole, with its one-line
    mention in `adapters/persistence/neo4j/query/README.md`.
  - `enum_fields_for` had one production reader, `PrincipleReflectionDTO.from_dict`. It went;
    `ENUM_FIELD_TYPES` stays for ingestion.
  - `get_or_create_for_user` has no production caller (ruling 6's table said live; corrected).
- **What each class became.**
  - `HabitCompletionDTO`: the two writers in `HabitsCompletionService` build `HabitCompletion`
    with the same fields; `from_dto` dropped only `metadata`, which the model does not declare.
  - `AnalyticsSummaryDTO`: `generate_report` builds `AnalyticsSummary`. `dto_to_summary`'s title
    fallback could not fire (`_generate_title` always answers text), and the metrics it copied
    are built fresh for each report.
  - `AskesisDTO`, `AskesisCreateDTO`, `AskesisUpdateDTO` and `askesis_converters.py`:
    `Askesis.from_request` builds the model from `AskesisCreateRequest` (as `Task.from_request`
    does), and `update_askesis` takes its patch from the request with Pydantic's own
    `model_dump(include=…, exclude_none=True)` over the model's field names. The patch is the
    same as before for five requests, compared against `main`'s code in a detached worktree.
    The two creates now hand the backend the model, so the stored node carries `updated_at`
    (before, it was absent and every read took the read's own clock), stores the four empty
    maps as `[]` rather than null, and takes the model's UTC `created_at`. Every node reads back
    equal. Neither create has a door: `create_askesis` is staged, `get_or_create_for_user` has
    no caller.
  - `PrincipleReflectionDTO`, `UserDTO`, `UserPreferencesDTO`, `SearchResultDTO`: deleted; no
    production path built or read them.
  - `core/models/dto_helpers.py` is deleted. Its one reader outside the tier,
    `LifePathCoreService`'s two designation reads, keeps `parse_datetime_field` as a private
    function of its own module (four calls), for stage 8 to take with the row read.
- **Where each rule the tests held went.**
  - `test_dto_driver_temporals.py` is deleted. Its DTO censuses (every temporal and dict field on
    a DTO's parse list) die with the parse lists: the mapper reads both by the model's annotation
    (a driver temporal held through the doors in
    `tests/integration/routes/test_reads_convert_driver_temporals.py`, JSON text in
    `test_mapper_refuses_unreadable_values.py`). No live read went through a DTO's parse list.
    Its `parse_datetime_field` cases moved to the reader:
    `tests/unit/services/test_lifepath_designation_stamps.py` reads ISO text and a driver
    `DateTime` through `get_designation` and `designate_life_path`.
  - `test_converters_leave_inputs_alone.py` keeps its census of every `from_dict` (13 on the head,
    16 on `main`) and its `CurriculumContent` run; the half that named `dto_helpers`' in-place
    parsers, and the `UserDTO` and `HabitCompletionDTO` runs, went with them.
  - `test_enum_named_fields.py` keeps the rule over every `Entity` subclass; its two DTO halves
    (`from_dict` reads an enum field as the member, `to_dict` writes the value) went: the mapper
    reads and writes by annotation. Widening the walk to every class the mapper is handed was
    measured and not done: `InvoicePure`, `Transcription` and `UserProgress` use `status` (and
    `UserProgress` `entity_type`) for other vocabularies, and `PrincipleReflection`, the one class
    whose DTO the rule held, declares both its fields as the registered enums.
  - `parse_enum_field`'s cases now hold `read_enum_value`, the mapper's rule: through
    `from_neo4j_node` in `test_mapper_refuses_unreadable_values.py`, and directly in
    `test_search_visibility_scoping.py` § 6.
  - The Askesis converter tests became `test_askesis_settings_requests.py`: the model from a
    create request, the patch through `update_askesis` over a recording backend.
  - `UserDTO.from_dict` refused a stored zone name zoneinfo does not list. No live read went
    through it; the mapper reads `User` and `zone_for` reads such a name as no choice, with a
    warning. That rule dies with the DTO; the Settings door's refusal stays tested.
  - `dto_to_dict`'s case in `test_declared_types.py` and `enum_fields_for`'s two cases went with
    their functions.
- **Mutation controls.** Each moved test was red under a mutation of what it holds: the model
  keeping the request's raw mode (1 of 7), the patch taking every request field (1 of 7), the
  stamp read losing its text branch (2 of 4) and its driver branch (2 of 4), `read_enum_value`
  losing its any-casing branch (1 of 12).

### Stage 8's census

Measured on `main` at `b03b6825f`.

- **Method.** An AST walk over every public function under `adapters/persistence/neo4j` found
  each whose Cypher returns a bare variable, `properties(x)` or `x {.*}`, and followed its calls
  to see whether it reaches the mapper: 207 functions, 148 of them reaching no mapper. A second
  pass read each RETURN clause, and a string pass over the module-level query constants found
  only rows of named fields. Each candidate's consumers were then read.
- **Not a node's property map** (A5 named several; nothing to move):
  - `get_hierarchical_children_single` / `_two_level`: the child's uid and title, and the edge's
    `properties(r)` (staged).
  - `get_entries_for_path_step`: named fields; the service builds `PathStepSubmissionRow`.
  - `get_exchange_thread_raw`: named `{.uid, …}` projections, one of the report rows outside
    this stage.
  - `get_recent_activities`, `ExerciseBackend.get_required_knowledge_for_user` and
    `get_user_learning_state`: maps of named fields.
  - The three `_lp_intelligence_mixin` reads: they collect nodes inside the statement and
    return maps of named fields.
  - The two designation reads: named User and edge fields. They move anyway, to a typed row,
    so the service stops parsing the stamps.
  - Every edge's `properties(r)` (`get_relationships`, `get_relationship_metadata`, the
    lateral reads), and the conversation sessions, which `_node_to_session` already types.
- **Moved here (8a).** Each read's outcome, and whether a door reaches it:

  | Read | Outcome | Door |
  |---|---|---|
  | `KuBackend.search_by_alias` | `Ku` | none: `KuSearchService` ← `KuService` only |
  | `_SemanticMixin.query_foundational_knowledge` | `PathStep` | none: `PsGraphService` ← `PsService` |
  | `_UserEntryCrudMixin.search_entry_content` | `UserEntry` | staged (`PLANNED_METHODS`) |
  | `_SemanticMixin.query_relationships_by_type` | `LinkOfTypeRow` | `GET /api/path-steps/relationships` |
  | `_SemanticMixin.discover_semantic_bridges` | `SemanticBridgeRow` | none: its service method has no caller |
  | `_SemanticMixin.infer_transitive_relationships` | `TransitiveInferenceRow` | staged (`_PS_SEMANTIC_INFER`) |
  | `TemplateAttachmentBackend.list_for_pathstep` | `AttachedTemplateRow` (uid, title) | the teacher's templates panel |
  | `LifePathBackend.get_designation`, `designate_life_path` | `LifePathDesignationRow` | the life-path pages |
  | `CrossDomainBackend.find_cross_domain_connections` | the unread `properties` key leaves the row | none: `intelligence_queries.find_cross_domain_connections` has no caller |

  Each model read is under `safe_backend_operation`, so a node the mapper refuses fails the read
  as a SYSTEM `Result` (D8.1, D8.4); each carries the node's `embedding` (D8.2) and its stored
  `visibility` (D8.3; the test holds it for the Ku). The designation row reads each stamp as a
  `datetime` from ISO text or a driver `DateTime`, and refuses any other value; the service's
  `_parse_datetime_field` is deleted, and the two designation reads in the service propagate the
  backend's failure rather than relabel it as a database error.
- **Found by the census and fixed with the move.**
  - `query_foundational_knowledge` matched any knowledge type, so a Ku ranked by hub score took a
    place in the limit, and the service then read each uid again through `PsBackend.get`, which
    found no PathStep for it. The read now matches PathSteps, builds them in the adapter, and the
    second read is gone.
  - `discover_semantic_bridges` and `infer_relationships` raised `TypeError` in the service when a
    link stored no confidence (`None / 2.0`, `None >= float`). The read now supplies the value in
    Cypher, before it ranks and limits: a bridge whose links hold none is a combined 1.0
    (transferability 0.5, the value the service's `.get(…, 1.0)` meant), an inference 0.0, below
    any threshold.
  - `discover_semantic_bridges` checked publication but not ownership, so a user's Goal or Task
    linked to the same concept could be named; `infer_transitive_relationships` checked neither.
    Each read's projected nodes now compose `build_far_node_clause(…, "[]")` and
    `build_publication_clause`: published shared content only. The inference read is registered
    GATED in `scripts/publication_gate_registry.py` and measured by
    `test_publication_gate_output_invariant.py` on the fixture's draft chain.
- **Where the census differs from A5.** A5 named seven reads that are not property maps (above).
  It missed one that is: `_TraversalMixin.traverse(include_properties=True)`, whose
  `TraversalNodeRow.properties` is `properties(node)` for any node; its facade method,
  `RelationshipOperationsMixin.traverse`, has no production caller and no PLANNED entry.
- **Left for 8b** (8b's census corrects this list, and leaves the post-write read for 8c, the
  forms reads for 8d and the search hub for 8e: [§ Stage 8b's census](#stage-8bs-census)).
  - `VectorSearchBackend.query_vector_index` and `query_fulltext_index`: nodes of several types,
    handed with a score through the vector search service's internal readers.
  - `faceted_search_raw`: the search hub's rows, which carry `_domain`, `_graph_context` and
    `_row_facts` to `SearchRouter`.
  - The forms `get_submissions_for_template` and `list_by_user` (the `# type: ignore[override]`
    "raw-props variant"): the teacher's forms page and `form_submissions_api.py` read them, and
    the page parses `form_data` by hand; moving them changes the API's JSON.
  - `read_entity_fields`: a projection of named fields keyed by uid, read by the lenient
    `_as_int` / `_as_date` / `_as_datetime` in `status_transitions.py`; its row needs a rule and
    a measurement of the `actual_minutes` values the graph holds.
  - `traverse(include_properties=True)` (above).
  - With no caller: `get_batch_cross_domain_context` (declared on the base port) and
    `_OrganizesMixin.get_hierarchy_raw` (no port).
  - The nodes that are not entities: the four `insight_backend` reads, the two ingestion history
    reads, `conversation_backend.get_turns`, `neo4j_content_adapter.get_chunks`.
- **Tests.** `tests/integration/test_curriculum_and_designation_reads_answer_models_or_rows.py`
  holds each moved read against a real graph, through the service where there is one. Nine of
  its ten tests were red against `main`'s code in a detached worktree (each imported module's
  `__file__` printed in the same run). The tenth holds the links-of-one-reading row, whose output
  did not change; it was red under a mutation that read the strength column from the
  confidence. The bridge and inference tests also hold the scope and the ranking under a limit of
  one, each red under a mutation (the scope clauses removed; each read ordered by its raw value
  again). `tests/unit/services/test_lifepath_designation_stamps.py` drives the real
  `LifePathBackend` over a stand-in driver: its refusal test is red on `main`, and each stamp
  case was red when its branch of the reader was removed (2 of 5 each).

### Stage 8b's census

Measured on `main` at `10081e07e`.

- **Method.** The same AST walk as stage 8's, over `adapters/persistence/neo4j`: 115 public
  functions whose Cypher returns a bare variable, `properties(x)` or `x {.*}`, 74 of them reaching
  no mapper; each was read by hand, most return named fields or a `WITH` variable. The walk does
  not see a `YIELD node` (the two index reads), an f-string `RETURN` (`faceted_search_raw`) or a
  `properties()` inside `WITH` (`traverse`); those were read from [§ Stage 8's census](#stage-8s-census).
  A read of the live graph (read access only) measured the Task fields the post-write read hands
  on: `actual_minutes` is stored on none of the 75 tasks; `completion_date` and `due_date` are
  strings where present. `./dev stored-value-census` read every stored node as its class.
- **Where it differs from stage 8's census and from A5.**
  - Missed by both: `_SemanticMixin.find_prerequisite_chain`, staged (`_PS_PREREQUISITE_ANALYSIS`),
    which handed the gap analysis each chain end as a node; the service read each uid again
    through `PsBackend.get`, which reads a Ku as nothing.
  - Not a property map: `conversation_backend.get_turns` and the session reads project named
    fields (`t {.turn_id, .session_id, …}`) and `_turn_record` / `_session_record` type the stamps
    in the adapter; `core/` only constructs the dataclass. Stage 8a's ruling on sessions holds.
  - Not this stage's: `neo4j_content_adapter.get_chunks` is staged (its docstring, ruled
    2026-07-02), has no port and no reader in `core/`, and `ContentChunk` is not the stored chunk
    node's model (the node stores no `parent_uid`, `context_before/after` or `heading`). Its first
    caller chooses its row.
  - The second `get_history` the kickoff named (`backends/misc_backends.py`) is the ActivityReport
    history read, a model since stage 3.
- **The rule reaches the nodes that are not entities** (ADR-092 D6). Insights and ingestion
  history are built in the adapter as their `core/` classes; conversation turns already were;
  content chunks have no reader.
- **Moved or deleted here (8b).**

  | Read | Outcome | Door |
  |---|---|---|
  | `_SemanticMixin.find_prerequisite_chain` | each end as its model (`PathStep` or `Ku`); the gap analysis keeps the steps and reads none again | staged (`_PS_PREREQUISITE_ANALYSIS`) |
  | `InsightBackend.get`, `get_active_insights`, `get_insights_for_entity`, `get_insight_history` | `PersistedInsight` (`get`: or None); `_insight_from_node` moves into the adapter, and an insight it cannot read fails the read as a `Result` | the insights pages and routes |
  | `IngestionBackend.get_history`, `get_history_entry` | `IngestionHistoryEntry` (moved to `core/ingestion/ingestion_types.py`), each stamp a `datetime`; `get_history_entry` answers None for no operation | none: `IngestionHistoryService` is built only by tests |
  | `traverse(include_properties=True)` | the parameter and its `properties(node)` branch are deleted; a row is uid, labels and depth | none: the facade method has no production caller |
  | `_TraversalMixin.get_batch_cross_domain_context` | deleted, with its port declaration | none |
  | `_OrganizesMixin.get_hierarchy_raw` | deleted, with `HierarchyContextRaw` | none |

- **Why each deletion.** Each was tried against keep-future-capabilities: staged by default,
  retired only on evidence. `get_batch_cross_domain_context`'s one caller went in #208 (the
  dynamic-dispatch surface deleted as dead), the rich context and `get_domain_context_raw` carry
  the same links on live paths, and its Cypher used the retired `|:` syntax. `get_hierarchy_raw`
  never had a caller or a port; `get_organized_children` and `find_organizers` are the live,
  type-scoped ORGANIZES reads, and it was unscoped (it could name another user's entries as
  siblings). `include_properties=True` handed `core/` the property map of any node a pattern
  reached, a User's included; its facade has no production caller and no PLANNED entry, and the
  uid, labels and depth plus each domain backend's `get_many` are the live means.
- **What changes (D8).**
  - An ingestion history entry's stamps are `datetime`s, where the service handed on the stored
    ISO string in a field typed `datetime`.
  - An insight the reads cannot build (a stored `impact` no `InsightImpact` names) fails the
    backend read as a SYSTEM `Result`; the store answers it as the database failure it answered
    when it caught the conversion itself, and its four conversion `except` clauses are deleted
    (Codex round 3).
  - Nothing a door stores or a page shows changes.
- **Tests.** `tests/integration/test_remaining_reads_answer_models.py` holds each moved read against
  a real graph. Its first four tests were red against `main`'s code in a detached worktree (each
  imported module's `__file__` printed in the same run; the test's one import moved to `main`'s
  location for the run); the fifth, an unreadable insight, was red with the four reads'
  `safe_backend_operation` removed.
  `tests/integration/test_vault_door_status_transitions.py` gains a case that holds `main`'s
  reading of a bare-day `completed_at` through the door, for 8c to keep.
- **Left for 8c: the vault door's post-write read.** #1849 first moved it, as
  `read_entities(entity_type, uids)` answering each entity as its model, and two Codex rounds each
  found a case the model read loses; the PR then kept `main`'s read. What the two rounds
  measured, and 8c's table must answer:
  - A moment stamp (`completed_at`: Event, Habit, Choice) authored as a calendar day is stored as
    that bare day, quoted or not; `main` reads it as the day's first instant in the owner's zone,
    the mapper as the stored clock's midnight. Measured through the door, on `main` and on the
    model read, for a Vancouver owner: March 4 08:00 UTC and completion date March 4, against
    March 4 00:00 and March 3.
  - The model reads an absent `status` as the type's default (a Goal's DRAFT), where `main` reads
    it as no status and announces no reopen.
  - The read follows the upsert, so another writer can change the node between the two: an app
    edit of the stamp, a goal archived or completed, a second sync erasing the status. Two files
    can also share a uid in one batch. The file and the read-back can disagree.
  - Codex's round-2 suggestion: a typed row built in the adapter that keeps whether a status is
    stored and whether a stamp is a bare day.
- **Left for 8d and 8e.** The forms reads moved in 8d ([§ Stage 8d's census](#stage-8ds-census));
  the search hub is 8e. The search hub: `VectorSearchBackend.query_vector_index` and
  `query_fulltext_index` (nodes of several types, handed with a score through the vector search
  service's internal readers to eight consumers) and `faceted_search_raw` (rows carrying `_domain`,
  `_graph_context` and `_row_facts` to `SearchRouter`), which all reach `SearchResultItem` /
  `SearchResponse`. `SearchResultItem.entity` is typed `Any` and read with `getattr(…, "tags")`,
  which answers nothing for a dict: measure it there. And the two forms reads, whose move changes
  `GET /api/form-submissions`'s JSON (ruled 2026-12-18, § Rulings).

### Stage 8c's census

Measured on `main` at `27cddfbac`, through the real doors (`ingest_file`, `ingest_directory`)
against the integration graph, for an owner in America/Vancouver.

- **Method: the table before the code.** Two case lists were derived independently, one from the
  code and the two review rounds of #1849, the other by a second reader given only the file paths
  and asked what `main`'s read answers for every input. A case in either list is a row. Each row
  was then measured through the door on `main`: 149 cases, each recording the node the door left
  and every event it published (one, the directory door's A12, raised out of the door and left no
  record). A shape the door cannot write (its validator refuses it at the file) was stored by a
  Cypher `SET` between a first ingest and the completing one; a write "by another writer" was
  landed between the upsert and the post-write pass by wrapping that pass. The same 149 ran on
  this stage's code: 115 answer as `main` does, and the 34 that differ are the rows marked
  **changed** below, each a shape only another writer stores. The second reader then reviewed
  the merged table against the code, twice, and its finds (A4b's week date with an hour, B2b's
  `24:00`, C2's value the driver cannot decode) were measured the same way and are rows. The
  outside review added B2b's `9999-12-30T24:00:00`. The measurements record events, not log
  lines: the ERROR half of each changed row is held by the tests.
- **What the read is now.** `IngestionWriteBackend.read_post_write_rows(entity_type, row_class,
  uids)` answers a typed row per entity, holding only the fields its event reads
  (`TaskCompletionRow`, `GoalAchievementRow`, `EventCompletionRow`, `TaskReopenRow`,
  `GoalReopenRow` in `core/ingestion/ingestion_types.py`: ADR-092 D3's third shape). Each field is
  read by the mapper's rule for the model field of that name (`read_stored_fields`, D2): a row
  has no reading rule of its own but the two below, for text in a date field the mapper reads.
  `read_entity_fields`, `EVENT_SOURCE_FIELDS`,
  `REOPEN_EVENT_SOURCE_FIELDS` and the lenient readers (`_to_native`, `_as_date`, `_as_datetime`,
  `_as_int`, `_is_working_status`) are deleted.
- **Why a row and not the model.** The model's read answers three things an event must not be
  built from, each a case #1849's model read lost: a property the node does not hold reads as the
  field's default (a goal with no status as DRAFT, a missing `created_at` as now); a moment field
  holding a calendar day reads as that day's midnight on the stored clock; and a value another
  field's type refuses fails the whole node. A row holds `None` for an absent property, holds the
  day (a `date`) where a moment field stores one, and reads only its own fields.
- **Ruled by Mike, 2026-12-18: refuse per entity, not per batch** ("yes let's go with your
  recommendation"). A node whose field the event reads holds a value the read refuses: that one
  entity's event is not published and the node is named at ERROR (the mapper's `Unreadable stored
  value` line names the field, the door's line names the entity and says nothing retries it); the
  rest of the batch's events are published. A node with no `user_uid` is refused the same way. On
  `main` such a value read as absent, or as whatever its text could be parsed to, and the event
  was published (but for C4, which raised, and C6, which announces nothing either way).

**The table.** *Same* means this stage answers as `main` does. Moments are on the stored (UTC)
clock; "day start" is the day's first instant in the owner's zone (March 4 → `2026-03-04T08:00`).

*A. What the door itself stores.*

| # | Case | `main` | 8c |
|---|---|---|---|
| A1 | Event `completed_at` authored as a day (`2026-03-04`, quoted or not): stored as that day | `occurred_at` the day start, `completion_date` March 4 | same; the row holds a `date` |
| A2 | Event `completed_at` with an offset (`…T18:30:00-08:00`): stored as authored | naive `2026-03-05T02:30`, `completion_date` March 4 | same |
| A3 | Event `completed_at` with `Z`, or naive, or with a fraction, or a space for the `T` | the same naive value; naive is read as UTC, so `2026-03-04 02:00:00` reports `completion_date` March 3 | same |
| A4 | Event `completed_at` a compact day (`'20260304'`) or a week date (`'2026-W10-3'`) | compact: UTC midnight, `completion_date` March 3; week date (ten characters): the day start | same |
| A4b | Event `completed_at` a week date with an hour (`2026W10T10`: ten characters that the mapper reads as a moment, so the door stores them) | absent: a stamp of a day's length is read as a day or not at all (`parse_stamp`). `occurred_at` the ingest moment | same; the row holds `None`. The model read answers `2026-03-02T10:00` |
| A5 | No stamp on the node (the door stamps none) | `occurred_at` the ingest moment; an event's `completion_date` its `event_date`, else that moment's day in the zone | same |
| A6 | Event `event_date` authored | it is the `completion_date` | same |
| A7 | Task `completion_date` / `due_date` authored as a moment (`…T23:30:00-08:00`): stored as its digits' day (#1846) | that day; `occurred_at` its day start | same |
| A8 | Task `actual_minutes` `45`, `0` | `2700`, `0` (not absent) | same |
| A9 | Task undated: the keep-a-day rule dates it before the read | born completed: due on the completion day, not overdue; created earlier: due on the creation day, overdue | same |
| A10 | Goal `created_at` (the door stores one `…Z` string; an authored day is its day start) | `actual_duration_days` from it to the achievement, floored at 0; no `achieved_date`: to the ingest moment | same |
| A11 | A value the file's validator refuses (`completed_at: garbage`, `actual_minutes: 45.7`) | the file is refused; nothing is stored or published | same (the door's check, not the read's) |
| A12 | A day at the calendar's edge: `completion_date` / `achieved_date` `9999-12-31`, `completed_at` `'0001-01-01T00:00:00'` or `'9999-12-31T23:59:59-08:00'` (and, by the second reader's unit probe and not through the door: an aware stamp within its offset of either edge, `0001-01-01` for an owner east of UTC, and a goal `created_at` that is such a day or such a stamp) | the builder raises `OverflowError` after the node is stored. Every event of a batch is built before the first is published, so the batch's other completions are lost with it, and its stamp clear and reopen read do not run: `ingest_file` answers a SYSTEM failure, `ingest_directory` raises and the sync's remaining post-write passes do not run | same in #1850. **Changed since, by ruling** (#1851): that entity's event is not published, logged at ERROR; the batch's other completions are, and the stamp clear, the reopen read and the sync's remaining passes run. Both doors answer ok |

*B. Shapes only another writer stores, which the mapper reads.*

| # | Case | `main` | 8c |
|---|---|---|---|
| B1 | A native `DateTime` in a moment field, zoned or local | its instant on the stored clock; local: its digits | same |
| B2 | A day field holding a native `Date`, a moment string with a `T`, or a compact day | the day its digits name | same |
| B2b | A day field holding longer text the mapper reads otherwise than by its first ten characters: a moment at `24:00` (`'2026-03-01T24:00:00'`, `'9999-12-30T24:00:00'`), a week date with an hour (`2026W10T10`) | the day its first ten characters name (March 1; December 30), or absent when they name none (the week date with an hour) | same; the row holds that day. The model read answers the next day, which for December 30 is a day A12 raises on |
| B3 | Task `actual_minutes` negative | `-5` → `-300` | same |
| B4 | Goal `created_at` a day string | the day start in the owner's zone (a Bangkok owner's March 4 starts `2026-03-03T17:00`) | same; the row holds a `date` |
| B5 | Goal `created_at` absent | `actual_duration_days` `None` | same; the row holds `None`, never the read's clock |
| B6 | `user_uid` an empty string | the event names `''` | same (the mapper reads it) |
| B7 | A value its type refuses in a field the event does not read (`priority = 7`) | not read: the event is published | same |

*C. Shapes the mapper refuses, in a field the event reads: **changed**, by the ruling.*

| # | Case | `main` | 8c |
|---|---|---|---|
| C1 | A moment field holding a native `Date`, a word, `''`, a whole number, a number, a flag or a list | native `Date`: the day start; `20260304`: its digits as UTC midnight; `20260304.0`: the day start; the rest: absent, so `occurred_at` the ingest moment. Published | refused: not published, ERROR |
| C2 | A day field holding a word, `''`, a whole number, a flag, a list, a moment string with a space, a day followed by junk, a native `DateTime`, or a value the driver cannot decode (`date('+12345-01-01')`) | a moment string with a space, a day followed by junk and a native `DateTime`: the day its first ten characters name; the rest: absent (`was_overdue` false, `occurred_at` now). Published | refused: not published, ERROR |
| C3 | Task `actual_minutes` not a whole number: `45.7`, `'45'`, a flag, a word | `45.7` and `'45'` → `2700`; flag and word: absent. Published | refused: not published, ERROR |
| C4 | Task `actual_minutes` infinite or not-a-number | `OverflowError` / `ValueError` out of the door, as A12 | refused: that task is not announced, the batch's others are |
| C5 | `user_uid` absent, or not text | every one of the five events published naming `''` (or `'7'`) | refused: not published, ERROR |
| C6 | Goal `status` a value no `EntityStatus` names (`'bogus'`, `''`, `'none'`, `7`) at the reopen read | no `GoalReopened` | no `GoalReopened`, and ERROR |

*D. The status a reopened entity holds when it is read.*

| # | Case | `main` | 8c |
|---|---|---|---|
| D1 | Goal at a working status | `GoalReopened` | same |
| D2 | Goal terminal (archived, cancelled, failed, or completed again) | none | same |
| D3 | Goal with no status on the node | none | same; the row holds `None`, never the type's default |
| D4 | Goal status spelled as only the mapper reads it (`'ACTIVE'`, `'in_progress'`) | none: the strict reader refused it | **changed**: read as its member, so `GoalReopened` (`'done'` reads as completed: none) |
| D5 | Task, whatever its status at the read (completed again, or a value no member names) | `TaskReopened`: the row reads no status | same |

*E. The node as it stands at read time.*

| # | Case | `main` | 8c |
|---|---|---|---|
| E1 | Another writer changed the stamp, the due date or the minutes after the upsert | the event carries the values at read time | same |
| E2 | The node is gone at read time | no event, nothing logged | same |
| E3 | The task was reopened after the upsert | `TaskCompleted` still published (the completion read reads no status), `occurred_at` now | same |
| E4 | The owner changed after the upsert | the event names the owner at read time | same |
| E5 | An earlier type batch's subscribers wrote to the node in the same end-of-sync pass | read as E1 (by reading: publishing is awaited inline; not probed against the real subscribers) | same |
| E6 | The node already holds a stamp the completing file does not author (an earlier clear that failed, or another writer's) | `occurred_at` is that stamp's day: the upsert merges, and the read reads the node | same |

*F. Batches, order and failures.*

| # | Case | `main` | 8c |
|---|---|---|---|
| F1 | Several entities | one read; events in the order the files were classified | same |
| F2 | One of them refused (C1–C6) | no refusal on `main` | **changed**: the others are published, the one is named at ERROR |
| F3 | Two files naming one uid: one completes it, one dates it | one event, carrying the date the node ends up holding | same |
| F4 | Two files naming one uid, both `completed`; or both reopening it | two events for the one entity; the node is read once | same ([filed](#stage-8cs-open-question)) |
| F4b | Two files naming one uid, one `completed` and one `active`, on a new node | one `TaskCompleted`. Measured with the completed file written first, under both name orders: the node is left `completed`. The door takes files newest-modified first and the node keeps the last row's status, so with the active file the older the node would end `active` (by reading, not measured) | same |
| F5 | Order: keep-a-day rule, completion read, publish, stamp clear, reopen read, publish | as listed | same |
| F6 | Habit, Choice; an Event reopened | no read and no event; the stamp clear runs | same |
| F7 | No event bus | no read; the rule and the clear run | same |
| F8 | The graph fails the read | caught: that batch's events are lost, ERROR; the clear and the other read still run | same, as a failed `Result` |
| F9 | The label: `MATCH (n:Entity {uid})`, any type | read as the batch's type | same (a uid held by two nodes is a uid-census breach, and `:Entity(uid)` is unique) |
| F10 | The read raises something the driver does not (a programming error) | it leaves the door | same (by reading) |

- **Decided without a ruling: D4.** The mapper is the one reader (D2), and it reads an enum by
  value, name, casing or alias; a goal stored `'ACTIVE'` is active to every other read, so the
  reopen read says so too. No writer stores that spelling. To reverse: read `status` with
  `EntityStatus(raw)` in `_post_write_row`.
- **Kept though the mapper reads it otherwise: A4b and B2b.** The mapper decides whether a value
  is readable; where a readable value is text in a date field, the row holds the day `main`
  announced.
  - *A4b.* The door can store `2026W10T10`, and what an event carries for a value the door stores
    is not this stage's to change, so the row holds no stamp and not the mapper's moment. The
    same text in a goal's `created_at` (another writer only) reads the same way: no duration.
  - *B2b.* Only another writer stores these, and this stage first took the mapper's day for them.
    The outside review showed what that cost: `9999-12-30T24:00:00` became December 31, a day
    A12 raises on, so a batch `main` announced was lost. The row holds the first ten characters'
    day. To take the mapper's day instead: delete `_leading_day` and its branch, after A12 is
    answered per entity.
- **The values a row keeps from `main` that a model read would lose** are B4/A1 (the day), A4b,
  B2b, B5 and D3 (absence), B7 (only its own fields) and A2–A3 (the builders put an aware stamp on the stored
  clock: `occurred_at` is naive for every event).
- **The four questions** (VALUES.md), for what this stage adds.
  - *`read_stored_fields` (the mapper).* The driver hands back a property map and SKUEL's one
    reader of it is the mapper, which read only a whole node. This is that reader's per-field rule
    (`_read_field`) offered for a few named fields: no second rule, and nothing between a developer
    and the driver that was not there. Without it the rows would be read by readers of their own,
    which is what this stage deletes.
  - *The five rows.* Frozen dataclasses naming model fields: D3's "typed row of only the fields the
    service uses". What the model does not do that they do is stated where they are defined.
  - *`PostWriteRows`.* A refused entity has to be told from one that is gone (E2 logs nothing, a
    refusal is an ERROR), so the answer carries `unread_uids` beside the rows, as the rich context
    carries `unread_rich_nodes`.
  - *No new rule or census.* `tests/unit/adapters/test_mapper_readers_answer_a_result.py` reads
    `read_stored_fields` as a reader that raises the refusal, with a control.
- **Tests.** Each row but the six named at the foot of this bullet is a test: the builders over
  rows in
  `tests/unit/services/ingestion/test_status_transitions.py`, each stored shape as its row or its
  refusal in `tests/unit/adapters/test_post_write_rows.py`, the order and the two kinds of lost
  read in `tests/unit/services/ingestion/test_post_write_read_publishing.py`, and every stored
  shape, timing window and batch against a graph in
  `tests/integration/test_vault_door_status_transitions.py`. That door file was run against `main`
  in a detached worktree (the imported module's `__file__` printed in the same run): its 34 cases
  for the **changed** rows are red there and its other 56 green. For the rows that hold `main`'s
  answer, 24 mutations of this stage's code (the day read as a midnight, an aware stamp handed
  on, an absent `created_at` read as now, text that names no day read as a moment, a day field's text read as the mapper reads it, a refusal
  failing the batch, the clear moved before the completions, and the rest) were each run against
  the tests that hold the row, and each turned at least one red: at unit level, and at the door
  for the fifteen a door test reaches. Five rows hold no test of their own: F4 at the door is a
  defect kept as `main` has it, which a test would only have to be removed with (F4's builder
  half is held: a uid named twice is announced twice); F4b is one measured order of an authoring
  mistake; E5, F9 and F10 are by reading. A12 had none in #1850, for F4's reason; its tests came
  with its ruling (#1851): the builder over nine rows at either edge in two zones, the door
  over a file of each type and over a sync of four files, the door cases red on `main` in a
  detached worktree (a SYSTEM failure from `ingest_file`, `OverflowError` out of
  `ingest_directory`).

#### Stage 8c's open question

- **A12, a day at the calendar's edge: answered** (§ Rulings, 2026-12-18; #1851).
  `completion_moment`, `day_of` and `as_utc` overflow on a day or moment at either end of the
  calendar. In #1850, as on `main`, one such file ended the directory door's post-write pass for
  the whole sync: the nodes were stored, the remaining batches' events and stamp clears were
  not, and the next sync read every one of them as already completed. The read does not refuse
  the value (it is a valid date), so the first ruling did not reach it. Which inputs raise was
  measured on the builder: a bare day `9999-12-31` in any zone, `0001-01-01` for an owner east
  of UTC, an aware stamp within its offset of either edge, a naive `0001-01-01T00:00:00` with no
  `event_date` for an owner west of UTC, a naive last moment for an owner east of it, and a
  goal `created_at` that is such a day or such an aware stamp. `9999-12-30` does not.
- **F4, two files naming one uid** announce the entity twice. Both rows go to one upsert
  statement, and each reads the prior status before either writes, so each file is classified as
  the transition; `main`'s answer, kept. The same statement leaves a node two files create with
  no `created_at` (measured: no keep-a-day due date on such a task, no duration on such a goal).
- **A3–A4, a moment field's spellings disagree.** A naive `completed_at` is read as UTC where a
  naive `created_at` is canonicalized in the owner's zone at the door, and a compact day is UTC
  midnight where a hyphenated one is the zone's day start. What the door stores is not this
  stage's.

### Stage 8d's census

Measured on `main` at `17bed0caf` and on this stage's code, through the three doors that read
the two lists, against the integration graph: `GET /api/form-submissions` (the learner's JSON),
`/my-forms/content` (the learner's page) and `/teaching/forms/detail` (the teacher's page, read
by an admin), for a viewer in America/Vancouver.

- **Method: the table before the code**, as in 8c. Two case lists were derived independently,
  one from the code, the other by a second reader given only the file paths. A case in either is
  a row. A probe made each submission through `FormSubmissionService.submit_form`, set a shape
  no door writes on it with a Cypher `SET`, and recorded what the three doors answered, on
  `main` and on this stage's code: 75 records. The second reader then read the measured table
  against the diff, twice, and named shapes it had no row for; a second probe measured those
  and, for the rows that rest on them, the by-uid doors too (`GET /api/form-submissions/get`,
  `/my-forms/detail/content`): 26 records, 21 of them new. 96 cases in all; 90 drew a page (the
  five `limit` cases and the `NaN` post read only the JSON). The submissions were made by
  calling the service, and one case by an HTTP post; the PathStep-embedded form's door calls the
  same service and was read, not run. A third probe posted ten answers through the submit door
  (C5) on `main` and on the stage's first pushed head. The probes are not kept; their cases are
  the rows below.
- **What moved.** Both reads build `FormSubmission` in the backend, under
  `safe_backend_operation`. `list_by_user` answers the models (its `# type: ignore[override]`
  went: it now answers what the base declares). `get_submissions_for_template` answers
  `TemplateSubmissionRow`, the model beside the uid and display name of the user who owns it.
  Neither statement changed: the match, the teacher's audience predicate, the order and the
  limit are `main`'s. `_rows_with_submitter` is deleted.
- **The table.** *same* = every door answers as on `main`; **changed** = named.

  | # | Stored shape | Pages | The JSON list |
  |---|---|---|---|
  | A1 | a submission the door stores, with answers | *same*: title, `Template: <uid>` and `2026-03-04` on the learner's page; `by <name> · 04 Mar 2026` and `answer: hello` on the teacher's | **changed, ruled**: the model's 22 fields where `main` sent the 17 stored properties (`content`, `description`, `parent_entity_uid` and `priority` as null, `metadata` as `{}`); `form_data` an object where it was JSON text; an aware stamp spelled `…Z` where it was `…+00:00` (the door's own naive stamps are spelled as before). The item equals what `GET /api/form-submissions/get` answers for it |
  | A2 | empty answers (stored with no `form_data` property), or the property removed | *same*: `No data` | **changed, ruled**: `form_data: null` where the key was absent |
  | A3 | `form_data` = `'{}'` or `''` | *same*: `No data` | **changed, ruled**: `{}` |
  | A4 | five answers; nested answers; answers that are null | *same*: three fields and `(+N more)`, a null not shown and still counted, a nested value printed as Python prints it | **changed, ruled**: an object |
  | A5 | `title` = `''` | *same* (an empty title) | *same* value |
  | A6 | `status`, `updated_at` or `form_template_uid` absent | *same* (no page shows them) | **changed**: the model's default where the key was absent: `completed`, null, and for `updated_at` the moment of the read, which differs on each request (the same default as C3) |
  | A7 | `status` = `'COMPLETED'` | *same* | **changed**: `completed`, the member's value |
  | A8 | `metadata` = `'{"k": 1}'` | *same* | **changed, ruled**: an object |
  | A9 | a property no field holds | *same* | **changed, ruled**: not sent |
  | A10 | `embedding`, `embedding_model` and a native `embedding_updated_at` | *same* | **changed**: 200 without them, where `main` answered 500 (it could not send the native stamp) |
  | A11 | `created_at` an ISO string with `Z`, with `-08:00`, or naive | *same* | `created_at`: *same* text |
  | A12 | `created_at` a native `DateTime` or `LocalDateTime` | *same* | **changed**: 200 with ISO text, where `main` answered 500 |
  | A13 | the `OWNS` edge gone; its user without a display name; an edge from another user than the stored `user_uid`; two owners | *same*: `by Unknown`; `by <uid>`; the edge's user; two cards and `2 submissions`. The learner's list goes by the stored uid | — |
  | A14 | the `:FormSubmission` label removed | *same* | as A1 |
  | A15 | two submissions; `limit` = 1, 0, a word, blank, 1000 | *same*: newest first | *same*: newest first; one row, 400, 400, both, both |
  | A16 | none; signed out; a member on the teacher's page | *same* | *same*: `[]`; 401; 403 |
  | B1 | `created_at` the statement's `datetime()` cannot read: `'garbage'`, `''`, a number, a native `Date` | teacher *same* (`Failed to load submissions`); learner **changed, decided below**: an error banner at 503 where `main` said `You haven't submitted any forms yet.` | *same*: 503 |
  | B2 | such a stamp on another template's submission, or another learner's | *same*: the teacher's list of a template that does not hold it fails too (two templates, read by an admin); the learner's own list does not | *same* |
  | C1 | a value the model refuses, on one submission among any number: `form_data` that is not a JSON object (`'{bad'`, `'[]'`, `'0'`, `'""'`, `'null'`, `'[1, 2]'`, `'5'`, `'true'`, a native number or list); `title` absent or a number; `priority` 7; `status` or `visibility` no member; `tags` a string; `metadata` not JSON; a number in `summary` or `processed_content`; text in `word_count`; `updated_at` no stamp; `created_at` text only Cypher reads (`…[America/Vancouver]`, `2026-03`, `2026-063`, `2026`); `uid` absent or a number; a number in `content`, `description`, `created_by`, `parent_entity_uid`, `template_schema_hash`, `form_template_uid` or `embedding_model`; `domain` no member; `status` or `priority` = `''`; `word_count` a float or a boolean; `tags` of numbers; `metadata` = `'[]'`; `embedding` text; `embedding_updated_at` no stamp | **changed, D8**: the list fails. The teacher's page shows `Failed to load submissions`, the learner's an error banner at 500. `main` listed the submission (as `Untitled`, as `7`, `No data`, the stamp's raw text), or answered 500 from the teacher's page for a `form_data` that parsed to a truthy non-object | **changed, D8**: 500 system, where `main` sent the stored properties |
  | C2 | `user_uid` absent or a number | teacher **changed, D8**: the list fails; `main` listed it under its owner's name. The learner's list never matched it | *same* |
  | C3 | `created_at` absent | **changed, ruled**: the day of the read, where `main` showed no date | **changed**: the moment of the read, where the key was absent |
  | C4 | `created_at` a bare day, `'2026-03-04'` | **changed, ruled**: `2026-03-03` / `03 Mar 2026` (read as midnight UTC, shown in the viewer's zone), where `main` showed the 4th | **changed**: `2026-03-04T00:00:00` |
  | C5 | answers a JSON response cannot carry, which the stored JSON text holds: `{"a": NaN}` (set by Cypher, and posted); a lone surrogate inside a list; arrays nested 252 deep or more (both posted through the door) | *same*: `a: nan`; the posted ones answer 200 | **changed**: 500, where `main` sent the stored text. `GET /api/form-submissions/get` answers 500 for the `NaN` one on `main` too. The door stored each on `main` (201); it refuses each now (decided below) |

  Of the 90 cases that drew a page, 36 draw what `main` draws. The 54 that differ are the 48 of
  C1 and C2, C3, C4, and the four of B1 on the learner's page. A submission the service made and
  nothing else touched (its own naive stamps) is among the 36.
- **Decided, and why.**
  - **A refused submission fails its list (C1, C2).** This is ADR-092 D8.1, as for every list
    read since stage 2, and not 8c's ruling (one refused value costs its own event): a list that
    drops a row shows a wrong list and says nothing. Asked of Mike all the same, since it
    changes what `main` answers, and ruled so (§ Rulings, 2026-12-20). The submit service stores no such value (it writes through the
    mapper, which stores nothing a read would refuse), and `./dev stored-value-census` on the live graph, run for this stage,
    found every node readable; the live graph holds one form submission. On `main` the same node
    already fails when it is opened (measured for 19 of the shapes: the by-uid route answers
    500 and `/my-forms/detail/content` an error banner; a submission with no `uid`, or a number
    for one, answers 404 there), so `main` lists a row it cannot open. Two integration files seeded
    submissions with no `title` or `user_uid`; their seeds hold both now.
  - **The learner's page shows a failed read as one (B1, C1).** On `main` it read any failure as
    an empty list. D8.1 puts a stored value on that path, so the stage made it worse and fixes it
    (the to-do file's decision order, question 1): `refuse_unavailable`, the banner in the
    fragment's slot at the error's own status, as the same file's detail fragment does. The
    teacher's page already showed a failed read as a banner ("Failed to load submissions"), at
    status 200; that is as on `main`.
  - **The submit door refuses an answer a response cannot carry (C5).** The answers are stored
    as JSON text, and Python's JSON text holds what a JSON response cannot send: a bare `NaN`
    or `Infinity`, a lone surrogate (escaped in the text, not encodable as UTF-8), and arrays
    nested past the depth the response's serializer goes to. `main`'s door stored each
    (measured: 201) and its list sent the stored text back (200); a list of models answers 500
    for that learner, a regression made here (the first is the second reader's find, the other
    two Codex's, each measured on `main` and on the stage's first pushed head). The JSON door now
    refuses them as a validation error: `json_response_carries`, beside `jsonable_content` in
    the JSON boundary, builds the response as `result_to_response` does and answers whether it
    could; the submit handler asks it of the answers placed where a list of submissions holds
    them, so the depth it stores up to is the depth the list sends (251 arrays, measured on
    both sides of it). The check is the boundary's and not the template's `validate_response`:
    what a response can carry is a fact about the JSON door, and the PathStep-embedded form
    sends text only. A large finite number, the words
    typed as an answer, and nesting the serializer reaches are stored as before. Two posts
    that answered 500 on `main` answer 400 now: a lone surrogate as the whole answer, and
    arrays 2000 deep. One already stored still answers 500 from the list, as the `NaN` one
    does from the by-uid route on `main` (measured); the live graph holds none.
- **Kept as on `main`, though it looks wrong** (each a find in the to-do file): one unreadable
  `created_at` on any form submission fails another template's list (B2, measured for two
  templates; that the statement evaluates the order before it narrows to the template is the
  reading, not a measurement); the submitter is the `OWNS` edge's user and the stored
  `user_uid` is not consulted (A13); two owners draw two cards; `limit` has no cap; the learner's
  page stops at 50 and does not say so.
- **The four questions** (VALUES.md) for what was added. `TemplateSubmissionRow` is ruling 3's
  own shape (a typed row holding the model), and replaces a dict the page read by key; no layer.
  `json_response_carries` is the library's own call (Starlette's `JSONResponse` over
  `jsonable_content`) asked before a write instead of after a read; what the library does not
  do is say so before the value is stored. The door-test file is the stage's rows as tests; no
  census, lint rule or layer was added.
- **Tests.** `tests/integration/routes/test_forms_lists_answer_models.py`, sixteen cases through
  the three doors over submissions the service made or the door stored. Run on `main`, eleven
  are red: the ruled JSON (A1, A2, A9, A10), a refused value in three shapes and a submission
  storing no sender (C1, C2), the learner's page on a failed read (B1), and the two for answers
  a response cannot carry (C5). The five green on `main` pin an unchanged answer (order and
  limit, what each page shows, the preview, the sender, the empty lists). 38 mutations were
  each run against the test named for it and each turned it red: either list ordered oldest
  first, by `updated_at` or by title; the limit ignored; the sender read from the stored uid,
  or its name dropped; the preview dropped; either page's date in the other's format or taken
  from `updated_at`; the template uid dropped; either page's link pointed at another uid;
  either empty state reworded; the learner's failure hidden, its refusal header dropped, its
  status fixed at 500; a refused row skipped; and the door's check switched off, asked of the
  answers at another depth than the list holds them, refusing the word `NaN` or a long answer,
  always answering yes, converting without encoding, encoding without converting, or letting
  a recursion error out.
  `tests/unit/adapters/test_json_response_carries.py` holds the check itself: `NaN` and
  either infinity at any depth, a lone surrogate and nesting past the serializer not carried;
  a large number, the words typed as an answer and other Unicode carried; and at every depth
  near the limit, the check's answer is the response's.
  Not pinned by a test: B2, the two-owner card, and the C1 shapes other than the three.

#### Stage 8d's questions, answered

- **C1 and C2, fail the list or drop the row: answered** (§ Rulings, 2026-12-20): the list
  fails, and says so, as D8.1 has it and as built. The other answer was 8c's: the one
  submission left out and named at ERROR, the rest listed.
- **C3 and C4, a `created_at` that is absent or a bare day: answered** (§ Rulings, 2026-12-20):
  the model's reading is accepted, as built. The model reads an
  absent `created_at` as its default, now (stage 4 recorded the same default as a visible change
  ruled acceptable for the rich context), and a bare day as midnight UTC, where `main`'s pages
  showed no date and the day as written. 8c's ruling kept `main`'s answer for a day string in a
  moment field. No door stores either shape and the live graph holds neither. On `main` the
  learner's detail page already reads the node through the model (measured: it shows the moment
  of the read for the first and `2026-03-03 16:00:00` for the second), so list and detail
  disagree on `main` and agree here. The JSON's `updated_at` takes the same default (A6).

### Stage 8e's census

Measured on `main` at `d0285d5c1` and on this stage's code, against the integration graph,
through the doors the probe reached: the search page and its one-Type and fold
variants, the library's search fragment (`/api/explore/search`, six ways), `/api/search/unified`
(CORE and FULL),
`/api/search/intelligent`, the related-concept fragments, and the services behind them
(`find_similar_by_vector`, `find_similar_to_node`, `rank_similar_curriculum`, learning-aware and
semantic-enhanced search, `hybrid_search`, `_fulltext_search`, advanced search, the faceted read
signed in and anonymous), and through the vault door for what it stores. The readers it did not
reach are named below (**Not probed**).

- **Method: the table before the code**, as in 8c and 8d. Two case lists were written
  independently (one from the code, one by a second reader given the file paths), merged, and
  measured by a probe that seeded each kind, set one stored shape on one node with a Cypher `SET`,
  and recorded every door's answer; the vault door's cases were posted through the door. The
  second reader read the measured table, and what it found was measured and folded in. The
  probe then ran on this stage's code: 353 cases, compared with `main`'s after normalizing what
  differs by construction (the model object where the dict was; equal scores sorted by uid,
  since `main` itself orders equal-score hits of the `Entity` index differently between runs: 161
  cases, the same set; no hit list out of score order on either side; the report a revision's
  rig mints, a random uid each run). **2,450 (case, door) pairs differ, and each is in a row of
  the table below by a stated rule, filed by what changed; none is unexplained.** A first count,
  2,444, left every `entity` key out of the comparison, which hid the six Q3(b) pairs, and filed
  three Q2 rows by the case's name; the second reader found both. Two more cases, both nodes
  unembedded and one holding `NaN` in `metadata`, were then run on each side (Q3): 8 pairs, each
  in a row. The probe is not kept; its cases are the rows.
- **What moved.** `query_vector_index` and `query_fulltext_index` answer `IndexHit` (the node
  as its model, and its score): a domain label's node is read as that domain's class, an
  `Entity`-index node as the class its `entity_type` names. Each takes the label, not an index
  name; the index name is derived where the statement is, as every caller derived it. `hybrid_search`
  answers `HybridSearchHit` (the model, the fused score, which halves found it).
  `faceted_search_raw` answers `FacetedRecord` (the model, its neighbours as `GraphNeighbour`
  titles per context name, the facts the backend read about the row as text), and
  `graph_aware_faceted_search` a `SearchHit` per record. A body-fold parent, a row of the
  relevance-sorted text sweep (built from the text search's models) and the simple-domain row,
  which no door reaches, are a `SearchCard` (uid, title, kind, description, match reason). `SearchResultItem.entity` is an
  `Entity` (was `Any`) and `SearchResponse.results` a list of `SearchHit | SearchCard` (was dicts).
  Every consumer reads those: the search and library cards, the merged sort, the facet counts,
  the intelligent search, daily planning, learning intelligence, knowledge grounding, curriculum
  similarity, the PathStep AI service, the related fragments and the chunk-retrieval eval script.
  No statement changed: each match, audience predicate, order and limit is `main`'s, and the
  faceted statement still collects each neighbour's uid beside its title (the read keeps only the
  title, as `main`'s cards read only the title).
- **The table.** Rows, with the pairs each covers:

  | Row | Pairs | What changed |
  |---|---|---|
  | Q1: a value the kind's model refuses, on one node | 1,621 | **the read fails where `main` answered** (the forms below) |
  | | 285 | a failure on both sides, in another form: FULL `unified`'s 500 (it could not send a native stamp) becomes the failed kind named, or 500; a card that raised on `main` (a number in `description` or `nous`) or a `KeyError` (no `uid`, a list for one) becomes the kind's refusal |
  | | 190 | **fewer rows, and no failure named** (the forms below) |
  | Q2(a): `complexity` or `learning_level` stored in upper case | 12 | the library card shows the member's value, `basic`, where `main` showed `BASIC` (2 of them also show `15 min`) |
  | Q2(b): a PathStep with no `estimated_time_minutes` | 58 | the card shows `15 min`, the model's default, as the PathStep page already does; no other change (and 2 more beside a Q2(a) change) |
  | Q2(c): `created_at` or `updated_at` absent | 16 | the merged created and updated sorts (the library's default among them) place the node as newest |
  | Q2(d): `priority_score` | 6 | no longer read from the node: advanced search's `priority` is 0.0, as for every node a writer stores |
  | Q2(e): `created_at` a bare day | 0 in the probe | sorted at midnight UTC where `main` used the reader's midnight: measured by a clock check, the probe's readers being in UTC |
  | Q3: FULL `unified` | 256 | 200 with the model's fields where `main` answered 500; 33 of them under a refused case name (29 where this kind's model reads the value, and the 4 silent drops below) |
  | Q3(b): FULL `unified`, 200 on both sides | 6 | each top result's `entity` is the model's fields with their defaults (a Ku's `status`, `visibility` and `publication_state`; a LearningPath's `estimated_time_minutes: 15`) where `main` sent the stored keys: a Ku, PathStep and LearningPath with no embedding, alone or beside an embedded one |
  | Q3, made worse | 2 (the `NaN` run) | 200 to 500: an unembedded Ku or PathStep holding `NaN` in `metadata` (below); the vault door now refuses the file |

  The forms a Q1 failure takes: the library and the merged search page name the kind that could
  not be searched; the browse and typed library pages say "Search is unavailable right now"; the
  one-Type search page "Search error: An unexpected error occurred"; `unified` answers 200 naming
  the failed kind (150 pairs, nearly all the sweep), and a one-kind query 500 or 503;
  **`intelligent` answers 500 for a one-kind query on an Activity (46 pairs, each 200 on `main`)**,
  its existing branch for every kind failed. **Four consumers read the failure as nothing found**,
  each by a branch `main` already had: the related fragment renders empty (48 pairs);
  `_fulltext_search` answers `[]` (58); `hybrid_search` answers `[]` or the half that read (76,
  and 6 where `main` raised); and through the router's hybrid rung, FULL `unified` answered 200
  without the refused node and named no failed kind (4 pairs: a refused node the vector half
  does not return, beside one it does). The row that survives changes too: the node both halves
  found on `main` ("Keyword + semantic match", relevance 1.0) is found by the vector half alone
  ("Semantic match", 0.5; in `hybrid_search` its fused score halved and `matched_fulltext`
  false), and CORE answers the same case 500, so the two tiers disagree. Read, not measured: a
  refused node that only the vector half returns fails that half, which leaves the keyword hits
  and names no failed kind. **Hidden behind `main`'s 500:** FULL `unified`'s 200 lists a node
  stored with an empty uid twice (its backfill drops no falsy uid); no door stores an empty uid. Through the vault door: it refused each refused shape
  posted, stored an upper-case enum lower-cased and a bare day as a moment, and stamped every
  `created_at`, so of its posts only a PathStep with no minutes differs (`15 min`, Q2(b)).
  **Q3's one regression:** a Ku or PathStep with no embedding whose `metadata` holds `NaN` (the
  vault door stores `.nan` so) makes FULL one-kind `unified` answer 500 where `main` answered 200:
  `main` sent the JSON text, the model sends what it parses. Every other `unified` answer
  carrying it is 500 on both sides. Built after the ruling: the vault door refuses such a file
  ([§ Stage 8e's questions](#stage-8es-questions)).
- **Not probed** (read from the code, not measured). Knowledge grounding
  (`find_similar_by_vector` on the Ku index), daily planning and learning intelligence
  (`learning_aware_search` on the Ku index) and `PsAIService.search_by_semantic_query` take a
  hit's uid, and learning intelligence its score, which every probed case but Q1's reads the
  same; under Q1 the read fails and each takes the branch it has on `main` for a failed read
  (grounding records the entity's pass as failed; daily planning and learning intelligence fall
  back to the PathStep service; the PathStep search fails). The next-step related fragment, the
  revision card a teacher sees, the signed-in library (learning states, pins) and the load-more
  and offset pages draw a hit as the probed doors draw it.
- **Answered by Mike** (2026-12-20; see [§ Stage 8e's questions](#stage-8es-questions)): each as
  recommended, and the vault door refuses a value no JSON answer sends.
- **Kept as on `main`, though it looks wrong** (each a find in the to-do file): the vector
  service files every failed index read as DATABASE; `hybrid_search` and the router's rung treat
  a failed half as empty; the related fragment and grounding read a failed read as no candidate;
  `_score_results` and the simple-domain card are reached by no door; the search card's three
  flags have no producer.
- **Deleted.** `get_dict_score`; `BaseService.entity_type_value`, its abstract twin on
  `SearchOperationsMixin`, `DomainConfig.get_entity_type_value` and the test that pinned them,
  whose one runtime caller stamped the `_domain` key this stage deletes; the row keys `_domain`,
  `_score`, `_match_reason`, `_graph_context`, `_row_facts` and the neighbours' `<name>_count`,
  which nothing on `main` read; the `index_name` parameter of both index reads.
- **The four questions** (VALUES.md) for what was added. `IndexHit`, `HybridSearchHit`,
  `FacetedRecord`, `GraphNeighbour`, `SearchHit` and `SearchCard` are ruling 3's shapes (a typed
  row holding the model, or of only the fields its reader uses), each replacing a dict read by
  key; no layer, census or lint rule was added. `_index_hits`, `_label_class` and `_named_class`
  are the mapper's call, made where the rows are read; `_named_class` reads an `Entity`-index
  node's `entity_type` by the mapper's rule and refuses one naming no type, named. The vault
  door's refusal of a value no answer sends (`UnsendableValueError`, one more kind on the
  door's report) is built with the libraries that build every answer (`pydantic_core`,
  Starlette's `JSONResponse`), nothing at the door did it, and the serializer's fallback for the
  model's read-only `metadata` moved from `boundary.py` to the mapper so both use the one.
- **Tests.** `tests/unit/adapters/test_index_hits.py`: a domain label's nodes read as its class,
  the `Entity` index's per `entity_type`, and a refused node (three shapes) failing the read.
  `tests/unit/adapters/test_faceted_search_rows.py`: the neighbours and facts as read, and a
  refused node failing the search. `tests/unit/ui/test_search_results_headline.py` gained the
  input that separates the headline's two counts. Nine mutations were each run against the tests
  named for it and each turned them red: the neighbours keeping the none-found item or a title
  that is not text; the facts not turned to text; the `Entity` index read as Ku whatever its
  type; either read skipping a refused node; the facet counts reading no topic; the headline
  counting body hits as entity rows, or detecting none. Every integration test that read a hit
  or a faceted row as a dict reads the typed row: 33 failures in ten files found by running them
  (their dicts were typed `Any` or behind a `type: ignore`), and two more in
  `tests/integration/e2e/test_semantic_search_flow.py`, found by the second reader, whose
  fixture changed after that run. The publication gate's walker reaches a model inside a hit
  (pinned by its own test). Added after the second reader's round:
  `tests/unit/ui/test_explore_card_reads_the_model.py` and
  `tests/unit/ui/test_search_card_reads_the_model.py` (each card read through the mapper: the
  rulings Q2(a) and Q2(b), and `main`'s rules for title, description, content, tags and badge;
  14 mutations, each caught), the `Entity` index's reading of a type by the mapper's rule and
  its refusal of none, and a domain label read as its class whatever a node says it is
(`test_index_hits.py`; the strict lookup it replaced and a per-row read, each caught), and the vault
  door's refusal (`tests/unit/adapters/test_vault_door_refuses_unsendable_values.py`,
  `tests/integration/test_vault_refuses_a_value_no_answer_sends.py`: each shape refused and the
  files beside it stored, the deepest value stored sent by the route's answer and one level
  more failing it; 5 mutations, each caught).

#### Stage 8e's questions

Asked 2026-12-20, with the measured rows, and answered the same day: "Let's go with your
recommendations for all three questions" ([§ Rulings](#rulings-mike-2026-12-15), 2026-12-20).

- **Q1, a node its kind's model refuses.** Recommended and built: the read fails (ADR-092 D8.1,
  as for every list read, and as ruled for the forms lists). The other answers: leave that node
  out and name it at ERROR (8c's ruling for the vault door's events), or keep `main`'s answer by
  not reading that node as its model. A search spans the shared curriculum, so one such
  curriculum node fails that kind's search for every reader. The vault door refused each such
  value posted, and `./dev stored-value-census` on the live graph (2026-12-20) found every node
  readable. Measured: the intelligent search answers a one-kind query on an Activity with 500
  where `main` listed the node, and four consumers read the failure as nothing found (the
  related fragment, both index halves of the hybrid search, and through it FULL `unified`,
  which then names no failed kind); recommended: leave those branches as `main` has them.
- **Q2, the model's reading of five values** (a–e above). Recommended and built: accept all
  five. The vault door stores none of (a), (c) and (e), and nothing writes (d); the live graph
  holds four PathSteps with no minutes (all drafts, not listed), and no bare day, absent stamp
  or `priority_score`.
- **Q3, FULL `unified`.** Recommended and built: 200 with the model's fields. Measured since:
  the one case it makes worse, a node with no embedding whose `metadata` holds `NaN` (200 on
  `main`, 500 here). The mapper stores `metadata` and the learning objectives as JSON text, and
  YAML also gives a lone surrogate and nesting deeper than a response's serializer goes (checked
  with the parser, not posted). Remedies: the vault door refuses such a file, as #1873's submit
  door refuses such an answer (recommended); the mapper refuses to store such text for every
  writer; or the 500 is accepted (it needs FULL, an unembedded node and an authored `NaN`; the
  live graph holds none). Built after the ruling: `prepare_batch_items` reads the stored
  properties as the model and checks each field stored as JSON text (a string the model holds
  as a mapping or a collection, so a value authored as JSON text too, as Codex's first round
  found) placed as the search hub's answer holds it, with the answers' serializer; a value
  nested past what the model's construction copies (about a thousand levels; Codex's second
  round) is refused the same way, the file alone, where it had aborted the batch. Measured with the route's own answer, the model
  holds `metadata` in a read-only view the serializer unwraps one level deeper: nesting of 249
  is sent and stored, 250 fails the answer and is refused. The same refusal closes the core-tier
  `unified` 500 for such a node, which `main` answered too.

### Stage 9's census

Measured on `main` at `b8917fc22` and on this stage's branch, 2026-12-20.

- **Deleted:** `docs/patterns/three_tier_type_system.md`; `docs/patterns/DOMAIN_PATTERNS_CATALOG.md`,
  which held ADR-035's two patterns and nothing else (no domain is two-tier); and
  `core/models/notes_architecture.md`, a 17-line three-tier note that nothing cited.
- **Where what still held went** ([§ For stage 9](#for-stage-9-what-must-find-a-home-before-the-three-tier-doc-is-deleted)):
  the Pydantic request-model rules to
  [API_VALIDATION_PATTERNS.md § Where the Request Model Stops](../../patterns/API_VALIDATION_PATTERNS.md#where-the-request-model-stops);
  the typed write boundary to [query_architecture.md](../../patterns/query_architecture.md), beside
  ADR-066 and [update-intents.md](update-intents.md), which held it already; the frozen-dataclass
  defaults, `entity_type` on the class header, and the stored models outside `Entity` (User,
  Group and Askesis, no longer an exception) to
  [MODEL_ARCHITECTURE.md](../../architecture/MODEL_ARCHITECTURE.md). 34 files cited the doc on
  `main`, 4 of them `.py`; 8 do now, each a record (ADR-035, ADR-037, ADR-065, ADR-092, two
  migration records, update-intents.md and this ledger).
- **CLAUDE.md** § Type System states ADR-092's rule and names `InvoiceDTO` once; the BaseService
  line names five mixins; the DomainConfig line names the model class alone.
- **`scripts/health/stale_names.py`:** DELETED holds 104 more names (6a: 8, 6b: 46, 7: 32, 8b to
  8e: 18). Nine names the stages listed are not in it, because each matches live code under the
  scanner's rule (a letter or digit beside a name blocks a match; an underscore does not):
  `read_as`, `record_fields`, `offset_to_jsonable` (inside `authored_offset_to_jsonable`),
  `_as_int`, `entity_type_value`, `_domain`, `_score`, `_graph_context` and `_row_facts`.
  `ALLOWED_OCCURRENCES` holds 583 more entries, each a line a record keeps: 380 in this ledger,
  73 in twelve ADRs, 47 in four migration records, 55 in one investigation, 17 in other closed
  records, and 11 record lines in live docs (choices.md § History, the closed vocabulary
  findings, a struck residual, and the UTC Instants arc's survey and finished PRs).
- **ADRs:** ADR-023, ADR-024, ADR-025, ADR-026, ADR-031, ADR-037 and ADR-040 each carry one line,
  on the Status line, pointing at ADR-092; ADR-035's banner states the end state; ADR-041's Key
  Files table, which keeps today's homes, drops the DTO rows; ADR-066's references point at
  MODEL_ARCHITECTURE.md; ADR-092 is Implemented. Every other record stays as written, and a link
  a live ADR keeps to a deleted file carries `<!-- historical -->`.
- **Tests:** `tests/integration/routes/test_data_flow_walkthrough_doc.py` asserts that both paths
  reach the stops it records and that nothing either path enters or builds names a DTO, where it
  asserted the absence of two deleted files; `InvoiceDTO`, built under its recorder, is the control.
  Each test docstring that told a fix's history through a deleted DTO states the invariant.
- **The CodeRabbit marker** (Mike, 2026-12-17): `scripts/review_evidence.sh` reads
  `change_assessment_commit:"<sha>"`, which CodeRabbit's summary carries on every review from
  #1831 to #1841; `final_review_risk_coverage`, which the script read, is on 7 of those 11. On
  #1840, `main`'s script answers "no coverage marker on the PR" and this one "read". On every
  merged PR from #1842 to #1874 the summary is a skip notice: the repository has fewer than 10
  stars.

## How to re-run the probes

- **Static:** from stage 1 until stage 4 deleted the last of them, the converter, the mixin's conversion methods (one since stage 2) and `ConversionOperations` took
  `Neo4jProperties` (a list: `Sequence[Neo4jProperties]`), so `uv run mypy .` refused a model or a
  DTO handed to one. Since stage 4 the call census
  (`ast` over `core`, `adapters`, `ui`, `services_bootstrap` and `scripts`: a call named
  `to_domain_model(s)` or `_to_domain_model(s)`, or `.from_dict` on a name ending in `DTO`) finds
  no converter call and one `from_dict`, the demo's. Before stage 1 the probe narrowed them by hand: in
  `core/utils/dto_converters.py` change `data: object` to `data: dict[str, object] | DTOProtocol`
  (and the list twin), the mixin's `data: Any` the same way, run `uv run mypy core adapters`, and
  restore both files; each `Argument 1` error was a call site passing a built model. `mypy .`
  checks `tests/` with `arg-type` off, so a test passing a model is not refused (a list of models
  is, as `list-item`).
- **Names (stage 6):** `ast.walk` over every `.py` file git tracks but `typings/`, collecting each `Name` id, `Attribute` attr, import alias and module part,
  class, function, argument and keyword name, and reporting those in the set (the 28 entity DTO
  classes, `KnowledgeUnitDTO`, `dto_class`, `_dto_class`, `DTOProtocol`, `ConversionHelpersMixin`,
  `ConversionOperations`) by file, in three sections: production, `core/models/` (all but the
  entity DTO names, and not `dto_helpers.py`), and tests. Run it on `main` and on the head. Comments
  and docstrings: `git grep -n -E '\bDTOs?\b|\w+DTO\b'` over the production trees.
- **Names (stage 6b):** the same walk with the set widened to the 28 entity DTO modules' and
  classes' names, `KnowledgeUnitDTO`, `GroupDTO`, `_from_dto`, `from_interaction_dto`,
  `conversion_protocols`, `DTOConvertible`, `DomainModelConvertible`, `group_pure_to_dto`,
  `group_dto_to_pure` and the deleted helpers; a second section for a def or call of `from_dto` /
  `to_dto` outside the non-entity models and invoices; a third for the deleted `dto_from_dict` /
  `dto_to_dict` keywords. Exit 1 on any hit: non-empty on `main`, empty on the head.
- **Names (stage 7):** the same walk over the nine stage-7 classes, the modules `user_dto`,
  `reflection_dto`, `askesis_dto`, `completion_dto`, `askesis_converters`, `search_models` and
  `dto_helpers` (as an import's module part or alias), the helpers only they read (every
  `dto_helpers` function, the four Askesis converters and `_enum_value`, `dto_to_summary`,
  `summary_to_dto`, `enum_fields_for`), and a def or call of `from_dto` / `to_dto` outside the
  invoice files. Exit 1 on any hit.
- **Live:** a pytest plugin (`-p`, on `PYTHONPATH`) that wraps the three converters,
  `dto_from_dict`, `EntityDTO.__post_init__` and `Entity._from_dto`, and records branch, calling
  line and test. It edits no source file. Over `tests/integration/` it took 35 minutes; over
  `tests/unit`, 5. The plugin was not kept; these two sentences are the recipe.
- **Backend census:** every public method under `adapters/persistence/neo4j` whose return type
  names a dict (427 on the day), filtered to those whose Cypher returns a bare node and that do
  not call the mapper (102 candidates, read by hand).
- **Vectors:** the stored-value census reads every node with `embedding` left out. Beside it, read
  `MATCH (n:Entity) WHERE n.embedding IS NOT NULL RETURN labels(n), valueType(n.embedding),
  size(n.embedding), count(*)` (read-only) and check each is `LIST<FLOAT NOT NULL> NOT NULL` of
  `EmbeddingGeometry.DIMENSION`.
- **Fields:** import every `core.models` module, then compare
  `dataclasses.fields(Entity.registered_types()[t])` with
  `dataclasses.fields(EntityDTO.registered_types()[t])` for each type.

## Appendix: worklists

Paths are under `core/services/`. Line numbers are as of `83c5ed722`.

### A1. The 27 call sites handed a property map (and the 1 handed a DTO)

| Call site | Fed by | Proof | Live calls (integration tier) |
|---|---|---|---|
| `choices/choices_search_service.py:167` `get_pending` | `get_pending_choices` | mypy | 15 |
| `choices/choices_search_service.py:198` `get_needing_decision` | `get_choices_needing_decision` | mypy | **never reached** |
| `events/events_search_service.py:206` `get_in_range` | `get_events_in_range` | mypy | 8 |
| `events/events_search_service.py:229` `get_recurring` | `get_recurring_events` | mypy | **never reached** |
| `habits/habits_search_service.py:154` `get_prioritized` | `get_active_habits_prioritized` | mypy | **never reached** |
| `habits/habits_search_service.py:525` `get_active` | `active_raw` | mypy | 141 |
| `mixins/hierarchy_read_mixin.py:91` `get_subentities` | `get_children_raw` | read | 2 |
| `mixins/hierarchy_read_mixin.py:110` `get_parent_entity` | `get_parent_raw` | read | 2 |
| `mixins/hierarchy_read_mixin.py:140` `get_entity_hierarchy` | `get_hierarchy_raw` | read | 2 |
| `mixins/hierarchy_read_mixin.py:144` `get_entity_hierarchy` | `get_hierarchy_raw` | read | 1 |
| `mixins/hierarchy_read_mixin.py:147` `get_entity_hierarchy` | `get_hierarchy_raw` | read | 1 |
| `mixins/search_operations_mixin.py:305` `search` | `text_search_raw` | read | 295 |
| `mixins/search_operations_mixin.py:356` `get_by_relationship` | `relationship_traversal_raw` | read | 9 |
| `mixins/search_operations_mixin.py:420` `search_connected_to` | `graph_aware_search_raw` | read | 5 |
| `mixins/search_operations_mixin.py:472` `search_by_tags` | `array_any_match_raw` | read | 1 |
| `mixins/search_operations_mixin.py:527` `search_array_field` | `array_contains_raw` | read | **never reached** |
| `mixins/time_query_mixin.py:137` `get_user_items_in_range_base` | `user_activity_range_raw` | read | 309 |
| `mixins/time_query_mixin.py:266` `get_upcoming` | `upcoming_raw` | read | 6 |
| `mixins/time_query_mixin.py:320` `get_overdue` | `overdue_raw` | read | **never reached** |
| `mixins/time_query_mixin.py:368` `get_active` | `active_raw` | read | **never reached** |
| `principles/principles_search_service.py:156` `get_upcoming` | `get_principles_due_for_review` | mypy | **never reached** |
| `principles/principles_search_service.py:297` `get_needing_review` | `get_principles_needing_review` | mypy | **never reached** |
| `principles/principles_search_service.py:328` `get_related_principles` | `get_related_principles_by_traversal` | mypy | **never reached** |
| `principles/principles_search_service.py:362` `get_related_principles` | `get_principles_by_category` | mypy | **never reached** |
| `tasks/tasks_search_service.py:306` `get_user_assigned_tasks` | `get_assigned_tasks` | mypy | **never reached** |
| `user/rich_context.py:73` `rich_entity_to_model` | MEGA-QUERY `entities_rich` item | read | 33 |
| `user/user_context_service.py:555` `create_tasks_from_goal_context` | the task generator (a `TaskDTO`) | read | 14 |
| `user_entry/user_entry_service.py:692` `list_exercise_entries` | `get_exercise_entries_for_user` | mypy | **never reached** |

### A2. The 69 call sites handed a finished model (deleted in stage 1)

| File | Lines (proof: m = mypy, r = read) | Reached live |
|---|---|---|
| `choices/choices_core_service.py` | 489m, 834m | 1 of 2 |
| `choices/choices_learning_service.py` | 262m | 0 of 1 |
| `choices/choices_search_service.py` | 117m | 0 of 1 |
| `events/events_core_service.py` | 266m | 0 of 1 |
| `events/events_habit_integration_service.py` | 413m, 490m | 2 of 2 |
| `events/events_scheduling_service.py` | 222m | 1 of 1 |
| `events/events_search_service.py` | 136m, 252m | 0 of 2 |
| `goal_task_generator.py` | 128m | 1 of 1 |
| `goals/_analytics_mixin.py` | 117r, 236r, 345r | 3 of 3 |
| `goals/goals_core_service.py` | 444m | 1 of 1 |
| `goals/goals_learning_service.py` | 167m, 253m, 295m | 2 of 3 |
| `goals/goals_progress_service.py` | 641m, 1378m | 1 of 2 |
| `goals/goals_scheduling_service.py` | 615m, 835m | 0 of 2 |
| `goals/goals_search_service.py` | 104m | 0 of 1 |
| `habit_event_scheduler.py` | 182m, 302m, 397m | 2 of 3 |
| `habits/_behavioral_signals_mixin.py` | 119r, 237r, 360r | 3 of 3 |
| `habits/habits_core_service.py` | 237m, 259m | 1 of 2 |
| `habits/habits_learning_service.py` | 85m | 0 of 1 |
| `habits/habits_planning_service.py` | 155m, 235m, 343m, 428m, 511m, 529m | 0 of 6 |
| `habits/habits_progress_service.py` | 188m, 271m, 346m, 378m, 520m, 537m | 2 of 6 |
| `habits/habits_scheduling_service.py` | 494m | 1 of 1 |
| `habits/habits_search_service.py` | 208m, 264m, 322m, 355m, 405m, 472m | 2 of 6 |
| `infrastructure/learning_alignment_bridge.py` | 157r, 360r | 0 of 2 |
| `infrastructure/semantic_relationship_linker.py` | 296m | 1 of 1 |
| `mixins/hierarchy_read_mixin.py` | 130r | 1 of 1 |
| `mixins/search_operations_mixin.py` | 686r, 718r, 757r | 2 of 3 |
| `principles/principles_search_service.py` | 210m, 343m | 0 of 2 |
| `tasks/tasks_core_service.py` | 755r, 846r, 879r, 1028r | 4 of 4 |
| `tasks/tasks_learning_service.py` | 83m | 1 of 1 |
| `tasks/tasks_progress_service.py` | 198m | 0 of 1 |
| `tasks/tasks_search_service.py` | 167m, 221m, 274m | 2 of 3 |

### A3. Reads that feed a direct `from_dict` (stages 3 and 4)

Stage 3 moved every row but the PathStep-in-progress read, which reads the rich context's step map;
stage 4 moved it with the rich context.

| Site | Backend read |
|---|---|
| `events/events_search_service.py:268` (`EventDTO`) | `get_events_on_date` |
| `report/activity_report_service.py:71` (`ActivityReportDTO`) | `find_by_period`, `get_for_user`, `get_history` (ActivityReport backend) |
| `sharing/unified_sharing_service.py:317`, `:374` (`EntityDTO`) | `query_shared_with_me`, `query_shared_by_me` (any type: `ENTITY_TYPE_CLASS_MAP` in the adapter; the shared-with-me list hands the page a DTO as its `entity`) |
| `askesis/context_retriever.py:726` (`PathStepDTO`) | the PathStep-in-progress read (the rich context's step map; stage 4) |
| `askesis/context_retriever.py:899` (`ResourceDTO`) | `get_cited_resources` (PathStep backend; `ps_service.py:715` reads the same rows as dicts and moves with it) |

### A4. Unit test files whose fakes hand a dict to a no-op site (stage 1)

`tests/unit/services/test_curriculum_writerless_readers.py`,
`tests/unit/services/test_habit_event_scheduling_strategy.py`, `tests/unit/test_base_service.py`,
`tests/unit/test_choices_search_service.py`, `tests/unit/test_events_search_service.py`,
`tests/unit/test_goals_search_service.py`, `tests/unit/test_habits_search_service.py`,
`tests/unit/test_principles_search_service.py`, `tests/unit/test_tasks_core_service.py`,
`tests/unit/test_tasks_learning_service.py`, `tests/unit/test_tasks_progress_service.py`,
`tests/unit/test_tasks_search_service.py`.

### A5. Candidate row reads (stage 8)

[§ Stage 8's census](#stage-8s-census) corrects this list: seven of the reads named below return
named fields, not a property map, and `traverse(include_properties=True)` was missing.
[§ Stage 8b's census](#stage-8bs-census) corrects it again: `find_prerequisite_chain` was missing,
and `get_turns` returns named fields.

A heuristic list; census again at the stage's start. Found by the backend census: a public read
whose Cypher returns a bare node, a `properties()` call or a `{.*}` projection, that does not call
the mapper and is not already in stage 2 or 3. Not verified by reading each consumer.

Entity nodes: `get_hierarchical_children_single`, `get_hierarchical_children_two_level`,
`discover_semantic_bridges`, `infer_transitive_relationships`, `query_foundational_knowledge`,
`query_relationships_by_type`, `get_entries_for_path_step`, `get_exchange_thread_raw`,
`search_by_alias`, `get_submissions_for_template`, `list_by_user` (forms),
`find_cross_domain_connections`, `get_recent_activities`, `query_vector_index`,
`query_fulltext_index`, `list_for_pathstep`, `faceted_search_raw`,
`get_batch_cross_domain_context`, and three `_lp_intelligence_mixin` reads that collect nodes.

Three of these reach a service as a node's property map that it reads by key, found by stage 4's
key census: `search_by_alias` at `ku/ku_search_service.py:84`, `faceted_search_raw` at
`mixins/search_operations_mixin.py:606`, and `query_foundational_knowledge` at
`ps/ps_graph_service.py:442` (which reads only the `uid` and reads the step again by it).

`read_entity_fields` (`ingestion_write_backend.py`) returns a projection of named properties,
keyed by uid. Its reader is `status_transitions.build_completion_events`, which builds each
completion event from those values by key. One of them is read with a tolerance the mapper does
not have. `_as_int` reads a Task's `actual_minutes` from an int, from a float (truncated), or from
a string of digits. It answers `None` for a bool or for anything else. The mapper refuses a value
of another kind in an `int` field. Found by stage 6's review and left for this stage, because it
is a read of this kind, not a conversion.

`get_hierarchy_raw` in `_organizes_mixin.py` (PathStep and UserEntry backends): ORGANIZES context
over `:Entity` nodes of any type, with no caller and no port, annotated `HierarchyContextRaw`,
which does not describe its records ([§ Stage 2's census](#stage-2s-census)).

Nodes that are not entities (the stage decides whether the rule reaches them): the four
`insight_backend` reads, the ingestion history reads, `conversation_backend.get_turns`,
`neo4j_content_adapter.get_chunks`. Each already has a typed class in `core/`: `PersistedInsight`,
`IngestionHistoryEntry`, `ConversationTurn`, `ContentChunk`. For insights and turns a function in
`core/` builds it from the property map today (`_insight_from_node` in
`insight/insight_store.py`, `_turn_from_props` in `conversation/conversation_service.py`), so the
question for the stage is whether that reading moves into the adapter, not whether a model is
declared.
