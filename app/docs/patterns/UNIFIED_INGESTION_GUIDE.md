---
title: Unified Ingestion Implementation Guide
updated: 2027-01-02
category: patterns
related_skills: []
related_docs:
- /docs/decisions/ADR-014-unified-ingestion.md
- /docs/decisions/ADR-054-user-entry-unified-submissions.md
---

# Unified Ingestion Implementation Guide

The "hips" of SKUEL - stability through clarity. Connects content (MD/YAML) to the knowledge graph (Neo4j).

**Decision context:** See [ADR-014](../decisions/ADR-014-unified-ingestion.md) for architectural decisions.

---

## Minimum frontmatter to be ingested

The vault is a mixed authoring space — a file **opts in** to ingestion; anything without the opt-in is a plain note. For a `.md`/`.yaml`/`.yml` file to become a graph entity, its YAML frontmatter (markdown) or YAML body needs:

1. **`type:` — non-empty, an accepted entity type.** One of: `ku`, `ps`, `lp`, `exercise`, `resource`, `user_entry`, `task`, `goal`, `habit`, `event`, `choice`, `principle`, `group`, `lifepath` (aliases like `lesson`/`pathstep`/`learningpath` also resolve — `TYPE_MAPPING` in `core/services/ingestion/detector.py`) — each in the vault that holds it (§ What a personal vault may hold, § What the content vault may hold); an `interaction` is recorded by the app and synced by no vault. No `type:` (or an empty one) → non-entity note, skipped. **A frontmatter fence that does not parse is NOT a non-entity note** — authoring `---` is the opt-in gesture, so a fence whose YAML is broken is a broken opt-in and is reported (`parsing` stage) rather than set aside; a file with no fence at all stays a plain note. Two exceptions/rejections: `moc: true` ingests without a type (as a PathStep — see § MOC files; a personal vault refuses it, § What a personal vault may hold), and the retired strings `je_input`/`je_output`/`exercise_submission` (ADR-054) and `expense`/`finance` (ADR-052) are rejected with a pointer, never aliased.
2. **The type's required fields** — see § Entity Configuration for the full table. Most types need only `title`, which auto-falls back to the filename (`name:` is accepted as an alias). Notable extras: `exercise` → `instructions` + `teacher` (§ An exercise names its teacher), `principle` → `statement`, `group` → `name`; `user_entry` files additionally need an explicit `pipeline:` (door-level rule, § UserEntry YAMLs).
3. **`uid:` is optional — and a personal-vault file never has one.** In the content vault, omit it to take `{prefix}.{filename}` (only when the filename stem is one uid segment — § UID Format Validation); if declared, it must be non-empty and fit the uid grammar with the type's prefix (`ku.` for a Ku, `ps.` for a PathStep, etc.). An empty `uid:` line is never silently replaced with a generated one — the file is ignored with that reason. A personal-vault file with a `uid:` line is ignored with a reason telling its author to remove it; a personal Activity or life-path file takes its own `{prefix}_{16 hex}` (`hashed_uid` of its owner and path) and keeps it through its tracker row (§ What a personal vault may hold). **A `user_entry` without a `uid:` differs:** it resolves to a derived periodic uid (`periodic_note_uid` — § Optional field: `uid`), the tracker's prior path-keyed uid, or a minted random `ue_` uid — never `{prefix}.{filename}` (§ Optional field: `uid`, § Path-keyed identity).

4. **Registered enum fields must use the field's vocabulary.** Every field in `ENUM_FIELD_TYPES` (`core/models/enum_field_registry.py`: `status`, `event_type`, `learning_level`, `sel_category`, ...) is membership-checked by `validate_entity_data` after preparation. The preparer first resolves everything the read boundary sanctions (`canonicalize_enum_values`, mirroring `read_enum_value` — #513/#536): casing (`BEGINNER` → `beginner`), each enum's own `from_string` aliases (`status: pending` → `draft`, stored canonical — aliases are input-only), and the authored absence marker `none` on enums without such a member (`sel_category: none` → property dropped; deliberately-unassigned is valid). A value outside all of that (`event_type: practice`, `learning_level: grandmaster`) rejects the file with the full member list in the reason. **Vault-independent** (unlike dangling MOC links, whose posture varies by vault): an unsanctioned value is a content fault in the file itself and never becomes valid later — persisted, it would hide from every exact-match filter until a data migration (the 2026-08 `event_type` cleanup). The read refuses the same value (`UnreadableStoredValueError`, so every read of the node would fail), which makes this door the place a stray is stopped before it is stored. **`user_entry` files are exempt** (the same shape as their `uid:` exemption in criterion 3): their ADR-054 branch owns their frontmatter with its own alias-aware parsers (unknown pipelines/statuses still fail loudly there), so the gate never runs for them on any door.

5. **`status:` must be legal for the entity type, not merely a real status.** Membership (criterion 4) and legality are different questions: `completed` is a real `EntityStatus` and is not in `EntityType.PRINCIPLE.valid_statuses()`, and `draft` is not in `EntityType.EVENT`'s. `validate_entity_data` refuses both, naming the legal set — the same per-type check the status-guarded write applies (`validate_status_target`, ADR-087), called here because the bulk vault upsert bypasses that write. Same severity as criterion 4 (content fault, ignored with a reason), same `user_entry` exemption and the same reason for it, and the same reading of absence — the `none` marker and an empty `status:` line prepare to null, which is not a value to judge (the entity reader supplies the type default for a status that was never stored); `group` and the other `NonEntityDomain` types have no `EntityStatus` lifecycle and are skipped. The legal set per type is tabulated in § Entity Status of [the YAML authoring guide](../guides/YAML_AUTHORING_GUIDE.md).

   **`domain:` is a category.** `domain` is read before criterion 4's membership check: a system domain (`knowledge`, `tasks`, `finance`, …) is a member of `Domain` and is refused all the same, and so is any other word, with the list a category may come from. A file's `domain:` is one of the subject areas (`Domain.subject_areas()`), on every type, the rule the Goal and Choice requests hold (`Category`). `domain: none` is no category and clears a stored one; a file with no `domain:` line leaves the stored value as it is. Same severity and the same `user_entry` exemption.

6. **An online event needs a URL, and an Activity Template must meet the rules of what it spawns.** A vault `event` file is written past the Events service and a template's spawn builds its instance directly, so neither passes the create request a user's own create passes (ADR-091 S8: the vault is the one template door); `validate_entity_data` holds both files to that request's rules: an `event` or `event_template` file with `is_online: true` needs a non-empty `meeting_url`, and each text field a template's spawn copies fits the cap the instance's create request sets on it (`copied_text_caps` in `core/services/ps_engagement/_spawn_orchestrator.py`, derived from the request models and the spawn's copy set). Same severity as criterion 4 (content fault, ignored with a reason naming the field).

Standalone edge files use `type: edge` + `from`/`to`/`relationship` instead (§ Edge Ingestion).

Files that fall short are **ignored and reported with a per-file reason** on every sync — never treated as sync errors. See § Ignored files vs sync errors.

### What a personal vault may hold (ADR-070 Decision 11)

A personal vault belongs to one user, so a file in it may write only that user's graph:

| A personal vault ingests | A personal vault refuses (ignored-with-reason) |
|---|---|
| `task`, `goal`, `habit`, `event`, `choice`, `principle` | Edge files (`type: Edge`) — link your own entities with `connections:` |
| `user_entry` — journals, daily notes, fulfilled assignments, knowledge notes | Group files — content vault only |
| `life_path` — owned by the vault's owner, whatever its `user_uid:` says | every curriculum type: `ku`, `path_step`, `learning_path`, `exercise`, `resource`, the six `*_template` types |
| | `interaction` — recorded by the app as a learner works; no vault syncs it |

- **Identity.** A uid-less personal Activity or life-path file takes `{prefix}_{16 hex}`,
  the hex a hash of its owner and path (`personal_file_uid`), and keeps it through its tracker row — a re-sync, a
  rename and a retried file land on the same entity, and two users with the same filename hold
  two entities. A moved file keeps the uid its old path gave, so a file at that path whose
  tracked identity the parse does not keep (no row, a row of another type, a node deleted in
  the app, a node someone else holds) takes the first uid of its path's sequence —
  `hashed_uid(prefix, owner, path)`, then `…, "1"`, `…, "2"` — that no row at another path
  holds (`read_uids_held_elsewhere`), never the moved file's entity; its own row never moves it
  on. A file whose row is lost derives its uid again: the same one when it has not moved and
  took the first uid of its path's sequence (a later one, while the uids before it are still
  held elsewhere). A moved file whose row is lost is made again under its new path's uid, and
  the earlier node stays until it is removed.
  A personal file never authors a `uid:` line: uids share one namespace across every user and
  the curriculum, so one is refused (ignored-with-reason: "a personal file never sets its own
  uid — remove the 'uid:' line …") by every door and the preview.
- **Ownership never changes — in any vault.** A file whose uid names a node someone else owns
  is refused: "uid '…' is already in use by an entity this vault does not own". Nothing is
  written to that node, and deleting the file later deletes nothing of it.
- **Links.** A personal file's frontmatter targets (`connections:` …) are its owner's or
  unowned published content (a shared Ku with no `publication_state`, or one marked
  published). Any other target — another user's, a uid that names nothing, the wrong kind, a
  Ku marked `publication_state: draft` — draws no edge and is warned in the same words:
  "relationship target '…' does not exist — edge not created".
- **Maps.** A personal MOC is any of the types above with `moc: true` (in practice
  `type: user_entry` + `pipeline: knowledge`); its body links resolve within the same vault.
  A `moc: true` file with no `type:` is a PathStep and is refused with that hint.
- The sync preview lists each refused file in the sync's own line (`would_ignore_*`): it runs
  the sync's parse stage, where the refusal is decided.

### What the content vault may hold (ADR-070 Decision 11)

The content vault is curriculum's one door (ADR-091) and no learner's vault, so it refuses what
a personal vault holds — the mirror of the table above:

| The content vault ingests | The content vault refuses (ignored-with-reason) |
|---|---|
| every curriculum type: `ku`, `path_step`, `learning_path`, `exercise`, the six `*_template` types | `task`, `goal`, `habit`, `event`, `choice`, `principle` — the reason names the step's practice, the matching `*_template` type |
| `resource` | `user_entry` — the reason names a personal vault, or removing the `type:` line to keep the file as a plain note |
| Edge files, Group files (owned by the account the vault acts as) | `life_path`; `interaction` — recorded by the app, no vault syncs it |

A type no file can hold (`entry_report`, `revised_exercise` …) is reported in either vault as an
unsupported type.

### Publishing curriculum: `publication_state` is the one switch (ADR-091 S7)

A content-vault curriculum file (`ku`, `path_step`, `learning_path`, `exercise`) is
published or a draft by its own `publication_state:` frontmatter line. There is no publish
button in the app.

| The file says | The node holds | Learners |
|---|---|---|
| `publication_state: published` | `published` | the content is listed and searchable |
| no `publication_state:` line, ever | no property | the same: absent reads as published |
| `publication_state: draft` | `draft` | withheld from listings and search (`build_publication_clause`) |
| `publication_state: none` | no property (removed) | as absent |

- **A draft is unlisted, not locked.** A direct link still opens it, and a learner who was
  already working on a step when it became a draft keeps it in their own lists.
- **Deleting the line does not publish a draft.** A sync never removes a stored property
  for a key the file no longer has, so the node keeps `draft`. To publish, write
  `publication_state: published` (or `none`) and sync.
- **`status:` is lifecycle, not publication.** A PathStep's `status` defaults to `active`;
  `status: draft` does not withhold it from anyone, and `published` is not a status.

### An exercise names its teacher (ADR-091 S3)

Every `exercise` file carries `teacher:` — one user uid, naming a user with the TEACHER role
or higher. Ingestion writes it as `(Exercise)-[:REVIEWED_BY]->(User)`, never `OWNS`: the
exercise stays ownerless. A learner's feedback request on the exercise (or on a revision of
it) goes to that teacher directly (`SUBMITTED_TO_TEACHER`), and the exercise is in that
teacher's exercise list (`GET /api/teaching/exercises`) and dashboard count.

