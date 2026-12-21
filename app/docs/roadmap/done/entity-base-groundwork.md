---
title: "Groundwork Before the Entity Base — Ledger"
updated: 2026-12-21
status: "done — ruled 2026-12-20, row 6 ruled 2026-12-21; six rows, all done: rows 1 and 2 measured, rows 2 to 6 built (row 6 in two PRs, the hold and the title pass)"
registered: 2026-12-20
ruled: 2026-12-20
---

# Groundwork Before the Entity Base — Ledger

**Status:** DONE, 2026-12-21. Mike ruled on 2026-12-20. One fresh context per row, in
orchestrator mode ([Working Through an Arc](../../development/ARC_WORKFLOW.md)). The **Status**
column of [§ The rows](#the-rows) is the progress ledger.
**Measured on:** `main` at `c416eb957`, 2026-12-20. Every figure below is dated and is a
hypothesis: re-measure it before relying on it.

## Why this arc exists

The DTO tier's retirement ([its ledger](dto-tier-retirement.md),
[ADR-092](../../decisions/ADR-092-one-model-one-reader.md)) saw problems it did not build, so that it
could finish what was agreed. The next piece of the simplification review of 2026-12-15 is the
`Entity` base: a Task still carries fields and defaults that came from the Ku
(`core/models/entity.py`). Before that work starts, Mike asked which of the unbuilt finds should
come first. Six do, for one of two reasons:

- **The Entity-base work would make it worse or would edit the same code.** Taking a field off a
  type makes the vault door refuse more files, and a refused file that was also renamed deletes its
  entity today (rows 1 and 6). The model's construction check is where a stored `entity_type` of
  another kind is refused, with no field named (row 4). The Entity-base work rewords many docs and
  renames `NonKuDomain` in 46 doc places, and the stale-names allowlist is anchored by line number
  (row 3).
- **Someone may be harmed today, and an arc of several weeks should not stand in front of the
  question** (rows 1 and 2).

Row 5 is a fix Mike ruled on 2026-12-17 that was not built.

## The rulings (Mike, 2026-12-20)

1. "I want you to complete all that work you have identified": the six rows below.
2. Orchestrator mode: one orchestrator session opens a fresh context for each row and holds every
   merge.