| The file | The sync |
|---|---|
| `teacher: user_{16 hex}`, a teacher or admin | writes the edge |
| no `teacher:` line | refuses the file — a missing required field, listed with the file's name |
| `teacher:` names no user, or a user below TEACHER, or is not one uid | refuses the file — a sync error naming the file (stage `exercise_teacher`) |
| `teacher:` changed | moves the edge on the next sync (the old one is retracted with the file's authored edges) |

Both ingest doors check the uid before anything is written
(`core/services/ingestion/exercise_teacher.py`).

---

## Default Vault

The default ingestion folder is `/home/mike/0bsidian/0vault/` (the Obsidian vault). This is where Ku YAMLs (`ku_*.yaml`), PathStep YAMLs (`ps_*.yaml`), Exercise YAMLs (`exercise_*.yaml`), edge YAMLs (`edges/edge_*.yaml`), and markdown content files live. Configurable via `INGESTION_PATH` env var.

### No request-supplied paths

No HTTP route takes a path to ingest. The reconciler resolves what it walks from the vault
descriptors built at composition (`VaultRegistry`: the content vault at `INGESTION_PATH`,
the personal vault at `VAULT_ROOT`, member vaults under `SKUEL_USER_VAULTS_ROOT`), so an
admin session — compromised or not — cannot point ingestion at `/etc` or `/root`.
Programmatic `ingest_file` / `ingest_directory` calls take a path and are governed only by
the fail-closed sync wall (§ Vault Sync Privacy Wall) — keep ad-hoc paths to scripts you
trust.

## Quick Start

```python
from core.services.ingestion import UnifiedIngestionService

service = UnifiedIngestionService(driver)

# Ingest a single file
result = await service.ingest_file(Path("ku_machine-learning.md"))

# Ingest the default vault
stats = await service.ingest_directory(Path("data/vault"), pattern="ku_*.yaml")

# Ingest a directory (full ingestion)
stats = await service.ingest_directory(Path("/docs"), pattern="*.md")

# Incremental ingestion - skip unchanged files (recommended for large vaults)
stats = await service.ingest_directory(
    Path("/docs"),
    ingestion_mode="incremental",      # Skip files with unchanged content hash
    validate_targets=True,        # Validate relationship UIDs exist
)

# Acting-user hint (owner is resolved from the vault descriptor for the path)
result = await service.ingest_file(Path("task_example.yaml"), user_uid=UserUID("user_5f2c8e1a9b3d7046"))
```

---

## UserEntry YAMLs (`type: user_entry`) — ADR-054

`UserEntry` YAMLs take a dedicated path: `ingest_file()` detects
`type: user_entry` and delegates to
`core/services/ingestion/user_entry_ingestion.py`, which builds a
`UserEntryCreateRequest` and calls `UserEntryService.create_entry()` —
the same method the Submit page (`/submissions/submit`) uses. Both front-ends share the
Interaction audit, TRANSFORMS edge, sharing fan-out, and compensation
delete.

### Required field: `pipeline`

Every UserEntry YAML must declare a pipeline. One of:

- `none` — persisted as-is, no downstream processing.
- `teacher_review` — a submission for teacher feedback. **Not a vault pipeline:**
  a vault note is a draft (§ Vault notes are drafts), so a vault file declaring it
  is refused with guidance — set `status: submitted` instead, and the frozen copy
  is the feedback request. Only a script's relative path files one directly.
- `llm_summary` — sent to the LLM for a structured summary.
- `extract_activities` — DSL-parsed into real activities (the `/submissions/sync`
  daily-note path, ADR-069). Used by `periodic_notes/`.
- `knowledge` — "developed files": the user's own vault notes in the
  `knowledge/` doorway (or a frontmatter-consented `je_pro/` file — ADR-073
  amendment), shared to teach SKUEL about them. Persisted as-is (no
  processing) and, unlike `reference`, surfaced in the personal-notes context
  digest that informs UserContext. Not counted as a learning-loop submission.
- `reference` — RESERVED for the planned per-user *stored* journal-exemplar
  layer; no producer today. `je_raw/`/`je_pro/` exemplars are read off disk,
  never ingested as REFERENCE (ADR-073 §4).

Audio pipelines (`transcribe`, `transcribe_and_structure`) are not
valid in YAML-ingested UserEntry files.

### Optional field: `audience`

`audience:` declares who a submission is for, in the one vocabulary every door speaks
(`AudienceSpec`, `core/models/user_entry/audience.py` — ADR-088): one value or a list.
**On a vault note it does nothing until `status: submitted`** — the note is a draft, never
submitted or shared, and the audience is the frozen copy's (§ Vault notes are drafts; a draft
that declares one syncs with a warning saying so). When omitted, the copy goes to `teachers`.
Keywords are case-insensitive; the part after the colon is kept verbatim, except a username,
folded to lowercase as sign-up stores it (it matches `User.title`). Accepted values:

| Value | Meaning |
|-------|---------|
| `teachers` | A **feedback request** (`SUBMITTED_TO_GROUP`, ADR-088 §2) — with an exercise, to the exercise's teacher directly (`SUBMITTED_TO_TEACHER`): the teacher its vault file names (ADR-091 S3); without one, to every group they are a student of — read by those groups' teachers, never their members. A vault note's copy is filed on `teacher_review` when its audience names a teacher (`teachers` / `teacher:`), otherwise on `none`. A request that would reach no teacher is refused before the write. |
| `teacher:<group_uid>` | A feedback request to that one group's teachers (the per-teacher route). |
| `group:<group_uid>` | A **share** (`SHARED_WITH_GROUP`) with exactly one group — every member and owner may open it. Always a share, never a feedback request. |
| `user:<username>` | A **share** (`SHARES_WITH`) with one person who shares a group with you (R8 — co-membership through the default group counts only via its owner). An unknown and a non-co-member username get one not-found. |
| `public` | Set `visibility=PUBLIC` (portfolio, TEACHER-gated). |
| `private` | No links — exclusive: combined with any other value it is a parse error. With `status: submitted` it is a sync error — nothing to submit to. |

A `private: true` note cannot be shared (`group:` / `user:` / `public` are refused); it may still
ask for feedback — its copy carries the flag. A note on a private pipeline (`reference`) likewise
may ask for feedback but its copy is never shared.

Legacy aliases `je_input` / `je_output` / `exercise_submission` are
**rejected** with an ADR-054 error (no compat shim — One Path Forward).

### Optional fields: `status`, `description`, `ownership`

The door does not silently drop authored frontmatter it understands:

- **`status:`** — parsed via `EntityStatus.from_string` (case-insensitive,
  alias-aware: `in progress` / `in process` → `active`, `done` →
  `completed`, …). Unrecognized values **fail the file** with the accepted
  list — never silently replaced. Omitted/empty → the pipeline default
  (`submitted` for `teacher_review`, `active` otherwise). Re-syncing an
  edited `status:` updates the node in place (deterministic-uid upsert).
  **On a vault note, `status: submitted` is the submit signal** — it files a
  frozen copy, and the note itself stays `active` (§ Vault notes are drafts).
  **`teacher_review` exception** (a script's direct submission): status is
  service-owned there (the review workflow is the only writer after create)
  — any authored value other than a truthful `submitted` fails the file, so
  a submission can't be created pre-`completed`/`archived` to fake or dodge
  review.
- **`description:`** — flows onto the node's `description` field.
- **`ownership:`** (alias: `user_uid:`) — a *consistency check*, not a
  transfer: ownership is always stamped from the syncing user. The declared
  value is the syncing user's uid (`user_3f9a0c41d2e87b65` — a username is
  not a uid and never becomes one); a mismatch fails the file honestly
  instead of the entry being claimed by whoever ran the sync. Omitted → no
  check.

### Optional field: `private` (companion-retrieval opt-out — canon P3)

`private: true` marks a note the journal companion must never draw on:

- The note is **never embedded and never chunked** — no entity vector, no
  `:ContentChunk` subtree exists for it (structural unreachability), and every
  companion-retrieval Cypher additionally carries a hard
  `coalesce(private, false) = false` exclusion (belt and suspenders).
- **Flip semantics:** editing a synced note to `private: true` retracts on the
  next sync — the upsert null-removes the entity embedding and the ingest
  door's unconditional chunk step takes the clear path (deletes the stale
  `:Content`/`:ContentChunk` subtree). Removing the marker restores
  retrievability on the next sync the same way. Retraction depends on the flip
  landing on the **same node**: this holds for authored/periodic uids and, via
  the path-keyed identity above, for uid-less notes too (before that fix a flip
  minted a fresh private node and the old public copy kept its chunks).
  The same re-sync takes back the knowledge links grounding inferred from the
  note: every `inferred` `APPLIES_KNOWLEDGE` edge is deleted and its Ku recorded
  in `grounding_rejected_ku_uids`, so a note marked public again is grounded
  afresh but never re-linked to those Kus (`UserEntryBackend.upsert`). A link the
  owner named with `@ku` stays — the text holds it.
- **A request still waiting at the flip is dropped:** the embedding worker reads, once
  per batch, which notes (and chunk parents) are private now or gone (a deleted
  note may have been marked private first), and drops their entity and chunk
  requests before any text is sent, unretried; the embedding store
  refuses a private note whoever calls it. A request whose text is already being
  embedded when the flip lands is sent, and its vector is not stored. When that
  read fails, the worker sends no note's text that pass (fails closed).
- **Default retrievable:** an absent marker means the (knowledge-pipeline)
  note participates in companion grounding.
- **Scope:** it gates what the machine reads (the vector, chunks, grounding,
  companion retrieval) and sharing: a private note cannot be shared (a
  feedback request still can; § Optional field: `audience`). Orthogonal to
  `je_use` (ingestion consent). The owner's own reads still show a private
  note: their entry list (`GET /api/user-entries`), `/submissions/knowledge`
  and the by-uid read (`GET /api/user-entries/get`). No door offers an owner a
  search of their entries.
- Must be a genuine YAML boolean — a quoted `"true"` **fails the file** (an
  authored privacy intent is never silently ignored).

**Backfill campaign:** after a deploy that introduces chunking or changes the
marker's mechanics, run `./dev vault-sync --user <uid> --force` — force
re-processing pushes every knowledge note back through the chunk step (and the
clear path for private ones); the in-process drain embeds the new chunks.

### Optional field: `uid` (deterministic upsert)

Every vault note carries a uid, so the service **MERGE-on-uid upserts** it:
re-ingesting an edited file updates the existing node in place rather than
duplicating it. The uid is the authored `uid:`, else the derived periodic uid
below, else the note's path-keyed identity (§ Path-keyed identity — minted on
its first sync). `created_at` is preserved across re-syncs; `updated_at` and
content are refreshed; the vector and what is stored beside it are the embeddings
writer's (no model names them) and are left alone (a re-sync never blanks a note's vector — ADR-074 §8). A declared
`fulfills_exercise_uid:` does not change this: the note stays a living draft
and its frozen copy is the turn-in (§ Vault notes are drafts). Only a
script's relative path, with no `uid:`, is created fresh. An authored `uid:`
naming one of your own submissions — a turn-in, a filed copy, a feedback
request — is refused (ignored-with-reason on `uid`): a submission is never
edited in place, and the upsert's own statement enforces it.

**Periodic notes** (`entry_kind: daily | weekly | monthly | quarterly | yearly`) get a
deterministic UID automatically — no explicit `uid:` needed:

| `entry_kind` | frontmatter field (the period key you author) | `metadata.period_key` stamped |
|--------------|-----------------|-----------------|
| `daily` | `date: 2026-06-28` | `2026-06-28` |
| `weekly` | `week_of: 2026-W26` | `2026-W26` |
| `monthly` | `month_of: 2026-06` | `2026-06` |
| `quarterly` | `quarter_of: 2026-Q3` | `2026-Q3` |
| `yearly` | `year_of: 2026` | `2026` |

The uid is `periodic_note_uid(kind, owner, period_key)` — `ue_` and 16 hex digits
hashed from the three (`uid_grammar.hashed_uid`), so it is opaque: the kind and the
period ride in the note's metadata (`entry_kind`, `period_key`), where every reader
takes them.

Author the period key in exactly the form shown — each is parsed by exactly one
kind, and the four written forms overlap (`2026-Q3` and `2026-W32` share a
shape; `2026` is a prefix of all of them). A key in the wrong form ingests, but
nothing can resolve its period — the note's navigator centres on the current period instead. YAML types are
normalized where it is unambiguous: `date`/`month_of` coerce to dates and are
truncated back (`month_of` to `YYYY-MM`), and `year_of` is accepted as an int,
a string, or a date. Omit the field entirely and the note falls through to
path-keyed identity rather than guessing at "the current quarter", and carries no
`period_key`.

This is the same UID the calendar routes use, so vault-synced daily notes
resolve to the correct SKUEL journal page automatically.

No vault note authors a `uid:`: a personal vault refuses the line, and the
content vault refuses the note (§ What the content vault may hold). The
*derived* periodic uid is built by the door, never authored; a periodic note
needs no `uid:` line at all. A file outside every vault (a script over a path
no vault governs) may author one, which persists verbatim and is read against
the uid grammar like any other type's — the `ue.` prefix, `ue.{slug}` or
`ue.{ns}.{slug}` — so a colon-spelled `moc:worldview` is refused.

### Path-keyed identity for uid-less vault entries

A vault note with **no** authored `uid:` and no periodic `entry_kind:` still
gets a stable identity — from its **file path**. On first sync the door mints a
random `ue_<...>` uid; the ingestion tracker records the `path → uid` row (the
same row that drives deletion propagation). Every later sync of that path
resolves the prior uid and reuses it, routing the note through the
**MERGE-on-uid upsert channel** so an edit updates the node in place instead of
orphaning it. Path *is* identity — the deletion contract and the update
contract now agree.

Resolved once at `UnifiedIngestionService.ingest_file`'s USER_ENTRY branch
(both ingest doors converge there, so the reconciler sync path is covered) and
passed to `build_user_entry_request`, which honors it when:

- there is no authored/periodic `uid:` (an explicit identity always wins; a
  bare or empty `uid:` is none) — with or without `fulfills_exercise_uid:`,
  since a vault note is always a living draft and its copy is the turn-in;
- the path is absolute — scripts and tests pass a relative path, and the
  service mints a fresh uid for each of their entries.

A tracked uid that names a frozen submission (a turn-in, a `teacher_review`
node or a filed copy) is never reused: the note mints a fresh living node
rather than upsert its edits onto what the teacher was handed.

A note that persisted but must be retried — its frozen copy was not filed,
its extraction failed, or a vault edit of a 🆔 line was refused — is recorded
in a **pending** tracker row (`IngestionTracker._pending_row`: its uid and
its real hash, with `file_mtime` set to `PENDING_MTIME`, 0). Smart mode never
skips a pending row, so the next sync re-ingests the file, and it does so on
the uid the row holds — a first sync's minted uid is never lost to a retry.
The real hash keeps a rename before the retry recognisable as a move. A
pending row that cannot be written is itself a sync error (stage `tracking`).
A sync writes its rows in one statement; when that fails, the error says so and
the sync deletes nothing, since the rows still say what they said before it.

A note the outbound half of a personal-vault sync has changed (a 🆔, `[x] ✅ date`,
an un-check) is pending too (`IngestionTracker.mark_pending`, which sets that row's
`file_mtime` and records the post-write `written_hash` while keeping its last-ingested
`content_hash`, and makes no row). An owner's undo of the write restores the very
bytes `content_hash` names; the next sync reads the note all the same, and the edit
reaches the task instead of being written over. If the note is renamed before that
sync — whether keeping SKUEL's write (`written_hash`) or undoing it (`content_hash`) —
exact-hash move detection recognises either hash 1:1 and preserves the note's identity.
The next normal ingest stamps the row as usual and clears `written_hash`, so the sync
after it skips the note. On `local_agent` nothing is marked, and such an undo
is still written over (ADR-070 Decision 4, amendment 2026-12-29).

**Renames preserve identity too.** A file whose uid is in the authored shape
— its `uid:` line, or (content vault) its file name — names its identity by
itself: a renamed file with the same `uid:` claims it, the moved/stale split
keeps the entity and cleans the old row, and the sync reports the rename in
`moves`; a file named-by-its-file renamed is a new uid, so the old node is
deleted. A rename/move of a uid-less note (a generated uid) is recognized by
the move-detection pre-pass (`IngestionTracker.detect_and_apply_moves`, run at
the start of every tracked directory sync; `plan_moves` is its read-only half),
three strategies in sequence, and only a generated-shape uid is ever a source —
bridging an authored-shape one would put the old uid on a row the ingest then
overwrites with the file's own, stranding the old node. **Exact hash** (pure
rename): the gone path's tracker row and the new file share a SHA-256, so the
row is rewritten (old path → new path, SAME uid) and the resolution above
reuses the uid — node, grounding edges, MOC/manual links, and `created_at` all
survive; the sync reports it in `moves` / `moves_detected`, not a delete + a
create. **Lexical
similarity** (rename + edit *in the same sync*): over the exact pass's
residual, the gone node's last-ingested body (`UserEntry.content`) is compared
against each new markdown file's resolved content (frontmatter `content:`
wins, else the body — the same resolution ingestion applies) with word-shingle
Jaccard; only a MUTUAL best match at or above `SIMILARITY_MOVE_THRESHOLD`
moves, and the sync annotates it with its score. Similarity candidacy is gated
to the uid-less UserEntry world on both sides: sources must carry a minted
`ue_<16 hex>` uid, destinations must be `type: user_entry` markdown files with
no authored `uid:` and no periodic `entry_kind` — a file that would not honor
the rewritten uid must never be bridged (it would fuse identities or orphan
the gone node). **Same title** (a personal Activity file renamed and edited in
the same sync, ADR-070 amendment 2026-12-21, rule B): an Activity node stores no
body, so the similarity pass has nothing to compare; in a personal vault only,
over what the two passes left, a gone row and a new file are paired when, for
one of the six Activity types and one title, exactly one gone row's node is the
owner's node of that type whose stored title is the title, and exactly one new
file reads as that type with that `title:` (`_detect_title_moves`). The sync
reports it as `old → new (same title)`, and the entity keeps its uid, links,
status and the fields set in the app. The title must be equal, character for
character, and it must be a `title:` line: a `name:` line, the file name, or a
value YAML reads as a date gives none. A tie pairs nothing, and it counts every
new file of that type and title, one the sync refuses (a `uid:` line) included,
though only a file with no `uid` key can be the pair. Only a node the parse
would keep the uid for (`keeps_tracked_uid`, the rule `personal_file_uid` reads)
is a source, and only a gone file that may have been renamed: not one still on
disk behind the allowlist, not one under a folder the `local_agent` wall closes
this sync (`wall_folders`, the hold's own rule). The pass reads the graph only
when some new file is a destination and some gone row a source. Not kept, as
ruled: a rename that also changes the title (case and spacing included), a
file with no `title:` line, LifePath. One wrong pair is accepted: an Activity
file deleted in the same sync that another of its type and title is made hands
the new file the old entity. If the title read fails, the hash and similarity
pairs stand, the sync warns `Move detection by title failed …`, and the preview
fails rather than show a rename as a deletion. A failed move pass warns
`Move detection failed …`. Both warnings are fixed texts; the cause goes to the
log, never to the person reading the sync.

**Threshold rationale (`SIMILARITY_MOVE_THRESHOLD = 0.8`).** Measured
2026-07-12 by scoring all 81 real vault notes (≥10 tokens) pairwise:
genuinely unrelated notes score ≤ 0.08, but **near-duplicate note families**
(draft copies of one note, e.g. two hypermedia drafts at 0.768) are the real
false-positive band — one deleted + one added in a sync is exactly the shape
a wrong merge takes. Realistic rename+edit lands above: one added sentence
scores 0.75–0.81 on short notes (56–80 tokens), ≥ 0.83 on longer ones,
median 0.97 across the vault. There is no clean separation on short notes —
any T in [0.75, 0.85] trades duplicate fusion against short-note misses —
so 0.8 sits just above the observed duplicate band and the design bias
settles the trade: a wrong merge silently fuses two notes' identities, a
missed move only delete+creates. Two related guards: the scorer abstains
entirely below 10 tokens per side (a tiny body is no identity evidence),
and matching requires MUTUAL best agreement, so one lucky score can't
merge. Re-measure before changing T — the duplicate band is a property of
the vault's authoring habits, not of the algorithm. Only unambiguous matches with
non-trivial content qualify; ambiguity (shared hashes, tied similarity) and
sub-threshold edits fall back to delete+create — a missed move is the safe
failure, a wrong merge is not. Contracts:
[`docs/roadmap/done/uidless-vault-entry-identity-upsert.md`](../roadmap/done/uidless-vault-entry-identity-upsert.md) (#616),
[`docs/roadmap/done/hash-assisted-move-detection.md`](../roadmap/done/hash-assisted-move-detection.md) (#617 + Phase 2),
[the groundwork ledger's row 6](../roadmap/done/entity-base-groundwork.md#row-6-what-a-vault-sync-does-with-a-file-it-could-not-store) (the title pass).

### Vault notes are drafts: `status: submitted` files a frozen copy

A vault note is a **draft** (Submit & Share arc R9, ADR-088): one node,
upserted in place every sync, never submitted and never shared — with or
without an exercise. Write, sync freely, and flip one frontmatter line to
submit:

- **The draft** (any status but `submitted`): ONE living node. A declared
  `fulfills_exercise_uid:` is stored as the **node property — declared
  intent** ("exercise in progress"), never a `FULFILLS_EXERCISE` edge, no
  revision, no Interaction; removing the line withdraws it. Authorization
  is validated every sync (`query_user_can_use_exercise` — IN_PROGRESS on a
  PathStep an exercise is linked to, or the student a revision names) and
  fails the file loudly. Owning the target is no claim: the teacher who sent
  a revision, and anyone naming an entity of their own that is no exercise,
  are refused like anyone else, and a step whose file lists a revision (or
  any other entity that is no exercise) claims nothing on it. The sync reports the file among its errors
  in the claim check's words ("Exercise <uid> belongs to no PathStep you are
  in progress on, and it is not a revision addressed to you."), writes
  nothing for it, and goes on with every other file. While the file stays,
  every sync counts it as failed, so the end-of-sync retirement sweep is
  held ("N vault retirement(s) held: …"): an open task whose 🆔 line was
  deleted is not cancelled until a sync without it. `audience:` does
  nothing here (a sync warning says so).
- **`status: submitted` + sync = the submit signal.** After the note syncs,
  sync files a **frozen copy** through `create_entry` — a fresh node with the
  note's title, content, description, tags, `private` flag and exercise —
  to the note's `audience:` (`teachers` when it names none). When the
  audience names a teacher the copy is a feedback request on
  `teacher_review`; otherwise it is a share on `none` (AI feedback is never
  sync-triggered). Either way the copy says `submitted`. With an exercise it
  goes through the turn-in machinery (`FULFILLS_EXERCISE {revision}`,
  Interaction, the turn-in snapshot). The copy carries no
  `vault_file_path` — sync never writes back to it — and records its note
  (`submitted_from_uid`) and a **fingerprint** of what was authored.
- **One copy per submission.** A copy is filed only when the note's
  fingerprint — every copied field, the audience and the exercise — differs
  from its newest copy's. An idle re-sync while the file still says
  `submitted` files nothing and rings no one; editing the note, its audience
  or its exercise while submitted files a new copy (a filed copy is frozen).
  The comparison reads the fingerprint stamped at filing, never the copy's
  live links, so a **Stop sharing** on a copy stays durable.
- **The note's own status stays `active`** while the file says
  `submitted` — the submitted state belongs to the copy. Flip back to
  `in process` to revise in peace. Sync never writes into the user's file.
- **A copy that cannot be filed is a sync ERROR** (stage `submission`) —
  never an ignored note: `audience: private` (nothing to submit to), a
  share on a `private: true` note or a `reference` note, an audience target
  that is unknown or unreachable, a feedback request that reaches no teacher,
  a turn-in against a revision its page offers no turn-in (its exercise
  removed, a newer revision sent on the turn-in it rests on, or closed — the
  turn-in door's own words, e.g. "'status: submitted' filed no copy — Your
  teacher approved the work this revision asked you to revise, so it is
  closed and takes no turn-in.").
  The note itself synced and keeps its uid (a pending tracker row, below);
  the next sync retries the copy on the same note.
- **The review queue** (and its dashboard badge, and the students summary)
  collapses a student's copies to the newest one *visible to that teacher*,
  in two lineages: the same exercise (the turn-in snapshot) and the same
  note (`submitted_from_uid`). Siblings the teacher cannot see (a private
  AI entry; a copy directed only to another teacher's group; one in a
  deactivated group; a share-only copy) never retire pending work, and
  every copy stays in the per-student history. A copy lists once, though
  its default `teachers` audience files one `SUBMITTED_TO_GROUP` per class
  it reaches (every class the student is in without an exercise; with one,
  each of its assigned classes the student is in).
- **Visibility:** the declared intent surfaces as an **"In Progress"**
  status pill on the exercise lists (`/library/exercises`, profile
  Exercises tab, PathStep detail) with a "View Entry →" link to the living
  entry at `/gradebook/{uid}`; a filed turn-in outranks the intent on the
  pill. A living entry with `moc: true` body links additionally renders
  its ORGANIZES children as a "Map of Content" card section on its
  `/gradebook/{uid}` page.

```yaml
---
type: user_entry
pipeline: knowledge
fulfills_exercise_uid: ex_list_tasks_abc123   # optional
audience: teachers                 # optional — the copy's audience; this is the default
status: in process                 # flip to `submitted` to file a frozen copy
---
- Ship the garden bed
- Call the notary
```

### Markdown body → `content`

For a `type: user_entry` **markdown** file, the parsed body (everything
after the frontmatter) becomes `content` when no explicit `content:` field
is present (explicit `content:` wins). This keeps the note prose — and the
`- [ ]` checkbox lines a periodic note carries — available to downstream
processing instead of being discarded.

### Periodic-note parse contract (what creates entities)

For a periodic note (`entry_kind: daily | weekly | monthly | quarterly | yearly` +
`pipeline: extract_activities`), exactly **two** line shapes create
entities: untagged checkbox lines (→ Task, obsidian-tasks adapter) and
explicit `@context()` DSL lines (the only path to Choices/Principles; on a
line carrying both shapes the explicit marker wins and obsidian-tasks emoji
metadata is not interpreted). Unmarked
prose and section headings create nothing — no heading→domain mapping,
ever — and the FULL-tier LLM pre-pass is **bypassed for periodic entries**
(`UserEntry.is_periodic_note()` gate), so both intelligence tiers behave
identically. The authoritative statement lives in the DSL usage guide:
[Periodic Notes — The Parse Contract](../dsl/DSL_USAGE_GUIDE.md#periodic-notes--the-parse-contract)
(ruling E3, `docs/roadmap/done/calendar-periodic-notes-arc.md`).

### Example

```yaml
version: 1.0
type: user_entry
title: Reflection on Meditations chapter 3
pipeline: none
status: submitted           # files one frozen copy
audience: [teachers, user:marcus_reader]   # the copy's audience; teachers is the default

content: |
  My takeaways from Marcus Aurelius on impermanence…
tags: [reading, stoicism]

# Optional — the exercise this entry answers (the copy is then a turn-in)
# fulfills_exercise_uid: ex_marcus-aurelius_abc123
```

### Shared resolver

`AudienceResolver` (`core/services/user_entry/audience_resolver.py`) is
the single implementation of:

1. `validate` — the pure rules (ADR-088 §1, §8): a `teacher_review` request
   whose explicit audience names no teacher is refused with guidance; a
   private pipeline (`transcribe_and_structure`, `reference`) or a
   `private: true` note refuses every share; a living draft (a caller uid)
   naming anyone is refused — drafts are never shared (R9).
2. `validate_references` — every target authorised before the first write:
   the exercise / predecessor claims, each `user:` (a co-member, R8), each
   `group:` / `teacher:` (reachable), and `teachers` expanded to concrete
   groups; a request reaching no teacher is refused here.
3. `resolve_and_share` — the link writes via `UnifiedSharingService`, of
   validated targets only. ADR-088 §2: two verbs, two link kinds.

The vault door's request builder (`build_user_entry_request`) is pure — it
parses `audience:` through `AudienceSpec` and builds the request; the door
hands the audience to the frozen copy only. `UserEntryService.create_entry`
runs the three steps for every door, so there is one place the lookups happen
and no second code path.

---

## MOC files (`moc: true`) — body links → ORGANIZES edges

`moc: true` is a frontmatter field **any** ingestible file can carry — it is
orthogonal to `type:`, pipeline, and vault. Its one effect: after the entity
persists, the file's body links become
`(entity)-[:ORGANIZES {order}]->(target)` edges to each link target that
resolves to an already-ingested entity (order = document position, 0-based).
MOC identity stays **emergent**: the preparer reads the `moc` switch and
stores it on no node (a UserEntry keeps a `metadata.moc` marker) — a node is a
MOC because it has ORGANIZES edges (the "ORGANIZES Path" to knowledge).

- **Link forms:** wiki-links (`[[target]]`, `|alias`, `#heading`) and
  markdown links (`[label](<target>.md)`, URL-encoded paths decoded). External
  URLs, image embeds, and non-`.md` attachments are ignored.
- **Resolution:** link target → vault file path suffix →
  `IngestionMetadata` path→uid row, scoped to the vault that governs the MOC
  file. Only file-backed entities resolve.
- **Two postures, one mechanism (ruled 2026-07-04):** in a *personal* vault
  an unresolved link is a **plan**, not an error — skipped silently, filling
  in when the MOC file is next re-ingested after the target lands. The
  *content* vault keeps Arc E strict dangling-target warnings. A link to a
  file this sync refused, before the write or by it, spares the edge to the
  entity that file's `uid:` line names and leaves the MOC file unstamped, so
  the sync after the file is fixed resolves it. A link to any other file the
  sync could not store does the same for the entities the deletion hold kept.
- **Re-sync semantics:** editing the MOC re-draws its edges on next sync —
  removed links drop their edges (full refresh, mirroring how rel-config
  `order_property` values refresh); an unchanged file is skipped entirely
  (no-op). File deletion propagates through the normal deletion
  reconciliation (entity + edges). The refresh spares the file's own
  `organizes:` frontmatter targets — the rel-config authoring surface and
  the body-link surface coexist on one file — and an edge an Edge file
  authored (its tracker row names it), which only that file's deletion takes.
- **Batch timing:** the directory door applies MOC passes at the END of a
  sync — after `IngestionMetadata` stamping and deletion reconciliation — so
  a MOC and its targets ingested in the *same* sync link correctly.

Implementation: `core/services/ingestion/moc_links.py` (extraction),
`UnifiedIngestionService._apply_moc_links` (resolution + posture),
`IngestionWriteBackend.resolve_path_suffixes` / `refresh_moc_organizes`
(Cypher).

---

## UX Guide: Using Ingestion Features (2026-02-06)

### Preview (dry run)

The one dry run is the reconciler's: `./dev vault-sync --preview [--vault content]`, or
the "Preview sync" button / `POST /api/vault/preview` for a personal vault — see
[API Endpoints](#api-endpoints). `ingest_directory` has no preview mode of its own.
A file the parse stage refuses or cannot read, beside a gone file it may be
([Deletion propagation](#api-endpoints), the hold), makes the preview give the sync's hold line (`hold_warning`, among the
warnings) and not list the gone file as deleted; the preview foresees the hold only for the refusals it can see, so a value the write refuses, a
teacher who names no user or an Edge whose target is missing is held by the sync unforeseen.
A file the parse stage cannot read is listed as not ingested, with its reason. The preview's
move lines come from the sync's own move pass (`plan_moves`), title pairs included. The
preview reads no agent wall, so on `local_agent` a gone file under a folder the agent hides
can be previewed as held, or as a `(same title)` move, where the sync deletes its entity.

### Ingestion History & Audit Trail

Track all ingestion operations in Neo4j:

```python
from core.services.ingestion import IngestionHistoryService

history = IngestionHistoryService(driver)

# Create history entry before ingestion
operation_id = await history.create_entry(
    operation_type="directory",
    user_uid="user_9d3b7f1e5a2c8064",
    source_path="/vault/docs"
)

# Perform ingestion
result = await service.ingest_directory(Path("/vault/docs"))

# Update history with results
await history.update_entry(
    operation_id=operation_id,
    status="completed" if result.is_ok else "failed",
    stats=result.value.__dict__,
    errors=result.value.errors if result.is_ok else []
)

# Retrieve history (paginated)
entries = await history.get_history(limit=50, offset=0)
for entry in entries.value:
    print(f"{entry.started_at}: {entry.operation_type} - {entry.status}")
    print(f"  Files: {entry.stats['successful']}/{entry.stats['total_files']}")
```

**Graph Model:**
```cypher
(:IngestionHistory {
  operation_id: "uuid",
  operation_type: "directory",
  started_at: datetime(),
  completed_at: datetime(),
  status: "completed",
  total_files: 1000,
  successful: 995,
  failed: 5
})-[:HAD_ERROR]->(:IngestionError {
  file: "/vault/bad.md",
  error: "Missing title",
  stage: "validation"
})
```

### Content-Vault Ingestion (Admin)

The admin dashboard's "Sync content vault" button posts to `POST /api/vault/sync/content`
(the reconciler) — the one door. There is no per-file, per-manifest or per-domain door: a
file's declared `type:` drives its persistence, not the directory it was posted from, and
smart mode re-processes exactly the files that changed.

**See:** `/docs/architecture/CORE_SYSTEMS_ARCHITECTURE.md` for ingestion architecture

### User Data Ingestion

Personal data enters SKUEL via:
- **`/submissions/sync`** — bidirectional Obsidian sync (primary path); daily notes with `pipeline: extract_activities` become Activity entities; task completions round-trip back to the vault. (HTMX POST endpoints remain at `/settings/vault/sync` and `/settings/vault/consent`.)
- **`/submissions/submit`** — the Submit page (single file; linked to an exercise when `?exercise_uid=` is carried).

---

## Package Structure

```
core/services/ingestion/
├── __init__.py                    # Public API exports
├── unified_ingestion_service.py   # Orchestration (~370 lines)
├── config.py                      # Entity configs + constants
├── types.py                       # Data classes (Stats, Errors)
├── parser.py                      # MD/YAML parsing
├── detector.py                    # Format/type detection
├── preparer.py                    # Data preparation
├── validator.py                   # Validation pipeline
├── batch.py                       # Concurrent operations
└── ingestion_tracker.py           # Incremental ingestion state
```

**Import (One Path Forward):**
```python
from core.services.ingestion import UnifiedIngestionService
```

---

## Ingestion Modes

The service supports three ingestion strategies for directory and vault operations:

| Mode | Description | Use Case |
|------|-------------|----------|
| `"full"` | Process all files (default) | Initial import, clean slate |
| `"incremental"` | Skip files with unchanged content hash | Regular ingestion after initial import |
| `"smart"` | Use mtime for fast filtering, verify with hash | Large vaults, frequent ingestion |

**`force=True` (orthogonal flag, force ≠ full):** re-process every surviving file
regardless of the hash/mtime match while KEEPING tracked-mode semantics — the
fail-closed allowlist, metadata re-stamping, and deletion reconciliation all stay
active. This is the sanctioned re-chunk/migration path (the ADR-074 PathStep
migration previously required manual `IngestionMetadata` tracker-row invalidation).
A `"full"`-mode request with `force` is coerced to `"smart"`; full mode itself skips
reconciliation and would leak the vault wall. Surfaces: `POST /api/vault/sync/content`
body `{"force": true}` and `./dev vault-sync --force`. Script-mode runs refresh
embeddings in-process (worker subscribe-then-drain, ADR-074 §7);
`scripts/generate_embeddings_batch.py [--stale]` is the backstop for pre-existing drift.

### Incremental Ingestion

Tracks file state in Neo4j to skip unchanged files:

```python
# First ingestion - processes all files, stores ingestion metadata
stats = await service.ingest_directory(Path("/vault"), ingestion_mode="incremental")
# IncrementalStats: total_files=1000, files_ingested=1000, files_skipped=0

# Second ingestion - skips unchanged files
stats = await service.ingest_directory(Path("/vault"), ingestion_mode="incremental")
# IncrementalStats: total_files=1000, files_ingested=5, files_skipped=995
```

**How it works:**
1. Computes SHA-256 hash of file content
2. Stores hash + mtime in Neo4j `IngestionMetadata` nodes
3. On subsequent ingestion, compares current hash/mtime to stored values
4. Only processes files where content has changed

### IncrementalStats Response

Incremental ingestion returns `IncrementalStats` instead of `IngestionStats`:

```python
@dataclass
class IncrementalStats:
    total_files: int          # Total files found
    files_checked: int        # Files examined for changes
    files_skipped: int        # Unchanged files (skipped)
    files_ingested: int       # Files actually processed
    files_failed: int         # Files with errors
    nodes_created: int
    nodes_updated: int
    relationships_created: int
    duration_seconds: float
    skipped_unchanged: int    # Skipped due to mtime match
    skipped_hash_match: int   # Skipped due to hash match
    errors: list[dict]
```

---

## Relationship Creation — Two-Phase, Ordered

Directory ingest is two-phase: ALL node batches (every entity type) land
before ANY relationship batch runs, so references between entities of the
same sync always resolve. Relationship Cypher `MATCH`es targets (never
`MERGE` — no stub nodes); a target missing after phase 1 genuinely doesn't
exist. This matters under incremental sync: an edge dropped on first contact
would never be retried, because the unchanged source file skips forever.

Ordered relationship fields (registry `order_by_property`, e.g. LP
`connections.contains_steps:` → `HAS_STEP.sequence`, `organizes:` →
`ORGANIZES.order`) persist the YAML list index (0-based) onto the edge,
refreshed on every re-ingest — reordering the list in the vault reorders the
graph. One uid as plain text is a list of one. See `adapters/persistence/neo4j/bulk_upsert_backend.py`.

The relationship pass reports the edges it CREATED (`IngestionResult.created_targets`:
uid → field → targets no edge of the field's type joined before — `MERGE`'s `ON CREATE`
signal, carried on a marker removed in the same statement), so an unchanged or `--force`
re-ingest creates none. A file that names a pair a grounding pass inferred makes it the
file's link (the inference stamp is removed), as the owner's guarded write does. The
pass runs one transaction per batch; a batch that fails ends it, and the result still
carries what the committed batches created, with the failure in `errors`. The sync credits
that, and leaves the pass's files unstamped (pending rows keep their uids), so the next
sync re-processes them rather than skipping them as unchanged — and creates, and credits,
only the edges the failed batch did not write.

**Knowledge credit.** Both ingest doors hand what the pass created to
`UnifiedIngestionService._credit_created_knowledge` (the directory door through
`links_created_fn`), which publishes each domain's substance event for a task's
`connections.applies_knowledge`, a habit's `reinforces_knowledge` and a choice's
`informed_by_knowledge` (`publish_knowledge_credit`). A vault node is upserted here, not
created at the domain's door, so a first ingest credits every link it writes; a target
added to the file credits that Ku once; an unchanged or forced re-sync credits nothing. An
Event file's `applies_knowledge` is credited when the event is completed, not when it is
written. The subscribers run in-process for the Sync button and `./dev vault-sync` alike.
See `/docs/architecture/knowledge_substance_philosophy.md` § Who credits a link.

## Relationship Validation

Validate that referenced UIDs exist before creating edges. Dangling targets
otherwise no-op silently inside the relationship Cypher (the MATCH miss drops
the UNWIND row), so this pre-check is the only place a phantom UID becomes
visible. Real reconciler syncs (`VaultReconciler.sync` — both vault doors and
`./dev vault-sync`) always pass `validate_targets=True` (Arc E, G10); every
missing (source, target) pair lands in the stats `warnings` list and surfaces
through the sync UI/API.

The pre-check is **payload-aware**: a target that resolves to another entity
being ingested in the *same* sync is valid even though it isn't in the graph
yet. The two-phase ingest persists ALL nodes before ANY relationships (Phase 1
then Phase 2), so same-sync forward references resolve on the single pass — a
wave of new, mutually-referencing entities links completely on one sync with no
warning and no `--force` follow-up. Only targets missing from BOTH the graph and
the sync payload (typos, cross-vault references) warn — and a target whose file this
sync refused, before the write (its `uid:` line still names it) or by it, when no node
of it is stored: the edge is named missing and its source file stays unstamped, so the
sync after the target is fixed draws it (the source's other edges are written and retracted as usual, and its
tracker row keeps the fingerprint they leave):

```python
stats = await service.ingest_directory(
    Path("/docs"),
    validate_targets=True,  # Enable validation
)

# stats.warnings — one entry per missing reference:
# "lp.mindfulness-101: relationship target 'ps.phantom-step' does not exist — edge not created"
```

### Direct Validation API

```python
from core.services.ingestion import validate_relationship_targets

result = await validate_relationship_targets(
    entities=[{"uid": "ku.test", "connections.requires": ["ku.prereq"]}],
    relationship_config=ENTITY_CONFIGS[EntityType.PATH_STEP].relationship_config,
    write_backend=write_backend,
    # Optional: same-sync UIDs grouped by the labels each node will carry — a
    # target counts as valid before it lands in the graph only under the label
    # the relationship's target_label (and Phase-2 MATCH) will look for.
    known_uids_by_label={"Ku": {"ku.test", "ku.prereq"}, "Entity": {"ku.test", "ku.prereq"}},
)

if not result.value.valid:
    print(f"Missing UIDs: {result.value.missing_uids}")
    for entity_uid, missing in result.value.missing_by_entity.items():
        print(f"  {entity_uid} references: {missing}")
```

---

## Ownership: descriptor-by-path, not caller identity (ADR-070)

**Access rights are `f(EntityType)`, computed at read time — never materialized on
the node.** Curriculum (Ku/PathStep/LP/Exercise) is SHARED-by-type and receives *no*
owner; USER_OWNED types (the 6 activity domains, UserEntry) carry a `user_uid`.

The one thing ingest must get right uniformly is **who owns a USER_OWNED entity**, and
that is resolved from the **vault descriptor governing the file's path** — not from the
caller. Every `user_uid=` argument on `ingest_file` / `ingest_directory`
is only an **acting-user hint**:

| File lives in… | Owner attributed | Hint |
|----------------|------------------|------|
| Content vault (`INGESTION_PATH`) | `content_owner_uid` ("acts-as" account) | ignored |
| Primary personal vault (`VAULT_ROOT`) | its bound owner (`SKUEL_PERSONAL_VAULT_OWNER`) | ignored |
| A member vault (`{user_vaults_root}/{uid}/`) | `{uid}` — the directory's user | ignored |
| Neither root                     | content acts-as (safe default)          | ignored |

No two of these roots share a directory, so the owner a file's path names is the
account the vault is served to: boot refuses `VAULT_ROOT` and `SKUEL_USER_VAULTS_ROOT`
overlapping (except `VAULT_ROOT` exactly `{SKUEL_USER_VAULTS_ROOT}/{owner_uid}`), and
`VaultRegistry.resolve` serves no member directory that is a link and no root that
overlaps another (ADR-070 Decision 5, amendment 2026-12-12). `resolve_by_path` resolves a
path before it picks a vault, so a path under a member link belongs to the directory the
link names. It does not apply `resolve`'s refusal to a real member directory: a member
directory that is a second mount of another vault still names its own uid by path. No
door ingests such a path — the reconciler's sync is refused at `resolve` — but a direct
`ingest_file` / `ingest_directory` call through it would.

In the content vault the acts-as account owns only Group files: every user-owned type is
refused there (§ What the content vault may hold).

(Personal roots are per-user — ADR-070 Decision 5 amendment 2026-07-05. When a
registry governs, the hint never decides ownership; it only matters as the
fallback in registry-less minimal composes.)

`VaultRegistry.resolve_by_path()` performs the resolution; `UnifiedIngestionService`
applies it at the ingestion **mechanism** — both the per-file `ingest_file` seams *and*
the `ingest_directory` bulk-upsert seam (activity domains are bulk-ingested and never
pass through `ingest_file`). The single-file door also resolves its fail-closed **wall**
from the file's descriptor, so a content `je_*` staging file is rejected consistently
with the directory/reconciler paths. Consequence: **the same file ingested via any
surface — the `/ingest` dashboard, the `VaultReconciler`, or a bare
script — yields the same owner.** The reconciler still passes `user_uid=`/`allowlist=`
explicitly; that is belt-and-suspenders — a by-path caller reproduces the same result.

**Ownership is persisted on BOTH signals, single owner.** Any `:Entity` row the
bulk upsert persists with a `user_uid` property also gets its
`(User)-[:OWNS]->(entity)` edge in the same template (`build_node_upsert_template`
— one chokepoint, both ingest doors). **The upsert never changes a node's owner**
(ADR-070 Decision 11): a node another user owns — by `:OWNS`, `user_uid` or
`owner_uid` — takes no write and its file is refused, so an owner is never replaced.
This keeps the `user_uid == :OWNS owner` single-owner invariant that OWNS-consuming
read paths (faceted search, `get_user_entities`) depend on. The owner is `MATCH`ed,
not `MERGE`d — the door never invents a `:User`. It **refuses the batch** instead:
before the upsert runs, `BulkUpsertBackend._refuse_unknown_owners` resolves the
batch's distinct owners in one query and fails it, naming any that have no `:User`
node, so nothing lands (ADR-086). The batch's owner is normally the single
descriptor-resolved one above, so a miss means every row would land orphaned. The
failure text names the cause to check — a deleted user, a stale vault descriptor, or
a mistyped `SKUEL_DEFAULT_USER_UID`. Curriculum types never carry `user_uid`, so they
name no owner and skip the check entirely. Ingested exercises are
validated to `scope: curriculum`: shared templates owned by the curriculum itself,
visible to everyone. The user a file names as its `teacher:` reviews work on it
(`REVIEWED_BY`), which is not ownership (ADR-091 S1). That is the shared-node model, not a missing owner — a user's
ownership of an exercise materializes on their engagement chain (their `OWNS`ed
UserEntry `-[:FULFILLS_EXERCISE]->` the shared exercise, plus its report/revision
nodes), never as an `:OWNS` edge on the template. One authoritative template per
exercise keeps content-vault edits propagating to every learner. There is no
user-owned exercise: every exercise is authored in the content vault (ADR-091 S4).

**Authored enum values are canonicalized at the preparer.** `canonicalize_enum_values()`
resolves, against
`core/models/enum_field_registry.py` — THE field→Enum association registry, which the
validator's vocabulary gate reads too — everything the `read_enum_value` read boundary
sanctions (#513/#536):
casing (`learning_level: BEGINNER` stored as `beginner`), each enum's own
`from_string` aliases (`status: pending` stored as `draft` — the graph always stores
canonical), and the authored `none` absence marker (property dropped at the upsert,
which also cleans a previously-persisted `"none"` string on re-sync). Values outside
all three tolerances fall through untouched to `validate_entity_data`'s vocabulary
gate, which rejects the file (§ Minimum frontmatter, criterion 4) — so the graph
never meets non-canonical casing, an alias spelling, OR a non-member value in a
registered field, and exact-match property filters (the faceted `sel_category`
facet) stay sound.

**The moments an author dates are read on the vault owner's clock:** any file's `created_at`; the
`completed_at` of an event, a choice or a habit; a choice's `decision_deadline` and `decided_at`; a
habit's `started_at` and `last_completed`. Each is stored as one UTC text ending in `Z`. For an
owner in Vancouver, eight hours behind UTC on this date:

| Written in the file | Stored | Meaning |
|---|---|---|
| `2026-03-04` | `2026-03-04T08:00:00Z` | the first instant of that day there |
| `2026-03-04 09:00:00` | `2026-03-04T17:00:00Z` | nine in the morning there |
| `2026-03-04T09:00:00-05:00` | `2026-03-04T14:00:00Z` | the instant it names |

Quotes change nothing. The owner's clock is the zone chosen in Settings, else
`SKUEL_TIMEZONE`, which is also the content vault's. A blank `created_at:` is the same as
leaving it out; any of the others left blank removes the stored value. A value the calendar
cannot hold once converted to UTC refuses its file, naming the field. A file already synced keeps
its stored value until it is next ingested: after an edit, or with `--force`. It then stores what
it says, over a `last_completed` or a `decided_at` the app has written since. Every other datetime
field is stored as written, and one written without an offset is read as UTC.

**Every other value a node's read would refuse is refused at the write.** The bulk
upsert serializes each file by the read's own rule for its type's model class
(`to_neo4j_patch`, `ingested_model_class`): a `due_date: soon`, a bare `tags: work`, an
unparseable `created_at`, a `start_time: 9am` is not written, and neither is a key that
names no field of the model and no relationship of the type (`category:` on a habit, whose
field is `habit_category`; `prerequisites:` on a learning path, which draws no edge) — its
report names the field the author most likely meant. Nor is a value of another kind in a plain
field: YAML reads a quoted number as text, so `progress_percentage: "40"` is refused (`it holds
text, not a number`), and so are `title: 1984` (a number where text belongs; quote it),
`knowledge_mastery_check: 1`, and `tags: [2024, work]`, whose items mix a number with text. So is
a whole number of more than 64 bits in a field of its own (`duration_minutes:
12345678901234567890`), which Neo4j has no integer for. The file is reported
against that field (validation, ignored-with-reason) and left unstamped, and the rest of
its batch is written — stored, the value would fail every read of its node and every list
read of its owner. Neither the preview nor the dry-run validator (`validate_file`) sees these
refusals.

**A map holds what JSON text holds, and dates.** A field that takes a map or a list of maps
(`metadata`, a goal's `milestones`, an exercise's `form_schema`) is stored as JSON text. A date
or an instant anywhere inside it, as a value or as a key, needs no quotes: it is stored as its
ISO text, and read back as a date where the field declares one (a milestone's `target_date`).
Quoted or not, a date is stored the same; an unquoted instant takes the ISO spelling
(`2026-12-01 09:30:00` is stored as `2026-12-01T09:30:00`). What JSON text has no form for
refuses its file as above, and the report says what to write instead: a set (`!!set`), binary
(`!!binary`). An item of a list that cannot be read is named by its place: a milestone or an option
without its `uid:` is reported as `in item 2, 'uid': is absent, and the field requires a value`. A `user_entry` note is stored through `create_entry`: the same date rule
holds for its `metadata`'s values, while a date as a *key* there, or a value of the kinds above,
is reported as an error on that note.

**A field the app alone writes is refused by name.** A choice's review log is added on the
choice's page, one dated note at a time, and no file holds it. A choice file that names
`reviews:` (a list, an empty list or a bare key) is refused whole at `validate_entity_data`,
before anything of it is written, with the reason `'reviews' is not a line a file can hold: a
choice's reviews are added on the choice's page. Remove the line`. The rule is one table,
`APP_WRITTEN_FIELDS` in `core/services/ingestion/vault_policy.py`; both ingest doors, the
preview and the dry-run validator read it, and a file already synced that gains the line
changes nothing on its choice. A choice's reviews live in the graph alone: deleting the
choice's file deletes the choice and its reviews with it.

**So is one principle under both of a choice's keys.** A principle informed a choice
(`connections.informing_principles`) or the choice went against it (`connections.went_against`),
and the graph holds one of the two links at most. A choice file that names a principle under both
is refused whole at the same place, by both ingest doors, the preview and the dry-run validator,
with the reason `'principle_…' is under both 'connections.informing_principles' and
'connections.went_against': a principle informed this choice or the choice went against it, not
both. Remove it from one`. Two principles, one under each key, are two links.

**So is a value no JSON answer can send.** The mapper stores a dict, or a list holding one
(`metadata`, a curriculum entity's `structured_learning_objectives`), as JSON text, and reads
a value authored as JSON text (`metadata: '{"weight": 1e400}'`) the same way; Python's JSON holds
more than an answer sends: `metadata: {a: .nan}` (or `.inf`), a lone surrogate
(`"\uDC80"`), nesting deeper than the answers' serializer goes. The field reads such a value,
so the model holds it, and every JSON answer that sends the model fails (the search hub's
does). `prepare_batch_items` reads the file's properties as its model and checks each field
stored as text that the model holds as a mapping or a collection, as the search hub's answer
holds it: the file is refused, its report naming the field
and the serializer's words (`which no answer can send (…)`), and the rest of its batch is
written. The model keeps `metadata` in a read-only view, so the deepest `metadata` stored is
249 levels.

A directory scan attributes one owner + one wall to the whole batch, so it must belong
to a single vault: a scan of an ancestor directory that **nests** another vault's root is
rejected fail-closed (`VaultRegistry.nested_vault_roots`) rather than sweeping and
mis-attributing the nested vault. Sibling / coincident roots do not trip this.

A file **cannot spoof ownership**: under descriptor-governed ingestion the resolved owner
is *authoritative* and overrides any `user_uid:` written into the frontmatter/YAML (so a
personal-vault task claiming `user_uid: someone_else` is still owned by the vault's owner).

**Excluded dirs inside an open vault:** `SyncAllowlist.excluded_dirs` walls specific
subtrees even when the allowlist is whole-vault. The content vault excludes `Resources/`
(the raw reference library — full book texts with no `type:` frontmatter, never
ingestible; without the wall the sweep re-attempted all of it on every sync). This wall
is DELIBERATE and permanent (Arc D ruling 2026-07-03, descriptor-only): `Resource` nodes
ingest from small descriptor `.md` files elsewhere in the content vault (`Res/`,
`type: resource`, UID prefix `resource:`), while the raw texts stay reference-only on
disk. `resource_uids:` on PathStep/Ku YAML creates `CITES_RESOURCE` edges to them.
Full-text book ingestion is a possible later capability with its own design pass — do
not remove the `services_bootstrap/compose.py` exclusion without that ruling.

> Stage-1 boundary (accepted): pointing the dashboard at *another* user's personal vault
> stamps the acting admin as owner — the shared personal descriptor is a template and the
> path alone cannot name the real user. The per-user local-agent topology (ADR-070 north
> star) is the future fix.

## Service Methods

### ingest_file(path)

Ingest a single file (Markdown or YAML).

```python
result = await service.ingest_file(Path("0vault/ku_python-basics.md"))

if result.is_ok:
    entity = result.value
    print(f"Ingested: {entity['uid']}")
else:
    print(f"Error: {result.error.message}")
```

### ingest_directory(path, ...)

Batch ingest all matching files in a directory.

```python
stats = await service.ingest_directory(
    Path("/docs/curriculum"),
    pattern="*.md",              # Or "*.yaml" or "*" for all
    ingestion_mode="incremental",     # Skip unchanged files
    validate_targets=True,       # Validate relationship UIDs exist
)

if stats.is_ok:
    print(f"Ingested: {stats.value.files_ingested}")
    print(f"Skipped: {stats.value.files_skipped}")
    for error in stats.value.errors or []:
        print(f"  - {error['file']}: {error['error']}")
```

---

## Configuration

### Default User UID

The owner a user-owned file that names none is stamped with, when no vault governs
its path. It is required: the composition root passes `SKUEL_DEFAULT_USER_UID` to
`UnifiedIngestionService(..., default_user_uid=...)`, and boot refuses an
unset value, or one that is not a user uid (`VaultConfig.validate_owners`, ADR-091 S9).
No account stands in for a missing one; a test names its own
(`tests/helpers/ingestion_owner.py`).

```bash
export SKUEL_DEFAULT_USER_UID="user_3f9a0c41d2e87b65"
```

A user uid is generated — `user_{16 hex}`; the username is the account's `title`,
never part of its uid (ADR-013 § Amendment (2026-10-18)).

---

## Content Formats

### Markdown Files (.md)

Best for text-heavy content like PathSteps. **Requires an explicit `type` field in frontmatter** — markdown files without a `type` field are rejected:

```yaml
# /vault/ps_machine-learning.md
---
type: PathStep
title: Machine Learning
domain: tech
tags: [ml, ai, algorithms]
connections:
  requires:
    - ku.python-basics
    - ku.statistics
  enables:
    - ku.deep-learning
---

Your markdown content here...

## Key Concepts
- Supervised learning
- Unsupervised learning
```

### YAML Files (.yaml, .yml)

Best for structured entities like Tasks, Goals, Events:

```yaml
# /curriculum/task.log-sessions.yaml
type: task
uid: task.log-sessions
title: Log First 5 Sessions
description: Record your meditation sessions
priority: high
status: pending
connections:
  applies_knowledge:
    - ku.meditation-basics
  contributes_to_goal:
    - goal.establish-practice
```

### What a file's YAML may not hold

One function reads the YAML of every file, frontmatter or whole document: `load_note_yaml`
(`core/utils/frontmatter.py`). It answers a value or a YAML error and nothing else, so YAML that
cannot be read stays with its file: the file is ignored-with-reason (stage `parsing`), the report
names the line and the column, and the rest of the vault syncs. Beside a line that is no YAML, it
refuses:

| In the file | What the report says |
|---|---|
| A value that is none of its kind: `date: 2026-02-30`, `!!bool maybe`, a number of more than 4,300 digits | `'2026-02-30' cannot be read as a date or time: correct it, or put quotes around it to keep it as text` |
| A value that stands for one written elsewhere (`*name`) | `write the value out where it is used, or put quotes around a text that starts with '*'` |
| Half of a character in a quoted text (`"\uD83D"`) | `holds half of a character (\uD800 to \uDFFF): write the character itself` |
| Nesting deeper than can be read | `it nests too deeply to be read: write it with fewer levels` |

So `title: *Important*` needs quotes. A text of `[[links]]` or `**bold**` in the body is not YAML
and is untouched.

**A `je_pro/` note.** The consent gate reads the frontmatter before the parse does. A note refused
for a line that is no YAML, a `*name` or nesting too deep gives no consent: it is skipped with a
warning (fail-closed), and one already stored is retracted, as at any other withdrawal. A note that
holds a value that is none of its kind, or half of a character, gets no verdict from the gate,
whatever else it says: it goes on to the parse, which refuses it, so it is reported once, nothing is
stored from it, and a copy already stored stays until the note can be read. A withdrawal written in
such a note (`je_use: exemplar`) counts at the first sync after the value is fixed.

---

## Entity Configuration

15 entity configs — 14 of the 25 EntityTypes plus one NonEntityDomain type
(GROUP). Configuration in `config.py`. Which vault ingests each type:
§ What a personal vault may hold, § What the content vault may hold — no vault
syncs an `interaction`. A `name:` field satisfies a
`title` requirement (the preparer renames `name` → `title`); `title`/`name`
also auto-fall back to the filename.

| Entity Type | Prefix | Neo4j Labels | Required Fields | Example File |
|-------------|--------|-------------|-----------------|--------------|
| `exercise` | `ex.` | `:Entity:Exercise` | title, instructions, teacher | `exercise_know-yourself.yaml` |
| `ku` | `ku.` | `:Entity:Ku` | title | `ku_python-basics.md` |
| `ps` | `ps.` | `:Entity:PathStep` | title | `ps_learn-variables.md` |
| `lp` | `lp.` | `:Entity:LearningPath` | title | `lp_python-journey.yaml` |
| `resource` | `resource.` | `:Entity:Resource` | title | `resource_atomic-habits.yaml` |
| `task` | `task.` | `:Entity:Task` | title | `task_complete-exercise.yaml` |
| `goal` | `goal.` | `:Entity:Goal` | title | `goal_learn-python.yaml` |
| `habit` | `habit.` | `:Entity:Habit` | title | `habit_daily-practice.yaml` |
| `event` | `event.` | `:Entity:Event` | title | `event_workshop.yaml` |
| `choice` | `choice.` | `:Entity:Choice` | title | `choice_career-path.yaml` |
| `principle` | `principle.` | `:Entity:Principle` | title, statement | `principle_consistency.yaml` |
| `user_entry` | `ue.` | `:Entity:UserEntry` | title (+ `pipeline:`, door-level) | `ue_journal-2026-06-12.yaml` |
| `task_template` | `tt.` | `:Entity:TaskTemplate` | title | `log-first-5-sessions_tmpl.md` |
| `goal_template` | `gt.` | `:Entity:GoalTemplate` | title | `mindfulness-beginner_tmpl.md` |
| `habit_template` | `ht.` | `:Entity:HabitTemplate` | title | `daily-2min-breath_tmpl.md` |
| `event_template` | `et.` | `:Entity:EventTemplate` | title | `practice-block_tmpl.md` |
| `choice_template` | `ct.` | `:Entity:ChoiceTemplate` | title | `2-minutes-now_tmpl.md` |
| `principle_template` | `pt.` | `:Entity:PrincipleTemplate` | title | `small-steps_tmpl.md` |
| `interaction` | `ia.` | `:Entity:Interaction` | interaction_type, target_uid | `ia_viewed-ps.yaml` |
| `group` | `group.` | `:Group` | name | `group_class-of-2026.yaml` |
| `lifepath` | `lifepath.` | `:Entity:LifePath` | — (owner = the vault's) | `lifepath_vision.yaml` |

**Example filenames are convention, not contract** — the filename never determines *type*
(only the frontmatter `type:` field does; see § Entity Type Detection). Identity has one
filename-shaped exception: when `uid:` is **absent**, ingestion derives the stored UID from
the filename stem (`{prefix}.{stem}`, and a later rename changes identity) — in the content
vault, and only when the stem is one uid segment: `python-basics.md` gives
`ku.python-basics`, while `ku_python-basics.md` or `Python Basics.md` gives no uid and the file
is refused with a rename-or-`uid:` remedy. A personal vault's uid-less Activity or life-path file mints its own uid instead
and keeps it across renames (§ What a personal vault may hold). Author an
explicit `uid:` and the filename stays fully free. The `Prefix` column is the *stored UID*
prefix the validator enforces on explicit `uid:` values, always dot-form.

**Multi-label architecture:** All domain entities get both `:Entity` (universal base) and a domain-specific label (e.g., `:Task`). This enables cross-domain queries via `:Entity` and fast indexed queries via domain labels. Group is the exception — `:Group` only, no `:Entity` base label (it lives in `NonEntityDomain`, ADR-053).

**Activity Templates default to `status: active` at this door** — `PsEngagementService` refuses
to spawn from a non-ACTIVE template, and ingestion applies no model defaults, so a file omitting
`status:` would persist none and read `DRAFT`. An authored `status:` still wins. A PathStep
attaches them with `{domain}_template_uids:` (see the PathStep relationship-field table above).
The six share one `_tmpl.md` filename suffix and are told apart by `type:`, which accepts both the
canonical `task_template` and the PascalCase `TaskTemplate` the vault uses for every other kind.
Field by field: [Activity Template Authoring](../guides/ACTIVITY_TEMPLATE_AUTHORING.md).

**Retired:** `type: expense` / `type: finance` are rejected by the detector with an ADR pointer — ADR-052 Phase 5 demolished the native expense module (finance is a Firefly III sidecar, not vault-ingestible).

**Indexes:** Domain indexes (UID, user_uid, status, date, composite, the RevisedExercise keys, the Interaction source) are created automatically at bootstrap via `Neo4jSchemaManager.sync_domain_indexes()`. See `scripts/indexes.cypher` for the reference list.

### Entity Type Detection

The service detects entity type from:
1. **Explicit `type` field** in YAML or markdown frontmatter (required — no silent defaults)

**No implicit defaults:** Markdown files without an explicit `type` field are not ingested. YAML files require an explicit `type` field. An empty `type:` line (YAML → `None`) is treated the same as a missing one, with a reason that names the half-finished opt-in; a declared-but-unrecognized type gets its own "unknown type" reason (never reported as "no type field").

### Ignored files vs sync errors (2026-07-23 ruling)

Vault-sync doors (`VaultReconciler` → `VaultSyncStats`) classify per-file ingestion failures by the stage the engine tagged (`IngestionError.stage`):

- **Content-fault stages** (`parsing`, `type_detection`, `validation`, `preparation`) → the file is **ignored** and reported in `VaultSyncStats.ignored` as a vault-relative `path — reason` line (`files_ignored` counts them). These are the file's own frontmatter: no/empty `type:`, empty `uid:`, an invalid enum value, broken YAML, bytes that are not UTF-8 text. USER_ENTRY pipeline failures classify as content only when a *frontmatter field* failed validation (`classify_user_entry_failure` — fields `pipeline`/`status`/`je_use`/`private`/`audience`/`metadata`); validation errors that encode pipeline state (an unreachable reviewer on a turn-in, a TEACHER_REVIEW request with no resolvable audience) stay errors.
- **Everything else** (`ingestion` = DB write, `edge_ingestion`, `relationships`, `moc_edge_pass`, `file_io`, `user_entry_pipeline`, `unknown`, stage-less reconciliation dicts) → `errors` + `files_failed`. `errors` is **reserved for system faults** (IO, Neo4j, real bugs). Parser-internal IO failures (unreadable/unstat-able file) are re-tagged `file_io` before the `parsing` stage is assigned — an unreadable file is never "ignored".

A sync whose only findings are ignored files **is clean** ("Sync complete" + the ignored list). The reason text keeps three flavors distinct: a file with no `type:` at all (likely a deliberate non-entity note); a file that *declared* a type but has a malformed field — rendered as `path — declared 'type: X' but not ingested: reason`, easy to spot for fixing; and a file whose frontmatter fence does not parse at all, which can declare nothing and reports as `Invalid YAML frontmatter at line N, column M` (the line is the author's file line, not YAML's offset inside the fence). The default-deny gate is unchanged — nothing is inferred or ingested; only severity and reporting changed.

Ignored files carry no ingestion stamp, so they **re-report on every sync**. That standing visibility is the design (the vault owner always sees what's opted out), not noise.

**A note the sync did not read is not written into.** The outbound half of a personal-vault sync (🆔, `[x] ✅ date`, the un-check of a reopened task) leaves alone every note the inbound half named, ignored or in error; every note `local_agent` could not refresh; and every note the wall or the `je_pro` consent gate does not open. Such a note may hold an edit SKUEL has not seen, so a box its owner has just unchecked stays unchecked beside a mistyped date. The writes that waited are made by the first sync that reads the note, and an edit of its owner wins where both sides changed (ADR-070 Decision 3). Within a note that was read, each 🆔 line whose edge carries a `source_line` base is written only when the on-disk line matches that base verbatim: a line whose inbound edit was refused or could not be parsed keeps its prior base and is left untouched while healthy sibling lines in the same note continue to sync. A `status: submitted` note whose frozen copy alone was not filed was read, and is written as usual.

Classification lives in `_merge_ingest_stats` / `_CONTENT_FAULT_STAGES` (`core/services/vault/vault_reconciler.py`); a direct `ingest_directory` call returns the engine's unclassified `IngestionStats.errors`.

### UID Format Validation

An explicit `uid:` is read against the uid grammar (`uid_grammar.authored_uid_problem`, via
`validate_uid_format`) for every type, `user_entry` included, at both doors: lowercase
`[a-z0-9._-]`, the shape `{prefix}.{slug}` or `{prefix}.{ns}.{slug}` (each segment lowercase
words joined by single hyphens), and the type's prefix — a `type: PathStep` file with
`uid: ku.something` is rejected (e.g., `ps.` for PathSteps, `ku.` for Kus, `ex.` for Exercises).
If no UID is declared, the filename gives one with the correct prefix when its stem is one
segment; otherwise the file is refused with a rename-or-`uid:` remedy.

---

## UID Format

**Two sanctioned forms** (ADR-013 addendum — spelling is provenance, never type information):

- **Authored** (vault frontmatter): dot form, written directly — `ku.mindfulness.attention` —
  authored and stored identically (colon authoring retired 2026-08-14). The middle segment is a
  human-readable grouping hint; hierarchy lives in `ORGANIZES` edges, never in the UID.
- **Generated** (code): `{prefix}_{16 hex}` — e.g. `task_3f9a0c41d2e87b65`, random or a hash of
  the parts that identify the node. Not valid in vault files (the validator requires the
  authored shape on explicit `uid:`). No uid carries its entity's title.

```
ku.breath-awareness      ✅ authored form (= stored form)
task.log-sessions        ✅ authored activity file
ku:breath-awareness      ❌ colon spelling — REJECTED (outside [a-z0-9._-])
ku.Breath-Awareness      ❌ uppercase — REJECTED
ku.a.b.c                 ❌ four segments — REJECTED
```

### No Normalization

Authored UIDs pass through the preparer **verbatim** — there is no rewrite of any kind.
The former `normalize_uid()` colon→dot shim was deleted 2026-08-14 (One Path Forward,
vault swept the same day): a colon-spelled entity uid now fails prefix validation loudly
instead of being silently mutated. The same strictness covers **relationship targets** —
a colon target in any registered relationship field (`uses_kus:`, `resource_uids:`,
`organizes:`, `connections:`, Edge-YAML `from`/`to`) is rejected at the preparer/validator
with the dot-form remedy, because a colon target would otherwise pass validation and then
match nothing at the edge MERGE (the link vanishing silently). No node uid holds a colon,
so the rule has no carve-out. Spaces are **not**
rewritten (a UID with spaces is simply wrong — author hyphens) and case is untouched
(author lowercase). A `uid:` key that is present but blank is a validation error, not a
fallback to filename.

**See:** `/docs/architecture/CURRICULUM_GROUPING_PATTERNS.md` § Separator Grammar — the
one-character-one-job table (hyphen joins words; dot = authored segments; underscore =
generated segments; colon in no node uid; family lives in edges).

---

## Relationships (Graph-Native)

Define relationships in the `connections` field:

```yaml
connections:
  requires:                    # REQUIRES_KNOWLEDGE relationship
    - ku.python-basics
  enables:                     # ENABLES_KNOWLEDGE relationship
    - ku.advanced-ml
  applies_knowledge:           # APPLIES_KNOWLEDGE relationship
    - ku.statistics
  contributes_to_goal:         # CONTRIBUTES_TO_GOAL relationship (a Task or an Event)
    - goal.learn-ml
```

**A link key holds a uid or a list of uids** — `uses_kus: ku.python-basics`, or one uid per
list line — in every registered relationship field, `connections:` or not. An empty key and an
empty list are no link. A value that is no text names no entity: YAML reads the Obsidian link
`uses_kus: [[ku.python-basics]]`, without quotes, as a list in a list, and
`- ku.python-basics: the first one` as a map; a number, `no` (which YAML reads as `False`) and a
date are no texts either. The file is stored, its other links are drawn, and the sync warns of the
value as a text, cut at 80 characters: "relationship target '[[ku.python-basics]]' does not exist —
edge not created", as for the same link in quotes (§ Relationship Validation). Write each uid by
itself, with no `[[ ]]` around it and no note after it. The cost: a slip that replaces a good link
drops that link until the line is fixed, and the warning is given by the sync that reads the file,
not by each later one. An exercise's `teacher:` is the exception: its file is refused unless the
key holds one uid of a teacher.

**A Task's goals are edges only.** `connections.contributes_to_goal` writes one
`CONTRIBUTES_TO_GOAL` edge per target, as it does for an Event; no node column holds
them, and every reader of a task's goals traverses the edge. Each target added or retracted,
a deleted file's edges, and every task and event the batch writes are announced to goal
progress (`GoalContributionsChanged`), so the goals' tallies follow the file.

**A habit's goals are edges too.** `connections.supports_goal` on a habit file and
`connections.supporting_habits` on a goal file write `(Habit)-[:SUPPORTS_GOAL]->(Goal)`, created
with the app doors' `weight` 1.0 and `supporting` tier (the registry's `create_properties`, set
`ON CREATE` only, so a re-sync never resets a tier the app set). Each target added or retracted,
a deleted habit file, a `SUPPORTS_GOAL` Edge YAML, and every habit and goal the batch writes are
announced to goal progress (`GoalHabitsChanged`), so a habit-based goal's figure follows the file.

**Retraction on re-ingest.** A target dropped from any registered relationship
field loses its edge on the file's next ingest — both doors (`ingest_file` and
directory sync). Each file's `IngestionMetadata` row stamps the edge set its
frontmatter authored (`authored_edges`: `rel_type|direction|target_uid` keys,
computed by `core/services/ingestion/authored_edges.py` over exactly the
registered fields); the next ingest deletes `prior − current` — the edges this
file authored but omits from its current frontmatter, nothing else. Some edges
can be declared from either end (a goal's `supporting_habits`, a habit's
`supports_goal`), and each file is diffed alone: the edge goes when one file drops
it, though the other still names it, until that other file is next read. So a line
moved from one file to the other in one sync can lose its link. An edge of the same
type written by an app door (lateral routes, prerequisite approval, exercise
curriculum links) is not in the file's fingerprint and survives. An edge MERGEd by
both a file and an app door is one edge, and the file's retraction deletes it —
the vault is the author (ADR-070 Decision 10). A row with no recorded
fingerprint (null `authored_edges`) is diffed as empty: that ingest records the
fingerprint and retracts nothing; `./dev vault-sync --force` records one for
every file. A file with no row at its path, or with a row that names another uid (the file it
was moved over), is diffed against the row of the **uid it authors** when that row's own
file is gone — the moved-from row of a rename and an edit landing in one sync,
which the directory door's move pre-pass cannot claim (no matchable body, or a path that has a
row) and the single-file door never sees (no pre-pass); a same-uid row whose file still
exists is a conflict, not a move, and is never borrowed. So two tracked files that change
places in one sync are each diffed against nothing: a link one of them drops in that same edit
stays.

**An old line does not undo a move made in the app.** Two links take each other's place: a
principle informed a choice (`INFORMS_CHOICE`), or the choice went against it
(`CONFLICTS_WITH_PRINCIPLE`). For the three fields that write either (a choice's
`informing_principles` and `went_against`, a principle's `informs_choice`) the same fingerprint
says which lines the file already held at its last ingest (`already_named_targets`), and the link
statement passes over such a line while the pair holds the other link: the learner moved the
principle in the app since. A line the last ingest did not hold is written, and takes the other
link's place. Where neither link is there, an old line is written as any line is, so a link removed
in the app returns on the file's next ingest. If the fingerprints cannot be read, the directory door
treats every line as old and leaves the file pending, so what is new in it is written on the next
sync; the single-file door writes nothing. Of a choice's file and a principle's that are both new to
one sync and disagree, the one whose type's links are written last decides: files are read newest
first, and each type's links are written in the order its first file was met. When the choice's file
then drops its line, the pair can be left with no link until the principle's file is next read.

### Available Relationship Types

| Connection Field | Relationship Type | Target Entity | Used By |
|-----------------|-------------------|---------------|---------|
| `requires` | REQUIRES_KNOWLEDGE | Entity | PathStep |
| `enables` | ENABLES_KNOWLEDGE | Entity | PathStep |
| `related` | RELATED_TO | Entity | PathStep |
| `depends_on` | DEPENDS_ON | Task | Task |
| `applies_knowledge` | APPLIES_KNOWLEDGE | Entity | Task, Event |
| `requires_knowledge` | REQUIRES_KNOWLEDGE | Entity | Goal |
| `reinforces_knowledge` | REINFORCES_KNOWLEDGE | Entity | Habit |
| `contributes_to_goal` | CONTRIBUTES_TO_GOAL | Goal | Task |
| `reinforces_habit` | REINFORCES_HABIT | Entity | Task |
| `supports_goal` | SUPPORTS_GOAL | Goal | Habit |
| `embodies_principle` | EMBODIES_PRINCIPLE | Principle | Habit |
| `prerequisite_habits` | REQUIRES_PREREQUISITE_HABIT | Entity | Habit |
| `supporting_principles` | SUPPORTS_GOAL (incoming) | Principle | Goal |
| `parent_goal` | SUBGOAL_OF | Goal | Goal |
| `sub_goals` | SUBGOAL_OF (incoming) | Goal | Goal |
| `supporting_habits` | SUPPORTS_GOAL (incoming) | Habit | Goal |
| `informed_by_knowledge` | INFORMED_BY_KNOWLEDGE | Entity | Choice |
| `requires_knowledge_for_decision` | REQUIRES_KNOWLEDGE_FOR_DECISION | Entity | Choice |
| `informing_principles` | INFORMS_CHOICE (incoming) | Principle | Choice |
| `went_against` | CONFLICTS_WITH_PRINCIPLE | Principle | Choice |
| `affects_goal` | AFFECTS_GOAL | Goal | Choice |
| `impacts_habit` | IMPACTS_HABIT | Entity | Choice |
| `contributes_to_goal` | CONTRIBUTES_TO_GOAL | Goal | Event |
| `reinforces_habit` | REINFORCES_HABIT | Entity | Event |
| `executes_task` | EXECUTES_TASK | Task | Event |
| `grounded_in_knowledge` | GROUNDED_IN_KNOWLEDGE | Entity | Principle |
| `supports_goal` | SUPPORTS_GOAL | Goal | Principle |
| `informs_choice` | INFORMS_CHOICE | Choice | Principle |
| `inspires_habit` | INSPIRES_HABIT | Entity | Principle |
| `contains_steps` | HAS_STEP | Entity | LP |
| `organizes` | ORGANIZES | Entity | PathStep |

#### Path Step Fields

| YAML Field | Relationship Type | Target | Direction |
|-----------|-------------------|--------|-----------|
| `knowledge_uids` | CONTAINS_KNOWLEDGE | Entity | outgoing |
| `trains_ku_uids` | TRAINS_KU | Ku | outgoing |
| `prerequisite_step_uids` | REQUIRES_STEP | Entity | outgoing |
| `prerequisite_knowledge_uids` | REQUIRES_KNOWLEDGE | Entity | outgoing |
| `task_template_uids` | HAS_TASK_TEMPLATE | TaskTemplate | outgoing |
| `goal_template_uids` | HAS_GOAL_TEMPLATE | GoalTemplate | outgoing |
| `habit_template_uids` | HAS_HABIT_TEMPLATE | HabitTemplate | outgoing |
| `event_template_uids` | HAS_EVENT_TEMPLATE | EventTemplate | outgoing |
| `choice_template_uids` | HAS_CHOICE_TEMPLATE | ChoiceTemplate | outgoing |
| `principle_template_uids` | HAS_PRINCIPLE_TEMPLATE | PrincipleTemplate | outgoing |
| `learning_path_uids` | HAS_STEP | Entity | incoming |

> **Note:** Single-value fields `learning_path_uid` and `knowledge_uid` are auto-converted
> to their list equivalents (`learning_path_uids`, `knowledge_uids`) during preparation.

> **Note:** A step names Activities at the template grain only. `habit_uids`, `task_uids`,
> `event_uids`, `goal_uids`, `principle_uids` and `choice_uids` name no field, so a file
> authoring one is refused and the report names its template key
> (`PathStep.SUGGESTED_KEYS`, read by the write gate's `nearest_field_names`).

> **Note:** Relationship types are unified with the Relationship Registry.
> Ingestion config is derived from the registry via `generate_ingestion_relationship_config()`.
> See `core/services/ingestion/config.py` for the full mapping.

---

## Edge Ingestion (Standalone Relationships)

Edge files declare relationships between existing entities. They create graph edges, not nodes.

```yaml
type: Edge
from: ku.caffeine
to: ku.tinnitus-buzzing
relationship: EXACERBATED_BY
confidence: 0.8
polarity: -1
temporality: hours
source: self_observation
evidence: "Buzzing consistently worse 30-60 min after coffee"
tags: [health, nervous-system]
```

Edge files are synced from the **content vault only** (a personal vault refuses them, ADR-070
Decision 11). An Edge file joins two entities: both ends are bound to `:Entity`, so an end that
is a `:User` or a `:Group` matches nothing and reports exactly as a missing end does — which is
what keeps every ownership, sharing and membership edge (all of them have such an end) out of
reach — and the access types themselves (`RelationshipName.is_access_relationship`: `OWNS`,
`SHARES_WITH`, `SHARED_WITH_GROUP`, `SUBMITTED_TO_GROUP`, `MEMBER_OF`) are refused by type, so
none is written even between two entities.

**How it works:**
- `is_edge_type()` detects `type: Edge` before entity type detection
- `validate_edge_data()` validates required fields and value constraints
- `prepare_edge_data()` carries from/to UIDs verbatim (authored = stored) and extracts evidence properties
- `ingest_edge()` upserts with `MERGE`, stamping `created_at` on create only, and
  returns `MERGE`'s own create-vs-match flag
- In batch mode, edges are processed AFTER entities (so referenced nodes exist)
- The sync surfaces report the outcome as `edges_created` / `edges_updated`
  (§ IncrementalStats)

**Validation rules:**
- Required: `from`, `to`, `relationship` (must be valid `RelationshipName`)
- `confidence`: 0.0–1.0
- `polarity`: -1, 0, or 1
- `temporality`: minutes, hours, days, chronic
- `source`: self_observation, research, teacher, clinical, inferred-approved (stamped on the ready file the `/admin/prereq-suggestions` queue renders for the admin to copy in)

A property the graph cannot hold (a set or a map as `evidence`, a whole number of more than 64
bits) fails that one file (stage `edge_ingestion`); the other edges are written.

**Evidence relationship types:** `EXACERBATED_BY`, `REDUCED_BY`, `CORRELATED_WITH`, `CAUSES`, `PRECEDES`

---

## API Endpoints

| Endpoint | Method | Request Body | Response |
|----------|--------|--------------|----------|
| `/api/vault/sync/content` | POST | `{}` | `VaultSyncStats` (admin) |
| `/api/vault/sync` | POST | `{}` | `VaultSyncStats` (session user's personal vault) |
| `/api/vault/preview` | POST | `{}` | `VaultSyncPreview` (personal, nothing written) |
| `/api/chunks/regenerate` | POST | `{"parent_uids": [...] \| null, "force": bool}` | `RegenerationStats` (admin) |
| `/ingest` | GET | - | Dashboard UI |

All POSTs are CSRF-protected — a scripted caller needs an authenticated session plus the
`X-CSRF-Token` header. No route takes a path: **the reconciler is the one ingestion system**
(ADR-070 Decision 9, amended 2026-09-22) — the per-file, per-manifest and per-directory
`/api/ingest/*` doors are all retired. Ingest the content vault via
`POST /api/vault/sync/content` (admin) or the in-process
`scripts/vault_bridge_sync.py --vault content` (both run `VaultReconciler.sync` in `smart`
mode). Personal vaults sync via `POST /api/vault/sync`. **Dry run:** `--preview` on the script
(either vault) and, for personal vaults, the "Preview sync" button / `POST /api/vault/preview`
run `VaultReconciler.preview` — would-ingest / would-move / would-delete / stale rows / ownership
mismatches / mass-deletion refusal, nothing written. Its would-delete set is the sync's deleted
set and its would-move lines are the sync's `moves` lines: it plans the sync's move pre-pass
without its row rewrites (`plan_moves`) and runs `plan_deletions` over the tracker as the sync
will have it after that pass and its ingest (`TrackerProjection` — each moved row at its new
path, a row for each new file under the identity it names by itself), so a renamed file is a
move, never a deletion, and both mass-deletion valves count what the sync's reconciliation
counts. A file its door refuses writes no row in the projection either; a refusal only the write
can decide (graph state — an owner gate, a uid another type holds, a teacher's qualification, a
frontmatter target, the UserEntry create checks) is not foreseen. The would-ingest figures apply the ingest gate's own
no-type verdict (`is_non_entity_note`, `detector.py` — the same predicate `detect_entity_type`
raises on), so a vault of loose untyped notes reports one `non_entity_notes` count instead of
hundreds of phantom "new" files. Each remaining file then runs the sync's own parse stage
(`UnifiedIngestionService.parse_verdicts`, nothing written), so a file the sync would refuse for
its content — a declared-but-unknown `type:`, a field outside the criteria above — is listed as
would-ignore with the reason the sync will give — a UserEntry also through its door's own request
check (`build_user_entry_request`: a `pipeline:` outside the vocabulary, say); the same stage
names each accepted file's identity (its prepared uid, an Edge file's identity, a UserEntry's
authored or periodic uid).

**Remote vaults ride a staging mirror (ADR-075, `VAULT_TRANSPORT=local_agent`):** when a
personal vault lives on the user's machine, `VaultReconciler.sync` runs a mirror-refresh
pre-phase (`VaultMirrorPuller`, `core/services/vault/mirror_sync.py`) before ingest — it
pulls changed/new allowed files from the user's connected `skuel-vault-agent` into the
member-vault directory (`{SKUEL_USER_VAULTS_ROOT}/{user_uid}/`, which IS the mirror —
a real directory, never a link, and holding no other vault's root, or the registry
serves no vault there) and deletes mirror files absent from the agent's listing. Everything below the mirror phase —
smart-mode skip, this deletion propagation, both valves, owner scoping, preview — runs on
the mirror byte-for-byte unchanged; the ingestion engine cannot tell Stage 2 from Stage 1.
`force=True` keeps its meaning: it re-processes unchanged files, never re-fetches
hash-identical content. Preview never dials the agent — it reports the mirror as of the
last refresh.

**Deletion propagation (incremental/smart only):** vault file deleted → graph entity deleted.
After processing, tracked files under the directory that no longer exist on disk have their
entity + content subtree (Content/ContentChunk/ContentMetadata) + IngestionMetadata removed
(`IngestionTracker.reconcile_deletions`). Edge YAMLs propagate too — tracked with the
relationship identity (`edge:{from}|{REL}|{to}`) in the uid slot, so deleting the file deletes
exactly that relationship (and unchanged edge files skip on later runs). Moved/renamed files
lose only the stale tracking row. A file moved and, in the same edit, refused by the write
(a value its field cannot read, or a node another user owns; a Group file the single-file
door refuses for its content) claims its uid without being stamped, so the gone row whose uid
it names keeps its entity and its row, and the sync warns (`kept_for_refused` → stats
`warnings`) until a sync reads the file fixed and finds the rename. The hold is the sync's
own: a run whose `pattern` does not read the refused file holds nothing (every vault door
reads the whole vault).

**A file another tracked file was moved over is a deleted one** (ADR-070, second amendment of
2026-12-30). A tracker row is found by its path, so the file moved to `b.md` takes that path's row.
The entity `b.md` held keeps its own row, written in the same statement at a path under the file's
own where no file can be (`{path}/{uid} (overwritten)`, `IngestionTracker._overwritten_rows`). To
every reader that is a gone file's row, so everything said here of a gone file holds for it: another
collected file that names the uid makes it a move (two files that changed places, a chain), a refused
or unstored file makes it wait, the threshold valve counts it, owner scope applies, and an Edge file's row
takes its relationship. The path still holds a file, so a person reads what was in it: the preview
lists `ps.b (its file b.md was overwritten)` among the deletions, and the sync's `warnings` say
`deleted ps.b (its file b.md was overwritten)`. A learner's bookmark goes with the entity, as with
any deleted file. An overwritten file put back while its deletion waits keeps its entity, but for a
personal note with no uid put back at its own path: it takes the uid that path's row now holds.

Only a move is read so: the uid `b.md` takes was tracked at another path, and every file it was
tracked at is gone or names another uid now. A file this sync did not read (walled, or outside the
run's `pattern`) is not opened, and counts as still holding its uid; so does an untyped note, which
the preview does not judge. In these cases the entity stays in the graph, with no
file and no row:

| What happened to `b.md` | Why nothing is deleted |
|---|---|
| Its `uid:` line was changed in place, or an Edge file was edited to another relationship | The new uid was tracked nowhere |
| A file never tracked was written over it | The same |
| A tracked file was copied over it | The uid's own file still holds it |

In a personal vault only a periodic note carries its uid with it (its period gives it), so only one
moved over another file is read as a move. Any other file takes the identity of its new path (ADR-070
Decision 11): moved over a file of its own type it is that file with new text, and moved over a file
of another type it takes a uid derived from the path, while the entity that was there stays.

**A file the sync could not store holds the deletion of a file gone from disk** (ADR-070,
amendments 2026-12-21 and 2026-12-30). A new file holds every one; a file at a path the tracker
knows, a file moved over it perhaps, holds what its `uid:` line lets it be.
A new file the sync could not store — a syntax error, a refused field, type or vault, an
unreadable file, a value the write refuses, an Edge whose target is missing — may be any gone
file, renamed: a syntax error names no uid, and a personal file never authors one. While a
file the sync read (or, on `local_agent`, one the mirror listed and could not fetch) holds no
tracker row once the sync has stamped, every entity and Edge deletion of a file gone from disk
waits: rows and entities kept (`DeletionPlan.held_for_unstored`), and one line in the sync's
`warnings`: `deletion held for <gone> until <new> can be stored — it may
be that file, renamed; fix or remove it and sync again`. A non-entity note
(`is_non_entity_note`) and a file the move pass paired hold nothing.

*A file at a tracked path.* The tracker knows its path and not its bytes, so it may be a gone file
moved over the one that was there (`IngestionTracker._unstored_files`: its bytes are not the ones
its row names). What it holds is what it says of itself:

| The file the sync could not store | What it holds |
|---|---|
| Its `uid:` line names a uid (content vault) | The gone file of that uid, and nothing else. A mistake in a file still under its own uid holds nothing |
| Its YAML cannot be read, nobody can read the file, or its `uid:` line holds no uid | Every gone file, as a new file does |
| Any file of a personal vault, which names no uid | Every gone file, as a new file does |
| It has no `uid:` line, or is an Edge file that can be read (content vault) | Nothing |

The `uid:` line is read where a value beside it cannot be: a mistyped date hides no uid
(`read_document(…, as_text=True)`). Once the file is fixed, a content file's move is found by its
uid and its entity keeps its links and its learners' edges; a link the author dropped with the
move is retracted (§ Retraction on re-ingest). A personal Activity file moved over
another is stored under the uid of the path it now has, as a valid one is, and the entity of its
old path is deleted then: the hold keeps it until the fix, not through it.

A tracked file still at its own path but walled (a `je_pro` note whose consent is withdrawn, a
narrowed allowlist) is no renamed file: it is retracted in the same sync, as without the hold. So
is a file under a folder the `local_agent` wall does not open this sync
(`MirrorPullStats.effective_folders`, handed on as `wall_folders`), though the refresh swept it
from the mirror, in this sync or an earlier one. A file no reader can build (an
impossible date such as `2026-02-30`) is no non-entity note either. The valves, the
metadata-only cleanup, renames, owner scope and the refused-claimant hold run as without it;
when the refused-claimant hold has kept every gone row there is no hold line. The hold ends on
the first sync that stores every such file or finds it removed. A personal Activity file fixed
to text other than it had is then stored under the uid its new path gives and the old entity
is deleted, one sync later than without the hold, unless its title is the one it had: then
the move pass pairs it by its title (rule B of
[the groundwork ledger's row 6](../roadmap/done/entity-base-groundwork.md#row-6-what-a-vault-sync-does-with-a-file-it-could-not-store),
§ Path-keyed identity above), at the fix or, for a value the write refuses, before the write.
While a gone note with extracted tasks is held, the outbound
pass reports it unreadable (`read_note failed for …`).
Reconciliation honors the run's `pattern` — a `*.md`-scoped
run never deletes tracked YAML entities. Two mass-deletion safety valves: the **GLOBAL valve**
refuses when NO tracked file under the directory physically exists (unmounted vault, sync
wipe); the **THRESHOLD valve** — evaluated after every metadata-only path (moved/stale
split, unparseable-edge cleanup) and after owner-scope filtering, so vault reorganizations,
malformed edges, and foreign-owned skips never inflate the ratio and a refusal still leaves
that cleanup done — refuses when at least `MASS_DELETION_MIN_COUNT` (10) entities/edges
would actually be deleted AND they exceed `MASS_DELETION_MAX_FRACTION` (0.5) of all
tracked files (deleting all-but-one file must not wipe the graph in one sync). Refusals
surface as `refusal_warning` → stats `warnings` AND as `IncrementalStats.mass_deletion_refused`
(a flag, because the vault retirement sweep must HOLD on a refusal — `VaultSyncStats.
vault_read_refused`, set on a refusal or an empty walk — and cannot key on prose); escape
hatch: delete explicitly via the ingestion dashboard, or sync in smaller batches. **Owner scope (descriptor-governed syncs):** a tracked
user-owned node whose owner differs from the syncing vault's owner is never deleted —
node and tracking row both survive and the mismatch is surfaced as a warning
(`ownership_mismatches` → stats `warnings`); the owner lookup failing fails the run closed.
The lookup covers every shape the delete removes: `:Entity` `user_uid` and `:Group` `owner_uid`.
In the content vault, ownerless SHARED curriculum and Edge YAMLs (relationships carry no owner)
stay path-scoped. A personal vault deletes only its owner's nodes (`owner_only`): a live node
nobody owns — shared content a legacy tracker row still names — is kept and reported, since a
personal vault never authors shared content (ADR-070 Decision 11); a row whose node is gone clears.
Reconciliation is split plan/execute: `IngestionTracker.plan_deletions` performs the full
classification read-only (it backs the vault sync preview — `VaultReconciler.preview` /
`POST /api/vault/preview`), and `reconcile_deletions` executes the resulting `DeletionPlan`.
Response fields: `entities_deleted`, `edges_deleted`, `stale_metadata_removed`; a stale row
whose identity exactly one collected file claims is a rename, and joins the sync's `moves`.
User-facing warning/error strings render paths **vault-relative** — the vault root's
absolute host path never reaches stats (`core/utils/path_display.py`, vault security
arc PR 5); full absolute detail stays in logs.

**Line-level deletion (a 🆔 task line removed from a note that still exists)** is the one
deletion the tracker cannot see — it is a file *change*, so it reaches the graph through the
file's re-ingest, not through `reconcile_deletions`. The extraction pre-pass
(`ActivityExtractorService.extract_and_create`, ahead of Guards 2/2b) retires every
`EXTRACTED_FROM` edge whose line is gone by **both** keys — its 🆔 nowhere in the text and its
digest on no 🆔-less line — through `UserEntryService.retire_extracted_from_links`, and drops
those digests from Guard 2's exact-match set so the same text typed back later is a new task
instead of being swallowed as the deleted line. **The task itself stays, stamped**: the retiring
statement writes `retired_vault_id` / `retired_source_line` / `vault_line_retired_at` on the
task from the edge it deletes — the one-sync grace record of the R4 arc (ADR-070 Decision 1;
the record: [r4-vault-inbound-propagation.md](../roadmap/done/r4-vault-inbound-propagation.md)).
A 🆔 that reappears in any note within one sync re-links its task by the stamp
(`revive_extracted_from_link`); one live on another note is a move and its edge is re-pointed in
one statement (`repoint_extracted_from_link`); the end-of-sync sweep clears the stamps of
terminal or still-tracked tasks and cancels an open, untracked one through
`TasksService.update_task` (R4 rule 1 — the stamp is cleared only when that write lands; a
refused cancel keeps it and warns, naming the task; the count surfaces as
`VaultSyncStats.tasks_cancelled_by_deletion`). The sweep holds — every stamp, terminal ones
included — over an incomplete inbound pass (`VaultSyncStats.inbound_pass_incomplete`: a failed or
unreadable file, a stale mirror file, or a vault that read as empty or wiped), and the next clean
sync decides. Whole-note deletion (`IngestionBackend.delete_entities_with_metadata`) stamps the
note's tasks the same way in the statement that `DETACH DELETE`s the entry — a note moved out of
the synced folders is a deleted note to the tracker. One key gone is not a
deletion: a 🆔-less line still hashing to its edge is that line with its token stripped, kept
and recognised by hash, and the outbound pass re-mints a 🆔 onto it. The run summary
(`metadata.activity_extraction.retired_links`) records each retirement as `[entity_uid,
vault_id]`. Edges that never had a 🆔 (bridge / DSL prose) are out of scope by design. An
**empty body** is a legitimate run, not a validation failure — a fresh periodic note, or one
emptied down to its frontmatter — and it is the case where every 🆔 edge the entry holds is a
gone line, so the pre-pass runs over it too. Edges left dangling from before this pre-pass
existed, on files unchanged since, are retired by one `./dev vault-sync --force` (force
re-processes unchanged files; a plain sync skips them).

### Example: Human-initiated incremental vault sync

Ingestion is human-initiated per event — there is no background watcher (ADR-070
Decision 9). Sync when you decide to:

```bash
# One-shot content-vault sync (in-process reconciler, smart mode)
./dev vault-sync --vault content

# One-shot personal-vault sync as a given user
./dev vault-sync --user <user_uid>

# Force re-ingest: re-process unchanged files too (re-chunk/migration campaigns);
# the wall and deletion reconciliation stay active. Embeddings refresh in-process
# via the post-sync worker drain (ADR-074 §7).
./dev vault-sync --vault content --force
```

Or from the UI: the personal-vault "Sync" button, or the admin
ingestion dashboard's "Sync content vault" button (`POST /api/vault/sync/content`).

---

## Response Types

Both are frozen-in-place field lists that drift the moment a counter is added,
so the authoritative definitions live in `core/services/ingestion/types.py` —
read them there rather than trusting a copy here.

### IngestionStats (Full Ingestion)

Returned for `ingestion_mode="full"`. Carries the file tallies
(`total_files` / `successful` / `failed`), the node and relationship write
counts, the skip-reason bookkeeping (`files_walled` / `files_unsupported`),
non-fatal `warnings` and `errors`.

### IncrementalStats (Incremental Ingestion)

Returned for `ingestion_mode="incremental"` and `"smart"`. Everything above,
plus the incremental-only signals: the skip breakdown (`files_skipped`,
`skipped_unchanged`, `skipped_hash_match`),
standalone-edge writes (`edges_created`, `edges_updated`), deletion propagation
(`entities_deleted`, `edges_deleted`, `stale_metadata_removed`), and every
rename that kept its entity (`moves_detected`, `moves`: the move pre-pass's
matches and the renames the moved/stale split kept).

`edges_created` / `edges_updated` split on `MERGE`'s own flag rather than summing
to one "written" total, so a new Edge YAML that reports *updated* tells the author
the relationship already existed. Both count standalone edge FILES — the unit
`edges_deleted` already used. Relationships declared in entity frontmatter are
`relationships_created` and have no deletion counterpart.

Unchanged edge files are filtered on hash before parsing, so a non-zero count
always means author action: a new edge file, an edited one, or `force=True`.
`IngestionStats` (full mode) carries none of these — full mode runs no tracker,
so it has neither an edge-file skip gate nor deletion reconciliation.

### RelationshipValidationResult

```python
@dataclass
class RelationshipValidationResult:
    valid: bool
    total_references: int
    valid_references: int
    missing_references: int
    missing_by_entity: dict[str, list[str]]
    missing_uids: set[str]
    warnings: list[str]
```

### ValidationResult

```python
@dataclass
class ValidationResult:
    valid: bool
    file_path: str
    entity_type: str
    uid: str
    title: str | None
    format: str
    warnings: list[str]
    errors: list[str]
    prepared_data: dict | None
    relationship_targets: dict[str, list[str]]
```

---

## Validation

Pre-validate files before ingestion:

```python
from core.services.ingestion import validate_file, validate_directory

# Single file
result = await service.validate_file(Path("0vault/ku_test.md"))
if result.value.valid:
    print(f"Valid: {result.value.entity_type} - {result.value.uid}")
else:
    for error in result.value.errors:
        print(f"Error: {error}")

# Directory
dir_result = await service.validate_directory(Path("/docs"))
print(f"Valid: {dir_result.value.valid_files}")
print(f"Invalid: {dir_result.value.invalid_files}")
```

---

## Direct Module Usage

For advanced use cases, import modules directly:

```python
from core.services.ingestion import (
    # Parsing
    parse_markdown,
    parse_yaml,

    # Detection
    detect_format,
    detect_entity_type,

    # Preparation
    generate_uid,
    prepare_entity_data,

    # Validation
    validate_file,
    validate_entity_data,
    validate_required_fields,
    validate_relationship_targets,

    # Ingestion tracking
    IngestionTracker,
    FileIngestionMetadata,
    IngestionDecision,

    # Configuration
    ENTITY_CONFIGS,
    EntityIngestionConfig,
)

# Example: Check if file needs ingestion
tracker = IngestionTracker(driver)
metadata_map = await tracker.get_ingestion_metadata([Path("0vault/ku_test.md")])
decision = tracker.needs_ingestion(Path("0vault/ku_test.md"), metadata_map.get("0vault/ku_test.md"))
print(f"Needs ingestion: {decision.needs_ingestion} ({decision.reason})")
```

---

## See Also

- **Decision context:** [ADR-014](../decisions/ADR-014-unified-ingestion.md) - Architecture decisions
- **UID format:** [ADR-013](../decisions/ADR-013-ku-uid-flat-identity.md) - Why dot notation
- **Domain architecture:** `/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md`