3. A find a row does not build is sorted by the findings order of
   [Working Through an Arc § Findings](../../development/ARC_WORKFLOW.md#findings-what-to-fix-what-to-file)
   and filed in the arc's one to-do file. The orchestrator uses its judgement on what a row
   resolves.

Earlier rulings the rows rest on:

- A designation with no saved vision reports no capture time: keep `None` (Mike, 2026-12-17; row 5).
- A value its model refuses fails the read ([ADR-092](../../decisions/ADR-092-one-model-one-reader.md)
  D8.1; row 4).
- Staged work is kept by default and retired only on evidence.

## The rows

| # | Row | What it does | Status |
|---|---|---|---|
| 1 | Measure: a vault file renamed and edited between two syncs | A table, measured through the sync in a test graph: does the entity keep its uid and its links. No build. Its table is the evidence for row 6. | **done 2026-12-20, no PR** (measured; [§ Row 1](#row-1-a-vault-file-renamed-and-edited-between-two-syncs)) |
| 2 | Measure: what each Claude-routed door answers when the provider refuses the call | A census of the doors, and what each answers and stores on a refused call. A fix in the same PR where a door a learner reaches records a failed call as a finished result. | **done** (#1876; [§ Row 2](#row-2-what-each-claude-routed-door-answers-when-the-provider-refuses)) |
| 3 | The stale-names allowlist is anchored by the line's text | `ALLOWED_OCCURRENCES` stops keying on a line number. The scanner's verdict on `main` is unchanged. | **done** (#1877; [§ Row 3](#row-3-the-stale-names-allowlist-is-anchored-by-the-lines-text)) |
| 4 | The mapper refuses a stored `entity_type` that names another kind | The read answers the mapper's own refusal, naming the field, where the model's construction raised a bare `ValueError`. | **done** (#1878; [§ Row 4](#row-4-the-mapper-refuses-a-stored-entity_type-that-names-another-kind)) |
| 5 | A designation with no saved vision reads `None` | Two lines leave `LifePathDesignation.__post_init__`; a test holds a stampless row at `None`. | **done** (#1879; [§ Row 5](#row-5-a-designation-with-no-saved-vision-reads-none)) |
| 6 | What a vault sync does with a file it could not store | A design question for Mike, asked with row 1's table, then built as ruled. | **done** (the hold #1880, the title pass #1882; [§ Row 6](#row-6-what-a-vault-sync-does-with-a-file-it-could-not-store)) |

The first row that opens a PR carries this ledger into `docs/roadmap/`. A measurement row's
result is written here by the next PR.

**Closed before the first row, by reading (2026-12-20).** The DTO arc asked whether
`EventsService.create_event_with_context` loses a typed description and priority, and whether
`create_recurring_instances` copies neither. Neither method has a caller under `adapters/` or
`ui/` (`git grep` of both names: `core/` only, and `core/events/knowledge_substance_events.py`
calls the first "staged, no caller"). No door reaches either, so no person's typed text is lost
today. The defect stays filed for the day one is given a door.

## Row 1: a vault file renamed and edited between two syncs

**The question.** A person renames a note in their vault and edits it before the next sync. Is it
still the same entity afterwards, with its links?

**Read on `c416eb957` (hypotheses).**

- A personal-vault file authors no uid. Its uid is derived from its owner and its path
  (`core/services/ingestion/vault_policy.py`, `hashed_uid(config.uid_prefix, owner_uid, path)`) and
  kept through its tracker row.
- `IngestionTracker.plan_moves` pairs a gone row with a new file by exact content hash. A second
  pass, `_detect_similarity_moves`, pairs a renamed and edited file by word-shingle similarity
  against the gone node's stored `content`; its docstring says candidacy is gated to the
  uid-less UserEntry world on both sides.
- Measured in #1841 (2026-12-16): a personal-vault goal file renamed with a refused value added
  answers `deleted=1`, `moves=[]`; on the `main` of that day the old entity was deleted and the
  edit stored under a new uid.

**What to measure**, through `VaultReconciler.sync` over a temporary vault directory and a test
graph (never a real vault, never the live graph). For each case: the entity's uid before and
after, whether an edge to another entity survives, `entities_deleted`, the move plan, and what the
preview says.

| Kind of file | Bare rename | Rename and body edit | Rename and frontmatter edit | Rename and a refused value | Rename and a frontmatter syntax error | Moved to another folder, unedited |
|---|---|---|---|---|---|---|
| Personal vault, an Activity file (a goal with a linked task) | | | | | | |
| Personal vault, a UserEntry (a daily note) | | | | | | |
| Content vault, a file that authors its uid (a PathStep in a path) | | | | | | |

**Hands back:** the filled table, the probe and its exact commands, and a recommendation for row 6.
If a person acting correctly loses an entity or its links in a case that needs no refused value,
that is harm today (threshold 1) and the orchestrator says so to Mike in that row's relay report.

### Measured, 2026-12-20, on `c416eb957`

Through `VaultReconciler.sync` and `.preview` over a temporary vault and a test graph, 48 cells,
run twice by the builder and once more by the orchestrator with the same verdict in every cell.
Each personal vault also held one untouched note (with a single tracked file the mass-deletion
guard answers in place of the behaviour measured). "Links" are the edges other entities hold to
the file's entity: for the goal, a task file's `contributes_to_goal` and a 🆔 task line's
`@link(goal:…)`; for the daily note, its extracted task's `EXTRACTED_FROM`; for the PathStep,
its path's `HAS_STEP` and a learner's bookmark.

| Kind of file | Bare rename | Rename and body edit | Rename and frontmatter edit | Rename and a refused value | Rename and a frontmatter syntax error | Moved to another folder, unedited |
|---|---|---|---|---|---|---|
| Personal vault, a goal with two linked tasks | same uid, links 2/2 (content hash) | **new uid, old entity deleted, links 0/2** | **new uid, old entity deleted, links 0/2** | old entity deleted, nothing stored, links 0/2 | old entity deleted, nothing stored, links 0/2 | same uid, links 2/2 (content hash) |
| Personal vault, a daily note with an extracted task | same uid, 1/1 (content hash) | same uid, 1/1 (uid claim) | same uid, 1/1 (uid claim) | old entity deleted, 0/1 | old entity deleted, 0/1 | same uid, 1/1 (content hash) |
| Personal vault, a note with no uid and no period (extra row) | same uid (content hash) | same uid (similarity 0.93) | same uid (similarity 1.00) | same uid, held (similarity 1.00) | old entity deleted | same uid (content hash) |
| Content vault, a PathStep in a path, bookmarked | same uid, 2/2 (uid claim) | same uid, 2/2 (uid claim) | same uid, 2/2 (uid claim) | same uid, held, 2/2, with a warning naming the refused file | **old entity deleted, 0/2** | same uid, 2/2 (uid claim) |

The same refused value or syntax error with **no** rename keeps the uid and every link in all
four rows. So does a body edit with no rename.

**A valid file loses its entity.** A personal goal file renamed and edited (body or frontmatter)
before the next sync is deleted and stored again under a new uid. Lost, read from the graph: both
tasks' links to the goal, the status set in the app, `why_important`, and the original
`created_at`. The person is told "1 notes removed (file deleted)" and nothing else. The task
file's link is re-drawn only when that file is next edited, and then to a uid that no longer
exists (a warning); the 🆔 line's link is not re-drawn, a forced sync included. The cause: a
personal Activity file's uid is derived from its path (`core/services/ingestion/vault_policy.py`),
the content-hash move pass pairs only an unedited file, and the similarity pass reads `:UserEntry`
on both sides (`IngestionBackend.get_entity_contents`, `_similarity_candidate_content` in
`core/services/ingestion/ingestion_tracker.py`), so no pass can find an edited Activity file.
`tests/integration/test_vault_preview_renames.py` (`uidless-task-renamed-and-edited`) asserts the
deletion as the expected answer. Inferred, not measured: the other five Activity types, which
share the uid rule. A note with no uid whose body was half rewritten is also stored under a new
uid (the similarity floor); what a real note of that kind holds was not measured.

**After the file is fixed.** A renamed goal that was refused, then fixed, is stored under a new
uid with 0/2 links, a forced sync included. A renamed daily note comes back under the same uid
(derived from its `date:`) as a new node, and its task re-links; left refused for two or three
syncs its task is not cancelled (the sweep holds over the incomplete pass). A renamed PathStep
with a syntax error, fixed, comes back under its uid; a forced sync restores `HAS_STEP`; the
learner's bookmark is gone.

**Corrections to what this section read above.** A daily note's uid is derived from its `date:`
(`periodic_note_uid`, `core/models/user_entry/user_entry.py`), not from its path. The preview
does not foresee a refusal made at the write gate (it says "ingest", or "move", and the sync
then ignores the file); it does foresee a syntax error and a refused `private:`.

**What it gives row 6.** The candidate rule holds the measured cases only once "could claim" is
defined, for three reasons. A file with a syntax error claims nothing, since no uid is parsed. A
UserEntry refused at its door is held under the parse-stage placeholder uid, which no node has,
so the real one is deleted (the open "moved daily note with a refused `private:`" case). A
refused personal Activity rename is the valid-file defect above with a refusal added: the new
path derives a new uid and nothing ties the file to the old row.

## Row 2: what each Claude-routed door answers when the provider refuses

**The question.** On 2026-12-19 the stored Anthropic key was found dead (401 on both SDK lines). Did
any door a learner reaches record or show a failed call as a finished result?

**Read on `c416eb957` (hypotheses).**

- `UnifiedLLMCaller` (`core/services/llm_caller.py`) routes a model whose name starts with
  `claude` to the Anthropic adapter. `adapters/external/llm/factory.py` builds that adapter only
  when a key is present.
- `LLMDefaults.EXERCISE_MODEL` is `claude-sonnet-4-6` (`core/constants.py`), the default of
  `Exercise.model` and `RevisedExercise.model`. `UserEntryProcessingService` calls
  `self.llm_caller.generate` (`core/services/user_entry/user_entry_processing_service.py`).
  `JournalService` holds a caller too.
- `logs/skuel_errors.log` and its rotated files hold no line naming Anthropic, `401` or
  `x-api-key` (`grep`, 2026-12-20; the newest file was last written 2026-12-10). `logs/skuel.log`
  was not read.
- The adapter retries every `APIError` three times, a 400 or a 401 included
  (`adapters/external/llm/anthropic_adapter.py`).

**What to measure.** Every door whose call can route to Claude, by where its model name comes
from. For each: what the door answers, what it stores and what it logs when the provider refuses
the call. The refusal is made by a stand-in at the `ChatCompletionPort` seam that raises the SDK's
own authentication error. No real call is made.

**What to build, in the same PR.** Where a door a learner reaches stores or shows a refused call
as a finished result (an empty report saved as a report, "no insight" for an outage), the door
answers the failure with the error pattern that door already has, proved red first. The adapter
retrying only what a second try can change (a connection error, a 429, a 5xx) may ride in if the
PR edits the adapter.

**Not given.** New page wording or a new page state; a real, paid call; a change to a model
default or to the list of supported models.

### Measured, 2026-12-20, on `c416eb957`

Every holder of a `UnifiedLLMCaller` or a `ChatCompletionPort` and every call on one was read;
each door that can route to Claude was driven over HTTP against a test graph, with the real
adapter and the real SDK receiving a 401 from a stand-in transport. No real call was made.

**Doors that can route to Claude today:** the exercise report (`POST /api/exercises/report`,
whose model is the exercise's own, `claude-sonnet-4-6` in every exercise file); the Journals
discussion and its follow-up (`POST /journals/start`, `/journals/follow-up`, the picker's
model); Askesis' answers (`POST /askesis/api/submit`, `GET /api/askesis/ask`, the picker's
model) and its count questions (always the first wired Claude model, whatever the picker says).
Every other call names an OpenAI model or holds an OpenAI-only port: the entry processing and
entry response calls, the grounding and prerequisite judges, Journals' three stages and its
batch, the eight domain AI services, the life-path vision, content enrichment, the progress
report, the DSL bridge.

| Door | On a 401 from the provider | Stored |
|---|---|---|
| Exercise report | 502, "Error communicating with Anthropic" | nothing; the entry stays submitted |
| Journals discussion and follow-up | "Could not generate a response. Please try again." | nothing; no turn appended |
| Askesis, a count question | "I couldn't compute that count right now…" | that text, as a turn |
| **Askesis, an answer with a step in progress** | **200, the text "I'd like to explore this with you, but I'm having trouble formulating my response. Could you rephrase your question?"** | **that text, as the assistant's turn** |
| **Askesis, an answer in a topic scope or with no readable step** | **200, "Based on your question about '…', here's what I can tell you:" followed by the context written for the model (workload, capacity, the step's uid)** | **that text, as the assistant's turn** |

So one surface records a refused call as a finished answer: Askesis, on both doors, for any
provider (an OpenAI 401 does the same). `LLMService.generate_context_aware_answer` turns a
failed call into the context text, and `QueryProcessor._generate_guided_answer` turns an empty
reply, a failed call included, into the rephrase text; both pipelines then record the turn. With
no adapter built at all, a Claude request from a picker is answered by `gpt-4o` and the picker
offers no Claude model; the exercise report, whose model is the exercise's, answers 502.

**The adapter on a refusal.** It never raises: it answers a failed `Result`
(`INTEGRATION_ANTHROPIC`). It retries every SDK error three times, a 400, 401, 403 and 404
included (3 requests, about 3 s); a 429, a 5xx or a connection error is 9 requests, since the
SDK retries twice inside each attempt.

**The logs.** The app last ran on 2026-12-14 and 2026-12-10; neither day holds a request to an
LLM door or a line from a refused call. They cannot say when the key died.

**Built:** Askesis answers a failed call as a failure and records no turn (#1876). The
adapter's retries are not narrowed, since the PR does not edit the adapter; that is filed.

## Row 3: the stale-names allowlist is anchored by the line's text

**The defect.** `scripts/health/stale_names.py` holds `ALLOWED_OCCURRENCES`, keyed
`{path: {(line_number, identifier): Allow(why, hits)}}`: 1,019 entries over 81 docs on
`c416eb957`, 380 of them for `docs/roadmap/done/dto-tier-retirement.md`.
`tests/unit/scripts/test_stale_names_allowed_occurrences.py` holds each entry to a real hit at
that line. A line inserted above an anchored one moves it and turns that test red, and CI's `py`
path filter does not start the unit job for a docs-only change (`.github/workflows/ci.yml`, the
`changes` job). #1868 did this to `main` with one line in `docs/INDEX.md`.

**What must hold after.**

1. Inserting or deleting a line elsewhere in a doc changes no verdict.
2. A new mention of an allowed identifier on another line is reported.
3. An extra hit on an allowed line is reported.
4. An entry that matches nothing is a finding.
5. Every entry is carried over, and the scanner reports the same set on `main` before and after.
   An entry is carried, not re-judged.
6. Each of 1 to 4 has a test with a control that was made to fail once.

The scanner's own comment records why the key is not a bare `(file, identifier)`: that key hid a
new stale mention and the audit stayed green. The recommended key is the line's own text (or a
digest of it) with the identifier. Two identical lines in one doc naming one identifier are a
case to census first.

**Not given.** A `SKIP_FILES` line for any doc (the closed DTO ledger's 380 entries stay entries);
a change to which names are stale; a change to CI's path filter.

**Docs to keep true:** the scanner's module docstring and the comment above the allowlist,
`docs/tools/HEALTH_CHECKS.md`.

### Measured and built

**Re-measured on `2eb6cc581`, 2026-12-20.** 1,019 entries over 81 docs (380, 79, 55 and 46 in
the four largest), 23 of them with `hits` above 1, 1,046 hits granted. The scanner: 75 renamed and
314 deleted identifiers, 608 Markdown files, no stale names. Nothing outside the scanner and its
audit test reads the key's shape; `docs/tools/HEALTH_CHECKS.md` showed it in an example.

**The key.** `{path: {line text: {identifier: Allow(why, hits)}}}`. The line text is the doc's line
stripped of indentation and trailing space, read as the scan reads it. `hits` counts the
identifier over every line of the doc with that text, so two identical lines are two mentions and
a third is reported. A long table row naming several identifiers is written once. `--verbose`
prints, for each line text with a reported hit, the whole entry for that text, to paste in place
of its present one.

**Identical lines.** 34 entries in 14 groups, over 7 docs, sat on lines whose stripped text is the
same as another allowed line's and named the same identifier. Each group became one entry with
its hits summed; no group's entries carried different rationales. In one doc the grouping comes
from the strip alone (lines that differ only in indentation). The table holds 999 entries on 732
line texts, 1,046 hits.

**Equality.** Through each checkout's own `main()`: the raw hits with the allowlist emptied (1,019
rows, 1,046 hits), the hits the allowlist suppresses (the same rows) and the hits reported (none)
are byte-equal on `origin/main` and on the branch. Every old entry maps to a new one with the same
rationale and its summed count; none lost, none added. The entries were re-keyed by a script, not
by hand. The comments in the table that tracked line-number re-anchoring were removed.

## Row 4: the mapper refuses a stored `entity_type` that names another kind

**The defect.** A `:Task` node holding `entity_type: 'goal'`, read as `Task`, fails in the leaf's
construction: `Entity.__post_init__` raises `ValueError` (`core/models/entity.py`). The mapper
(`adapters/persistence/neo4j/neo4j_mapper.py`) does not name `entity_type` anywhere, so the
refusal is not the mapper's `UnreadableStoredValueError`: `safe_backend_operation` logs
"Unexpected error" with no field named, and `ValueError` is one of `DATA_CONVERSION_EXCEPTIONS`
(`core/utils/exception_types.py`), so a catch of those around a read would take it for a
conversion problem. A stored value that is no member at all (`'bogus'`) is already the mapper's
refusal. `adapters/persistence/neo4j/rich_context_reader.py` guards the shape itself for this
reason.

**What to build.** The mapper's model read refuses a stored `entity_type` that is a member and
not the class's own, as a stored value, naming the field and both kinds. The rich reader's own
guard goes, since the mapper now answers it. A test proved red on old source for a read through a
backend and for the rich context.

**Census first.** Every `except` of `ValueError` or `DATA_CONVERSION_EXCEPTIONS` around a mapper
read; every answer that changes category, status or log line; whether the stored-value census
(`./dev stored-value-census`) and the integration graph census name such a node today, and after.

**Not given.** A change to `Entity.__post_init__`'s check, or to the `entity_type` default on
`Entity` (both belong to the Entity-base work); the models outside `Entity`.

### Measured and built

**Re-measured on `82fa81eb9`, 2026-12-20.** 89 production calls to a mapper model read, in 30
files; 13 read a class outside `Entity`, which has no `entity_type` field. No `except ValueError`
or `except DATA_CONVERSION_EXCEPTIONS` surrounds one: every catch that took the construction's
`ValueError` is an `except Exception`, which takes the mapper's refusal the same. No read builds a
model outside the mapper. The census matched the row, and found catches it did not name:
`EntryReportBackend`'s, below.

| Where | Before, for a `:Task` holding `'goal'` | After |
|---|---|---|
| 66 reads under `safe_backend_operation` | SYSTEM, `Unexpected error in <op>`; the log names the `ValueError`, no field | SYSTEM, the refusal's own words; the mapper's `Unreadable stored value` line, field `entity_type`, logged once |
| `EntryReportBackend`'s five reads, each its own `except Exception` | DATABASE, the `ValueError`'s text; no log line | DATABASE, the refusal's text; the mapper's line |
| the rich context's reader | its own check: left out, named in `unread_rich_nodes` | the mapper's refusal: left out, named the same, its reason the refusal's words |
| the vault door's write check | unreachable: the preparer sets the file type's `entity_type` | unreachable |
| a read as `Entity`, `UserOwnedEntity` or `Curriculum` | reads the node, `entity_type` GOAL | the same: those name no type |

**Doors.** At each door measured over HTTP in the CORE tier, before and after, the status and the
visible text are the same (`GET /api/tasks/get` 500, the task detail fragment 500, the tasks list fragment
200 with its error card, `GET /api/tasks/list` 500, `/today` 500, `/api/context/next-action` 200,
search 200 with its "could not be searched" note). What changes is the log line, the error's
internal message, and the unread node's reason, which no page renders (the admin activity
snapshot carries it).

**The refusal.** `Task '<uid>': stored entity_type='goal' is unreadable (names the kind 'goal',
not 'task')`. The rule sits in the mapper's per-field read, which the writers share, so
`to_neo4j_node` and `to_neo4j_patch` refuse to store another kind on a leaf; a class that names no
type reads and writes every member. A spelling the enum rule reads as the class's own (`'TASK'`,
`'ps'`) reads; `'bogus'` is refused by the enum rule as before; a node with no `entity_type` reads
as the class's default. Tests: `tests/unit/adapters/test_mapper_refuses_another_kind.py`,
`tests/integration/test_a_stored_foreign_entity_type_is_refused.py`.

**The two censuses.** The stored-value census, the graph-health poller and the integration graph
census now name such a node; none did before. The live graph held none when read
(`./dev stored-value-census`, 2026-12-20).
The integration graph census named one test seed that stored one, a `:LearningPath` holding
`'life_path'` (`tests/integration/test_lifepath_alignment_calculation.py`); it now stores its own
kind.

## Row 5: a designation with no saved vision reads `None`

**The defect.** `LifePathDesignation.__post_init__` (`core/services/lifepath/lifepath_types.py`)
turns a `None` `vision_captured_at` into a naive `datetime.now()`, so a learner who designated a
path and saved no vision is told the vision was captured at the moment of the read.

**Ruled** (Mike, 2026-12-17): keep `None`. Measured that day on `10081e07e`: the two readers in
`lifepath_service.py` already answer `captured_at: None` for a missing stamp, the full status
emits no vision block without a statement, and no file under `ui/` or `adapters/inbound/` reads
the field. So no page or door answer changes. Re-measure all three.

**What to build.** The two lines go; a test holds a stampless row at `None`.

### Measured and built

**Re-measured on `05470ef64`, 2026-12-20.** The dataclass is built in three places, all in
`LifePathCoreService`: `get_designation` and `designate_life_path` from the stored row, and
`save_vision` with the moment it writes. (`designate_and_calculate` builds the `query_types`
answer of the same name, which carries no capture time.) Two readers use the stamp:
`capture_vision`, whose stamp is the save's, and `get_full_status`'s vision block. The other
readers of the designation read no capture time. One writer stores the stamp,
`LifePathBackend.save_vision`, in the statement that stores the vision. The UTC migration
rewrites a stored stamp's spelling and removes none. A vault `life_path` file writes a
`:LifePath` node, not the User's vision. The live graph, read on 2026-12-20, held 3 users,
none with a vision, a stamp or a designation.

**What each door answers**, measured through the facade on both checkouts:

| Stored row | Before | After |
|---|---|---|
| a path, no vision | the designation's stamp is the moment of the read; no door carries it: the status has no vision block, `get_vision` answers `None`, the designate doors carry no capture time | `None`; no door's answer changes |
| a vision with no stamp (no writer stores one) | `GET /api/lifepath/status`'s `vision.captured_at` is the moment of the read | `null` |
| a vision and its stamp | the stored stamp | the same |

No page renders the stamp: the dashboard shows the vision's statement and themes, the alignment
page reads the status's alignment and recommendations, and the vision pages read `get_vision`,
which carries none. `POST /api/lifepath/vision` answers the moment the save wrote, before and
after.

**Tests.** `tests/unit/services/test_lifepath_designation_stamps.py`
(`test_a_row_with_no_capture_stamp_reads_none`: both stampless shapes through both designation
reads; red on old source). Two integration assertions that held on old source with no stamp
stored now fail without one, measured by storing none in `save_vision`'s statement:
`test_save_vision_round_trip` in `tests/integration/test_lifepath_designation_flow.py` and
`test_get_full_status_after_vision_and_designation` in
`tests/integration/test_lifepath_alignment_calculation.py`.

**Docs.** The `get_vision` docstring and `docs/reference/PROTOCOL_REFERENCE.md` gave the fill as
why the vision pages read no capture time. That reason is gone from both.

## Row 6: what a vault sync does with a file it could not store

**The question, for Mike.** When a sync cannot store a file (a value its field refuses, a
frontmatter syntax error, a parse refusal), what may that sync delete or retract on the strength
of the file being gone from its old path?

**What is known.** #1841 holds a refused file's identity for each uid and patches three passes
(deletion, edges, maps). Cases it does not reach were measured in that PR and are still open: a
renamed personal-vault file with a refused edit, a renamed file refused before the write gate, a
moved daily note with a refused `private:` value, a map that drops `organizes:` while its body
link moves to a refused file, a fingerprint that holds an edge never drawn. The task-line sweep
already has one rule for the same situation: it holds over any incomplete inbound pass
(`inbound_pass_incomplete`, [ADR-070](../../decisions/ADR-070-bidirectional-vault-bridge.md)).

**Ruled (Mike, 2026-12-21).** "Let's go with your recommendations for the two questions." The
two recommendations, as ruled:

- **Rule A** (what may a sync delete or retract when it could not store a file?). While at least
  one file at a new path (one with no tracker row) could not be stored, the sync holds every
  deletion and retraction, says what it held and which file to fix, and makes the deletion on the
  first sync where every new file is stored or removed. It is wider than the candidate rule (a
  sync that refused a file deletes and retracts nothing that file could claim), because a file
  with a syntax error claims nothing. Its cost: one broken new file delays that vault's deletions
  until it is fixed or removed.
- **Rule B** (should a personal Activity file keep its entity through a rename with an edit, and
  by what evidence?). Yes, by the similarity pass that already carries a note through the same
  rename, extended to personal Activity files. SKUEL writing an id into the file was not
  recommended: it writes into the person's notes, and a personal file authors no uid
  ([ADR-070](../../decisions/ADR-070-bidirectional-vault-bridge.md) Decision 11).

The similarity pass has nothing to compare for an Activity file: the node stores no body (the
scores the recommendation quoted were a note's). So the evidence went back to Mike with the
scores measured below, and he ruled the title match alone, the node's stored title equal to the
new file's title, with no new stored data: "yes, let's move forward with your recommendation"
(2026-12-21). A rename that also changes the title, and a file with no `title:` line, stay
today's deletion and are filed.

Measured on 2026-12-21 over 22 true renames (the six Activity types, each with a body, a
frontmatter or a title edit, and row 1's goal) and 8 false pairs (two files from one template, a
goal deleted while another of the same title is made, short files with no body):

| Evidence | True renames kept (of 22) | Wrong pairs (of 8) | Needs new stored data |
|---|---|---|---|
| File-text similarity, floor 0.8 | 16 | 1: two habits from one template (0.879) | yes: the file's text, on the node or the tracker row |
| The stored title equal to the new file's title | 12: every rename that keeps the title | 1: a goal deleted while another of the same title is made | no |
| Either of the two | 20 | 2 | yes |

**How the row runs.** Two PRs, the hold first. PR A builds rule A (#1880); PR B builds rule B
with the title match (#1882), in a fresh context after A merges.

### Measured and built: the hold

Measured through the sync in a test graph, on `edae87f92` and on the branch: row 6's probe (74
cells) and row 1's probe (48 cells: 40 the same before and after, and 8 changed, each a case the
table below gives for the hold). Rule A alone: keeping a renamed personal Activity file through
its fix is rule B ([§ Measured and built: the renamed file](#measured-and-built-the-renamed-file)).

| Case | Before | With the hold |
|---|---|---|
| A personal goal renamed and left broken (a syntax error, a refused value, a `uid:` line, a type a personal vault refuses, an unreadable file; a date YAML cannot build, held by the tests) | deleted with its links (0/2) | kept with its row and both links while broken; fixed back to its text, the move pass pairs it (same uid, 2/2) |
| The same goal fixed to other text | deleted in the broken sync | kept while broken; the fix stores it under the uid its new path gives and deletes the old goal (0/2): today's outcome, one sync later |
| A daily note renamed and refused (a `private:` value, a pipeline, syntax, a type a personal vault refuses, unreadable) | entry deleted, its task stamped | entry, task edge and task kept; the fix pairs it; while held, the outbound pass reports the gone note unreadable |
| A knowledge note renamed and left with a syntax error, or unreadable | deleted | kept; the fix pairs it |
| A knowledge note renamed with a refused `private:` value | paired by the similarity pass | the same |
| A content step renamed and left broken (syntax, an unknown `type:`, a personal type, unreadable) | deleted with its bookmark and path link | kept with both; the fix pairs it |
| A content step renamed with a value the write refuses | kept by the refused-claimant hold (#1841) | the same, #1841's line alone |
| An Edge YAML renamed and left broken (syntax, an unknown relationship, unreadable) | its edge deleted | the edge kept; the fix pairs it |
| A map linking a renamed, broken step, its link moved or not | the `ORGANIZES` edge and the step deleted | both kept, the map left pending; when the map also drops `organizes:`, the edge is gone for one sync and drawn again at the fix, as #1841 accepted |
| A new map whose link resolves to a row the hold keeps (`[[a]]`, with `a.md` deleted and held and `sub/a.md` stored) | links `sub/a.md` | links the held `a.md`'s entity during the hold and stays pending; the sync that deletes it links `sub/a.md` (held by the tests) |
| A `je_pro` note whose consent is withdrawn (still at its path, now walled), beside a broken new file | retracted | the same, in that sync (held by the tests, not the probe) |
| A file deleted beside an unrelated new file that could not be stored (both vaults, every refusal kind, a teacher who names no user, an Edge whose target is missing) | deleted | kept until the new file is stored or removed, then deleted |
| The same beside a new file YAML cannot build (`!!bool maybe`, `!!timestamp nope`): a deleted goal or daily note beside a new `.md`, a deleted knowledge note beside a new `.yaml` | deleted; the new file is one failed file | kept; the new file is one failed file (held by the tests). A deleted knowledge note beside such a new `.md` still stops the sync in the move pass, as before the hold |
| The same beside a valid new file, an untyped note or an empty `.md` | deleted | the same |
| The task-line sweep: a daily note deleted beside a broken new file | stamped on sync 1, cancelled on sync 2 | not stamped through three broken syncs; once the file is removed, stamped, and cancelled on the sync after |
| A renamed personal Activity file (the six types; body, frontmatter or title edit), the two false pairs, a renamed template | deleted, a new uid | the same (rule B, below) |
| `local_agent`: a renamed file the mirror could not fetch | the old entity deleted | kept; the sync that fetches it pairs it |
| `local_agent`: a changed tracked file not fetched, beside a deletion | deleted | the same (the file holds a row) |
| `local_agent`: a folder the agent's wall hides, beside a broken new file | deleted | the same, in the sync that sweeps it and in a later sync while it stays hidden (held by the tests) |
| The preview | the gone file listed to delete; an unreadable new file listed as an ingest | the sync's hold line and nothing to delete; an unreadable file listed as not ingested, with its reason; a value the write refuses, a teacher, or a missing Edge target is held by the sync without the preview foreseeing it |

**Built.** The hold is decided in one place: `IngestionTracker.plan_deletions` takes the files
the sync read (`new_files`), keeps those that hold no tracker row once the sync has stamped and
are not non-entity notes, and while one is left moves every entity and Edge deletion whose file
is gone from disk to
`DeletionPlan.held_for_unstored`, with one line naming the files (`deletion_hold_warning`). The
valves, the metadata-only cleanup, renames, owner scope and the refused-claimant hold run first,
unchanged. `batch.ingest_directory` passes the files it processed, and the files the
`local_agent` mirror listed and could not fetch (`MirrorPullStats.unfetched`, handed on by the
reconciler as `unread_files`), at its three reconcile call sites; a map linking a file the sync
could not store stays pending and spares its edges to the held entities. The preview passes the
files it would process (its projection decides which hold rows), shows the line among its
warnings, and lists a file its parse stage cannot read as not ingested. The sync result page
shows the line in its existing warnings list; no page element is new.

**Left filed** (in the arc's to-do file): a deleted goal's links are not reported; the one-file
vault whose only new file is unreadable (the global valve decides first); LifePath has the same
rename defect, outside "Activity"; the preview does not foresee a refusal decided at the write;
`docs/guides/ACTIVITY_TEMPLATE_AUTHORING.md`'s sentence on a renamed template; the
`is_non_entity_note` docstring; a tracked file edited to claim a gone uid and broken before the
write gate; the outbound pass's `read_note failed` line for a held note (the same line the
mass-deletion valve's kept notes give); on `local_agent`, a renamed file whose fetch failed
where the mirror still holds an untracked loose note at that path (the stale copy reads as a
non-entity note, so nothing is held: the entity is deleted, as before the hold); a file with
a date YAML cannot build (`2026-02-30`) is reported at the `format_detection` stage with the
suggestion to use a `.md` or `.yaml` extension.

### Measured and built: the renamed file

Measured through the sync in a test graph, on `735672ea7` and on the branch: this PR's probe
(65 cells: 26 changed, 39 the same), row 1's probe (48 cells: 4 changed, its goal renamed with a
body, a frontmatter or a refused edit, and the task file edited after it) and row 6's probe (74
cells: 17 changed, each a renamed personal Activity file that keeps its title, or the ruled
wrong pair). No cell outside the designed set changed.

| Case | Before | With the title pass |
|---|---|---|
| Each of the six Activity types renamed with a body or a frontmatter edit, its title kept | deleted, a new uid; the preview lists it to delete | `old → new (same title)` in the preview and the sync; same uid |
| A goal with two linked tasks, renamed and edited | deleted with its links (0/2), its status and the reason set in the app | same uid, 2/2, status and reason kept |
| The same goal renamed with a value the write refuses, then fixed to other text | held by rule A; the fix deletes it (0/2) | paired before the write (the preview agrees), the refusal reported each sync, nothing held; the fix keeps it (2/2) |
| The same goal renamed with a syntax error, an empty `uid:` line or a date YAML cannot build, then fixed to other text | held while broken; the fix deletes it (0/2) | held while broken (no title can be read, or the file has a `uid` key); the fix pairs it (2/2) |
| A YAML goal renamed and edited; a `.md` goal rewritten as `.yaml`; a goal whose title came from its file name, given a `title:` line equal to it | deleted, a new uid | paired |
| A goal renamed and edited beside an unrelated new file with a syntax error | held, then deleted when the broken file is removed | paired; nothing held |
| A task file renamed and edited, its goal link dropped later | a new task | same uid; the drop retracts the link through the carried fingerprint |
| `local_agent`: renamed and edited, the new file not fetched | held, then deleted at the fetch | held, then paired at the fetch |
| Ten goals moved to another folder and edited; the same with one retitled | deleted=10 | 10 paired; 9 paired and 1 deleted |
| **A goal deleted in the sync that another goal of its title is made** (the ruled wrong pair) | the old goal deleted, a new one made | the new file takes the old goal's uid, status and links |
| A title edit (each type), a change only in case or spacing, no `title:` line, a `name:` line, a title changed in the app | deleted, a new uid | the same |
| A tie: two gone of one title, two new of one title, or two new where one has a `uid:` line | deleted (the last held by rule A on the refused file) | the same |
| Across types or against a note: a gone task and a new goal, a gone note and a new goal, a gone goal and a new note | deleted, a new entity | the same |
| A gone file still on disk behind the allowlist, or under a folder the agent hides, with an edited copy of its title elsewhere | deleted | the same; a byte copy (the hash pass) and an edited note (the similarity pass) are paired as before |
| Each type renamed unedited; a goal edited in place; a template's two habits | as recorded | the same |

**Built.** The move pass (`IngestionTracker.plan_moves`) runs a third pass after the hash and
similarity passes, in a personal vault only: `_detect_title_moves` reads each new file's type
and `title:` (`_activity_title`), keeps the gone rows that may have been renamed (the hold's
`_may_be_renamed`, now given a path), and reads the gone nodes' labels, owners and titles
(`IngestionBackend.get_rename_identities`: the link-edge guard's two statements and a title
read) only when some new file is a destination and some gone row a source. A pair is made only
for a node the parse keeps the uid for: `keeps_tracked_uid`, taken out of `personal_file_uid`,
which both call. The batch passes the agent's wall (`wall_folders`) to the pass; the preview
passes none, so on `local_agent` it can show a `(same title)` move for a gone file under a hidden
folder where the sync deletes. `FileMove.same_title` gives the line its ` (same title)`. No data
is stored that was not before. A moved file keeps the uid its old path gave, by either pass, so
a file at that path whose tracked identity the parse does not keep skips every uid of its path's
sequence that a row at another path holds (`vault_policy.read_uids_held_elsewhere`, read for each
type whose uid the parse could derive for the file); its own row never moves it on. A failed
title read keeps the hash and similarity pairs and warns in a fixed text, as a failed move pass
does; the preview fails instead.

**Left filed** (in the arc's to-do file): a rename that also changes the title, and a file with
no `title:` line, are still deleted and re-created; the preview's `local_agent` `(same title)`
line for a gone file under a hidden folder; the hash and similarity passes carry a walled or
hidden gone row's entity to a copy at an open path; a title YAML reads as a date is not paired;
a moved file whose tracker row is lost is made again under its new path's uid, the earlier node
left until it is removed (a file that has not moved and took its path's first uid derives the
same one); the title pass reads a file with the default size limit, not the configured one.

## What this arc does not take

Left for the Entity-base work, because it changes the same thing: the stored-value census not
reading `embedding`, `Interaction`'s generated `repr`, and the prerequisite-chain read that turns
a step into a dict (all three settle when the vector leaves the model); an absent `created_at` or
`updated_at` reading as the moment of the read; a Ku with no stored domain shown as `knowledge`;
the class tree in CLAUDE.md and the package tables in `docs/architecture/MODEL_ARCHITECTURE.md`.

Left as filed: the design for a failed read shown as nothing, the staged methods with no
registration, the reads with no door, the create forms' page questions, and the rest of the DTO
arc's finds.
